"""kismo_setup: install Kismo into an Unreal project, check it, and undo it. The same steps for every user and agent.

    python kismo_setup.py scan                      # Unreal projects on this PC: engine, Kismo, editor open?
    python kismo_setup.py install <.uproject>       # back up, install, register the MCP server
    python kismo_setup.py verify  <.uproject>       # build and compile the example headless; nothing is saved
    python kismo_setup.py restore <.uproject>       # put the newest backup back, remove what install added

Run it from the unzipped release (Kismo-<version>/python/kismo_setup.py): it installs the plugin next to it
(../Kismo). Every command takes --json for agents. install takes --agent claude|codex|cursor|vscode|none
(default claude: .mcp.json) and --dry-run; scan takes --root DIR (repeatable) to look somewhere else too.

install refuses to run while the project is open in the Unreal Editor, refuses a plugin built for another engine
version, and first copies everything it will change to <project>/Saved/KismoBackup/<time>/, so restore can undo
it. It changes nothing else. Standard library only, Python 3.9+.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
KISMO_ROOT = os.path.dirname(HERE)
PLUGIN = os.path.join(KISMO_ROOT, "Kismo")
sys.path.insert(0, HERE)
import kismo_apply  # noqa: E402  (find_engine)

PLUGINS_NEEDED = ("Kismo", "PythonScriptPlugin", "EditorScriptingUtilities")
INI_SECTION = "[/Script/PythonScriptPlugin.PythonScriptPluginSettings]"
BACKUP_DIR = os.path.join("Saved", "KismoBackup")
AGENTS = {"claude": ".mcp.json", "cursor": os.path.join(".cursor", "mcp.json"),
          "vscode": os.path.join(".vscode", "mcp.json"), "codex": os.path.join(".codex", "config.toml"), "none": None}


# ---------------------------------------------------------------------------------------------------------------
# Facts about this PC, the project and the plugin
# ---------------------------------------------------------------------------------------------------------------
def read_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def read_raw(path):
    """Text with its line endings as they are (CRLF stays), without a BOM."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return f.read()


def write_raw(path, text, crlf):
    text = text.replace("\r\n", "\n")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace("\n", "\r\n") if crlf else text)


def build_id(modules_file):
    try:
        return str(read_json(modules_file).get("BuildId") or "") or None
    except (OSError, ValueError):
        return None


def plugin_info():
    """Version and engine build of the plugin next to this script."""
    up = os.path.join(PLUGIN, "Kismo.uplugin")
    if not os.path.isfile(up):
        return None
    return {"path": PLUGIN, "version": read_json(up).get("VersionName"),
            "build_id": build_id(os.path.join(PLUGIN, "Binaries", "Win64", "UnrealEditor.modules"))}


def engine_info(engine):
    if not engine:
        return None
    version = None
    try:
        v = read_json(os.path.join(engine, "Engine", "Build", "Build.version"))
        version = "%d.%d" % (v["MajorVersion"], v["MinorVersion"])
    except (OSError, ValueError, KeyError):
        pass
    return {"path": os.path.normpath(engine), "version": version,
            "build_id": build_id(os.path.join(engine, "Engine", "Binaries", "Win64", "UnrealEditor.modules"))}


def open_editors():
    """Command lines of running Unreal Editors (lowercase), to tell whether a project is open."""
    if os.name != "nt":
        return []
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process -Filter \"Name like 'UnrealEditor%'\" | "
                              "ForEach-Object { $_.CommandLine }"],
                             capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [l.strip().lower().replace("\\", "/") for l in out.splitlines() if l.strip()]


def editor_has(project, editors):
    p = os.path.normpath(project).lower().replace("\\", "/")
    return any(p in e for e in editors)


def project_info(uproject, editors=None):
    folder = os.path.dirname(os.path.abspath(uproject))
    try:
        data = read_json(uproject)
    except (OSError, ValueError) as e:
        return {"project": uproject, "error": "can't read the .uproject: %s" % e}
    installed = os.path.join(folder, "Plugins", "Kismo", "Kismo.uplugin")
    enabled = {p.get("Name"): p.get("Enabled", False) for p in data.get("Plugins", []) if isinstance(p, dict)}
    other = sorted(d for d in os.listdir(os.path.join(folder, "Plugins"))
                   if d != "Kismo" and os.path.isdir(os.path.join(folder, "Plugins", d))) \
        if os.path.isdir(os.path.join(folder, "Plugins")) else []
    engine = engine_info(kismo_apply.find_engine(uproject))
    return {
        "project": os.path.normpath(os.path.abspath(uproject)), "name": os.path.splitext(os.path.basename(uproject))[0],
        "engine_association": data.get("EngineAssociation", ""), "engine": engine,
        "kismo_installed": read_json(installed).get("VersionName") if os.path.isfile(installed) else None,
        "plugins_enabled": {n: bool(enabled.get(n)) for n in PLUGINS_NEEDED},
        "remote_execution": remote_execution(os.path.join(folder, "Config", "DefaultEngine.ini")),
        "other_project_plugins": other,
        "editor_open": editor_has(uproject, editors if editors is not None else open_editors()),
        "backups": list_backups(folder),
    }


def find_projects(roots, depth=3):
    found = []
    for root in roots:
        root = os.path.abspath(os.path.expanduser(root))
        if not os.path.isdir(root):
            continue
        base = root.rstrip(os.sep).count(os.sep)
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if not x.startswith(".") and x not in
                       ("Binaries", "Intermediate", "Saved", "DerivedDataCache", "Content", "node_modules", "Plugins",
                        "Source", "Config")]
            if d.count(os.sep) - base >= depth:
                dirs[:] = []
            for f in files:
                if f.lower().endswith(".uproject"):
                    p = os.path.normpath(os.path.join(d, f))
                    if p not in found:
                        found.append(p)
    return found


def default_roots():
    home = os.path.expanduser("~")
    return [os.getcwd(), os.path.join(home, "Documents", "Unreal Projects"), home]


# ---------------------------------------------------------------------------------------------------------------
# The edits
# ---------------------------------------------------------------------------------------------------------------
def remote_execution(ini):
    try:
        with open(ini, encoding="utf-8-sig") as f:
            text = f.read()
    except OSError:
        return False
    sec = re.search(r"(?ms)^\[/Script/PythonScriptPlugin\.PythonScriptPluginSettings\]\s*$(.*?)(?=^\[|\Z)", text)
    return bool(sec and re.search(r"(?mi)^\s*bRemoteExecution\s*=\s*True\s*$", sec.group(1)))


def ini_with_remote_execution(text):
    """The ini text with Remote Execution on, with LF line ends (write_raw puts CRLF back)."""
    text = text.replace("\r\n", "\n")
    sec = re.search(r"(?ms)^\[/Script/PythonScriptPlugin\.PythonScriptPluginSettings\]\s*$(.*?)(?=^\[|\Z)", text)
    if not sec:
        sep = "" if not text or text.endswith("\n\n") else ("\n" if text.endswith("\n") else "\n\n")
        return text + sep + INI_SECTION + "\nbRemoteExecution=True\n"
    body = sec.group(1)
    if re.search(r"(?mi)^\s*bRemoteExecution\s*=", body):
        body = re.sub(r"(?mi)^(\s*)bRemoteExecution\s*=.*$", r"\1bRemoteExecution=True", body)
    else:
        body = "\nbRemoteExecution=True" + body
    return text[:sec.start(1)] + body + text[sec.end(1):]


def uproject_with_plugins(data):
    plugins = data.setdefault("Plugins", [])
    for name in PLUGINS_NEEDED:
        entry = next((p for p in plugins if isinstance(p, dict) and p.get("Name") == name), None)
        if entry is None:
            plugins.append({"Name": name, "Enabled": True})
        else:
            entry["Enabled"] = True
    return data


def server_command():
    exe = sys.executable.replace("\\", "/")
    return exe, [os.path.join(HERE, "kismo_mcp.py").replace("\\", "/")]


def mcp_config(agent, existing):
    """The new text of the agent's MCP config, keeping the other servers."""
    cmd, args = server_command()
    if agent == "codex":
        block = '[mcp_servers.kismo]\ncommand = %s\nargs = [%s]\n' % (json.dumps(cmd), ", ".join(json.dumps(a) for a in args))
        text = existing or ""
        m = re.search(r"(?ms)^\[mcp_servers\.kismo\]\s*$.*?(?=^\[|\Z)", text)
        if m:
            return text[:m.start()] + block + ("\n" if text[m.end():] else "") + text[m.end():]
        return text + ("\n" if text and not text.endswith("\n") else "") + ("\n" if text else "") + block
    data = json.loads(existing) if existing and existing.strip() else {}
    key = "servers" if agent == "vscode" else "mcpServers"
    entry = {"command": cmd, "args": args}
    if agent == "vscode":
        entry = dict(entry, type="stdio")
    data.setdefault(key, {})["kismo"] = entry
    return json.dumps(data, indent=2) + "\n"


# ---------------------------------------------------------------------------------------------------------------
# Backups
# ---------------------------------------------------------------------------------------------------------------
def list_backups(folder):
    root = os.path.join(folder, BACKUP_DIR)
    if not os.path.isdir(root):
        return []
    return sorted(d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "manifest.json")))


def make_backup(folder, rel_files, plugin_existed):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
    dest, n = os.path.join(folder, BACKUP_DIR, stamp), 1
    while os.path.exists(dest):
        n += 1
        dest = os.path.join(folder, BACKUP_DIR, "%s_%d" % (stamp, n))
    os.makedirs(dest)
    manifest = {"created": stamp, "kismo_version": (plugin_info() or {}).get("version"), "files": {}}
    for rel in rel_files:
        src = os.path.join(folder, rel)
        if os.path.isfile(src):
            out = os.path.join(dest, "files", rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            shutil.copy2(src, out)
            manifest["files"][rel.replace("\\", "/")] = "copied"
        else:
            manifest["files"][rel.replace("\\", "/")] = "did not exist"
    if plugin_existed:
        shutil.copytree(os.path.join(folder, "Plugins", "Kismo"), os.path.join(dest, "Plugins", "Kismo"))
    manifest["plugin_folder"] = "copied" if plugin_existed else "did not exist"
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return dest


# ---------------------------------------------------------------------------------------------------------------
# Commands. Each returns a result dict: ok, steps [{step, status, detail}], and what the agent should show.
# status: done (changed something), ok (was already right), skipped, warning, error
# ---------------------------------------------------------------------------------------------------------------
def cmd_scan(args):
    roots = args.root or default_roots()
    editors = open_editors()
    projects = [project_info(p, editors) for p in find_projects(roots)]
    return {"ok": True, "command": "scan", "roots": [os.path.abspath(os.path.expanduser(r)) for r in roots],
            "plugin": plugin_info(), "projects": projects}


def preflight(uproject):
    """(info, problems): problems stop the install."""
    problems, notes = [], []
    if not os.path.isfile(uproject) or not uproject.lower().endswith(".uproject"):
        return None, ["not a .uproject file: %s" % uproject], notes
    info = project_info(uproject)
    if info.get("error"):
        return info, [info["error"]], notes
    plug = plugin_info()
    if not plug:
        problems.append("no Kismo plugin next to this script (%s); run it from the unzipped release" % PLUGIN)
    eng = info["engine"]
    if not eng:
        problems.append("the engine of this project (EngineAssociation %r) is not installed where Kismo looks"
                        % info["engine_association"])
    elif plug and plug["build_id"] and eng["build_id"] and plug["build_id"] != eng["build_id"]:
        problems.append("this Kismo zip is built for another engine than the project's UE %s; download the zip "
                        "with UE%s in its name" % (eng["version"], eng["version"]))
    if info["editor_open"]:
        problems.append("the project is open in the Unreal Editor; close it first (the editor would overwrite the "
                        ".uproject and keeps the plugin files locked)")
    if sys.version_info < (3, 9):
        problems.append("Python 3.9 or newer is needed (this is %d.%d)" % sys.version_info[:2])
    return info, problems, notes


def cmd_install(args):
    uproject = os.path.abspath(args.project)
    info, problems, _ = preflight(uproject)
    steps = []
    if problems:
        return {"ok": False, "command": "install", "project": uproject, "problems": problems, "steps": steps}
    folder = os.path.dirname(uproject)
    rel_up = os.path.basename(uproject)
    rel_ini = os.path.join("Config", "DefaultEngine.ini")
    rel_mcp = AGENTS[args.agent]
    plugin_dest = os.path.join(folder, "Plugins", "Kismo")
    plugin_existed = os.path.isdir(plugin_dest)

    # what will change
    up_old = read_raw(uproject)
    up_new_data = uproject_with_plugins(json.loads(up_old))
    up_changes = up_new_data != json.loads(up_old)
    ini_path = os.path.join(folder, rel_ini)
    ini_old = read_raw(ini_path) if os.path.isfile(ini_path) else ""
    ini_new = ini_with_remote_execution(ini_old)
    if ini_new == ini_old.replace("\r\n", "\n"):
        ini_new = ini_old  # already on: same text, whatever the line ends
    mcp_old = mcp_new = None
    if rel_mcp:
        mcp_path = os.path.join(folder, rel_mcp)
        mcp_old = read_raw(mcp_path) if os.path.isfile(mcp_path) else None
        try:
            mcp_new = mcp_config(args.agent, mcp_old)
            if mcp_old is not None and mcp_new == mcp_old.replace("\r\n", "\n"):
                mcp_new = mcp_old
        except ValueError as e:
            return {"ok": False, "command": "install", "project": uproject,
                    "problems": ["%s is not valid JSON (%s); fix or move it first" % (rel_mcp, e)], "steps": steps}
    plug = plugin_info()
    same_plugin = plugin_existed and info["kismo_installed"] == plug["version"] and \
        build_id(os.path.join(plugin_dest, "Binaries", "Win64", "UnrealEditor.modules")) == plug["build_id"] and \
        _same_tree(PLUGIN, plugin_dest)

    if args.dry_run:
        steps = [
            {"step": "backup", "status": "skipped",
             "detail": "dry run; installing first copies every file it changes to Saved/KismoBackup/<time>/"},
            {"step": "plugin", "status": "ok" if same_plugin else "done",
             "detail": "Plugins/Kismo %s" % ("is already Kismo %s" % plug["version"] if same_plugin else
                                             ("would be updated from %s to %s" % (info["kismo_installed"], plug["version"])
                                              if plugin_existed else "would be added (Kismo %s)" % plug["version"]))},
            {"step": "uproject", "status": "done" if up_changes else "ok",
             "detail": "would enable " + ", ".join(n for n in PLUGINS_NEEDED if not info["plugins_enabled"][n])
             if up_changes else "the three plugins are enabled"},
            {"step": "remote_execution", "status": "done" if ini_new != ini_old else "ok",
             "detail": "would set bRemoteExecution=True" if ini_new != ini_old else "already on"},
        ]
        if rel_mcp:
            steps.append({"step": "mcp", "status": "done" if mcp_new != mcp_old else "ok",
                          "detail": "would register the server kismo in %s" % rel_mcp.replace("\\", "/")})
        steps += other_plugins_step(info)
        return {"ok": True, "command": "install", "dry_run": True, "project": uproject, "kismo": plug["version"],
                "engine": info["engine"]["version"], "steps": steps}

    changes = (not same_plugin) or up_changes or ini_new != ini_old or bool(rel_mcp and mcp_new != mcp_old)
    backup = None
    if changes:
        backup = make_backup(folder, [rel_up, rel_ini] + ([rel_mcp] if rel_mcp else []), plugin_existed)
        steps.append({"step": "backup", "status": "done",
                      "detail": os.path.relpath(backup, folder).replace("\\", "/")})
    else:
        steps.append({"step": "backup", "status": "skipped", "detail": "nothing to change, so no backup needed"})

    if same_plugin:
        steps.append({"step": "plugin", "status": "ok", "detail": "Plugins/Kismo is already Kismo %s" % plug["version"]})
    else:
        if plugin_existed:
            shutil.rmtree(plugin_dest)
        shutil.copytree(PLUGIN, plugin_dest, ignore=shutil.ignore_patterns("Intermediate", "*.pdb"))
        steps.append({"step": "plugin", "status": "done", "detail": "Plugins/Kismo %s Kismo %s" % (
            "updated from %s to" % info["kismo_installed"] if plugin_existed else "added:", plug["version"])})

    if up_changes:
        newly = [n for n in PLUGINS_NEEDED if not info["plugins_enabled"][n]]
        write_raw(uproject, json.dumps(up_new_data, indent="\t") + "\n", "\r\n" in up_old)
        steps.append({"step": "uproject", "status": "done", "detail": "%s: enabled %s" % (rel_up, ", ".join(newly))})
    else:
        steps.append({"step": "uproject", "status": "ok", "detail": "%s: the three plugins were enabled" % rel_up})

    if ini_new != ini_old:
        os.makedirs(os.path.dirname(ini_path), exist_ok=True)
        write_raw(ini_path, ini_new, "\r\n" in ini_old or not ini_old)
        steps.append({"step": "remote_execution", "status": "done",
                      "detail": "Config/DefaultEngine.ini: bRemoteExecution=True (live mode with the editor open)"})
    else:
        steps.append({"step": "remote_execution", "status": "ok", "detail": "Config/DefaultEngine.ini: already on"})

    if rel_mcp:
        if mcp_new != mcp_old:
            os.makedirs(os.path.dirname(os.path.join(folder, rel_mcp)) or folder, exist_ok=True)
            write_raw(os.path.join(folder, rel_mcp), mcp_new, "\r\n" in (mcp_old or ""))
            steps.append({"step": "mcp", "status": "done", "detail": "%s: server kismo %s" % (
                rel_mcp.replace("\\", "/"), "added" if mcp_old is None or "kismo" not in mcp_old else "updated")})
        else:
            steps.append({"step": "mcp", "status": "ok", "detail": "%s: server kismo registered" % rel_mcp.replace("\\", "/")})
    else:
        steps.append({"step": "mcp", "status": "skipped", "detail": "no agent config written (--agent none)"})

    steps += other_plugins_step(info)
    return {"ok": True, "command": "install", "project": uproject, "kismo": plug["version"],
            "engine": info["engine"]["version"], "backup": backup, "steps": steps,
            "next": ["restart the agent in %s so it loads the kismo server" % folder if rel_mcp else None,
                     "open the project in the Unreal Editor (the first start loads the new plugins)"]}


def other_plugins_step(info):
    others = info["other_project_plugins"]
    if not others:
        return []
    return [{"step": "other_plugins", "status": "warning" if "GSAutomation" in others else "ok",
             "detail": "other plugins in the project (not touched): %s%s" % (", ".join(others),
                       "; GSAutomation is Kismo's predecessor, remove it if the editor reports duplicate functions"
                       if "GSAutomation" in others else "")}]


def _same_tree(a, b):
    for d, _, files in os.walk(a):
        for f in files:
            if f.endswith(".pdb"):
                continue
            pa = os.path.join(d, f)
            pb = os.path.join(b, os.path.relpath(pa, a))
            if not os.path.isfile(pb) or os.path.getsize(pa) != os.path.getsize(pb):
                return False
            with open(pa, "rb") as x, open(pb, "rb") as y:
                if x.read() != y.read():
                    return False
    return True


def cmd_verify(args):
    uproject = os.path.abspath(args.project)
    info = project_info(uproject)
    steps = []
    if info.get("error"):
        return {"ok": False, "command": "verify", "project": uproject, "problems": [info["error"]], "steps": steps}
    checks = [("plugin", bool(info["kismo_installed"]), "Kismo %s in Plugins/Kismo" % info["kismo_installed"]
               if info["kismo_installed"] else "Kismo is not in Plugins/Kismo")]
    missing = [n for n, on in info["plugins_enabled"].items() if not on]
    checks.append(("uproject", not missing, "Kismo, Python and Editor Scripting enabled" if not missing
                   else "not enabled in the .uproject: " + ", ".join(missing)))
    checks.append(("remote_execution", info["remote_execution"], "Remote Execution on" if info["remote_execution"]
                   else "Remote Execution off: live mode won't find the editor (headless still works)"))
    checks.append(("engine", bool(info["engine"]), "UE %s at %s" % (info["engine"]["version"], info["engine"]["path"])
                   if info["engine"] else "engine not found"))
    for name, ok, detail in checks:
        steps.append({"step": name, "status": "ok" if ok else ("warning" if name == "remote_execution" else "error"),
                      "detail": detail})
    if any(s["status"] == "error" for s in steps):
        return {"ok": False, "command": "verify", "project": uproject, "steps": steps}
    if info["editor_open"]:
        steps.append({"step": "build_test", "status": "skipped",
                      "detail": "the editor has the project open; close it for the headless test, or test live "
                                "with the agent (kismo_status, then build something small)"})
        return {"ok": True, "command": "verify", "project": uproject, "steps": steps}
    config = os.path.join(KISMO_ROOT, "examples", "hello", "kismo.json")
    if not os.path.isfile(config):
        return {"ok": False, "command": "verify", "project": uproject, "steps": steps,
                "problems": ["the example is missing: %s" % config]}
    r = subprocess.run([sys.executable, os.path.join(HERE, "kismo_apply.py"), "--config", config, "--check",
                        "--engine", info["engine"]["path"], "--project", uproject],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = r.stdout + r.stderr
    log = os.path.join(os.path.dirname(uproject), "Saved", "Kismo", "verify.log")
    os.makedirs(os.path.dirname(log), exist_ok=True)
    with open(log, "w", encoding="utf-8") as f:
        f.write(out)
    errors = [l for l in out.splitlines() if l.startswith("ERROR")]
    jobs = re.findall(r"(?m)^--- \S+ \((\S+) ", out)
    if r.returncode == 0 and not errors:
        steps.append({"step": "build_test", "status": "ok",
                      "detail": "built and compiled %d example assets in %d steps (Blueprints, a widget, an interface, "
                                "a struct, an enum, a material) headless; nothing was saved" % (len(set(jobs)), len(jobs))})
    else:
        steps.append({"step": "build_test", "status": "error",
                      "detail": (errors or ["exit code %d" % r.returncode])[0] + " (full log: %s)" % log})
    return {"ok": all(s["status"] != "error" for s in steps), "command": "verify", "project": uproject,
            "steps": steps, "log": log}


def cmd_restore(args):
    uproject = os.path.abspath(args.project)
    folder = os.path.dirname(uproject)
    backups = list_backups(folder)
    if not backups:
        return {"ok": False, "command": "restore", "project": uproject,
                "problems": ["no backup in %s" % os.path.join(folder, BACKUP_DIR)], "steps": []}
    name = args.backup or backups[0 if args.oldest else -1]
    src = os.path.join(folder, BACKUP_DIR, name)
    if not os.path.isfile(os.path.join(src, "manifest.json")):
        return {"ok": False, "command": "restore", "project": uproject,
                "problems": ["no backup %s (there are: %s)" % (name, ", ".join(backups))], "steps": []}
    if editor_has(uproject, open_editors()):
        return {"ok": False, "command": "restore", "project": uproject,
                "problems": ["the project is open in the Unreal Editor; close it first"], "steps": []}
    manifest = read_json(os.path.join(src, "manifest.json"))
    steps = []
    for rel, how in manifest["files"].items():
        target = os.path.join(folder, rel)
        if how == "copied":
            shutil.copy2(os.path.join(src, "files", rel), target)
            steps.append({"step": "file", "status": "done", "detail": "%s restored" % rel})
        elif os.path.isfile(target):
            os.remove(target)
            steps.append({"step": "file", "status": "done", "detail": "%s removed (install created it)" % rel})
    plugin_dest = os.path.join(folder, "Plugins", "Kismo")
    if os.path.isdir(plugin_dest):
        shutil.rmtree(plugin_dest)
    if manifest.get("plugin_folder") == "copied":
        shutil.copytree(os.path.join(src, "Plugins", "Kismo"), plugin_dest)
        steps.append({"step": "plugin", "status": "done", "detail": "Plugins/Kismo put back as it was"})
    else:
        steps.append({"step": "plugin", "status": "done", "detail": "Plugins/Kismo removed (install added it)"})
    return {"ok": True, "command": "restore", "project": uproject, "backup": name, "steps": steps}


# ---------------------------------------------------------------------------------------------------------------
MARK = {"done": "[done]", "ok": "[ ok ]", "skipped": "[skip]", "warning": "[warn]", "error": "[FAIL]"}


def print_text(res):
    if res["command"] == "scan":
        p = res["plugin"]
        print("Kismo next to this script: %s" % ("%s (engine build %s)" % (p["version"], p["build_id"]) if p else "none"))
        if not res["projects"]:
            print("No .uproject found in: " + ", ".join(res["roots"]))
        for i, pr in enumerate(res["projects"], 1):
            if pr.get("error"):
                print("%d. %s: %s" % (i, pr["project"], pr["error"]))
                continue
            eng = pr["engine"]
            print("%d. %s  UE %s%s  Kismo: %s%s" % (
                i, pr["project"], eng["version"] if eng else pr["engine_association"] or "?",
                "" if eng else " (not installed)", pr["kismo_installed"] or "no",
                "  [open in the editor]" if pr["editor_open"] else ""))
        return
    for s in res.get("steps", []):
        print("%s %-16s %s" % (MARK.get(s["status"], s["status"]), s["step"], s["detail"]))
    for pr in res.get("problems", []):
        print("[FAIL] " + pr)
    for n in res.get("next", []) or []:
        if n:
            print("next: " + n)
    print("OK" if res["ok"] else "NOT DONE")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    s = sub.add_parser("scan", help="list Unreal projects")
    s.add_argument("--root", action="append", help="folder to search (repeatable)")
    i = sub.add_parser("install", help="install Kismo into a project")
    i.add_argument("project")
    i.add_argument("--agent", choices=sorted(AGENTS), default="claude")
    i.add_argument("--dry-run", action="store_true", help="show what would change, change nothing")
    v = sub.add_parser("verify", help="check the install and build the example headless (nothing is saved)")
    v.add_argument("project")
    r = sub.add_parser("restore", help="undo an install from its backup")
    r.add_argument("project")
    r.add_argument("--backup", help="backup folder name (default: the newest)")
    r.add_argument("--oldest", action="store_true", help="the oldest backup: the project before the first install")
    for p in (s, i, v, r):
        p.add_argument("--json", action="store_true", help="machine-readable result")
    args = ap.parse_args()
    res = {"scan": cmd_scan, "install": cmd_install, "verify": cmd_verify, "restore": cmd_restore}[args.command](args)
    if args.json:
        print(json.dumps(res, indent=1))
    else:
        print_text(res)
    sys.exit(0 if res["ok"] else 1)


if __name__ == "__main__":
    main()
