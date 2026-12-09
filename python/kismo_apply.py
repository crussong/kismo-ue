"""kismo_apply: write Blueprints, materials and widget trees from text files, headless, with the Kismo plugin.

Usage (editor closed):

    python kismo_apply.py --config kismo.json            # every job in the config
    python kismo_apply.py --config kismo.json hello      # only the named jobs

For each job it can create the asset, add variables, functions, event dispatchers and components, set defaults,
replace a graph or a widget tree with the copy/paste text, compile, print every compiler warning and error, and save
only when there are 0 errors. Nodes the editor refused on import (fewer imported than 'Begin Object' blocks in the
text) are reported as errors by name. After each graph it prints hints about typical traps (see kismo_describe --lint).

Check without saving (a dry run: everything is done and compiled, then thrown away):

    python kismo_apply.py --config kismo.json --check            # every job; new assets are removed again
    python kismo_apply.py --check-asset /Game/BP_Door --config kismo.json   # compile + hints for an existing asset

Export (the way back: asset -> text, like Ctrl+A, Ctrl+C):

    python kismo_apply.py --config kismo.json --export out/              # every graph/widget job -> out/<job>.txt
    python kismo_apply.py --config kismo.json --export out/ hello        # only the named jobs
    python kismo_apply.py --config kismo.json --export out/ --asset /Game/UI/WBP_Menu   # a whole asset:
        # out/WBP_Menu.<Graph>.txt for every graph with nodes, out/WBP_Menu.widget.txt for a widget tree,
        # out/WBP_Menu.members.json for the members (parent, variables, functions, dispatchers, components, defaults);
        # a job takes that back with "members_file": "out/WBP_Menu.members.json" (keys the job sets itself win)

Exported text is exactly what the editor puts on the clipboard, so it can be edited and applied again.

Pictures (PNG; this starts the full editor off screen, so it takes a bit longer):

    python kismo_apply.py --config kismo.json --render pics/ --asset /Game/UI/WBP_Menu
        # pics/WBP_Menu.widget.png as at runtime, and pics/WBP_Menu.<Graph>.png for every graph with nodes

A job of kind "patch" changes part of a graph instead of replacing it. Its "ops" run in order:

    {"add_file": "snippet.txt"} or {"add": "<text>"}   paste nodes (optional "at": [x, y]); later ops use their names
    {"link": ["A.then", "B.execute"]}                   wire two pins
    {"unlink": ["A.then"]} / {"unlink": ["A.then", "B.execute"]}   break all wires of a pin / one wire
    {"remove": "NodeName"}                              delete a node
    {"set": ["Node.Pin", "value"]}                      type a value into an unwired input pin
    {"prop": ["Node.Property", "value"]}                set a node property (material nodes: their expression's,
                                                        e.g. MaterialGraphNode_1.ParameterName)

If an op or the compile fails, nothing is saved and the asset is reloaded from disk.

The script runs twice: outside the editor it writes the job list and starts UnrealEditor-Cmd with itself;
inside the editor (where `import unreal` works) it does the work. Exit code 0 = everything compiled and saved.

Config (JSON, paths relative to the config file):

    {
      "engine": "C:/Program Files/Epic Games/UE_5.3",      # or env KISMO_ENGINE, or --engine
      "project": "MyGame/MyGame.uproject",                 # or --project
      "jobs": {
        "hello": {
          "asset": "/Game/KismoExample/BP_Hello",
          "kind": "graph",                                   # graph | widget | variables | override
          "graph": "EventGraph",                             # graph name (kind graph), or the parent function (override)
          "text": "hello_graph.txt",                         # paste text (graph, widget), or the custom event (override)
          "create": "/Script/Engine.Actor",                  # optional: create the asset with this parent class if missing
                                                             # ("interface" makes a Blueprint Interface, "Material" a material)
          "interfaces": ["/Game/BPI_Usable"],                # optional: interfaces to implement, before everything else
          "variables": [                                     # optional: member variables added before the paste
            {"name": "bSaidHello", "type": "bool"},
            {"name": "Speed", "type": "float", "default": 600},
            {"name": "Names", "type": "string[]"},
            {"name": "Target", "type": "object:/Script/Engine.Actor"},
            {"name": "Items", "type": "struct:/Game/Data/S_Item[]"},
            {"name": "Tags", "type": "set<name>"},
            {"name": "Stock", "type": "map<name, int>"},
            {"name": "Health", "type": "float", "default": 100,  # details-panel options, all optional:
             "category": "Stats", "tooltip": "Hit points", "instance_editable": true, "read_only": false,
             "expose_on_spawn": true, "private": false,
             "replication": "repnotify", "replication_condition": "OwnerOnly"}   # none | replicated | repnotify
          ],
          "dispatchers": [{"name": "OnOpened", "params": ["ByWho:object:Actor"]}],
          "functions": [{"name": "AddScore", "inputs": ["Amount:int"], "outputs": ["NewScore:int"], "pure": false}],
          "components": [{"name": "Body", "class": "StaticMeshComponent", "parent": "",
                          "set": {"StaticMesh": "/Engine/BasicShapes/Cube.Cube", "RelativeLocation.Z": 50}}],
          "defaults": {"Speed": 750}                         # class defaults, after a compile
        },
        "item": {"asset": "/Game/Data/S_Item", "kind": "struct", "fields": ["Name:string", "Count:int"]},
        "state": {"asset": "/Game/Data/E_State", "kind": "enum", "entries": ["Closed", "Open"]},
        "glow": {"asset": "/Game/FX/M_Glow", "kind": "graph", "graph": "Material", "text": "glow.txt",
                 "create": "Material"},
        "anim": {"asset": "/Game/Anim/ABP_Hero", "kind": "graph", "graph": "AnimGraph", "text": "anim.txt",
                 "create": "/Script/Engine.AnimInstance", "skeleton": "/Game/Mannequin/SK_Mannequin_Skeleton"}
      }
    }

Types are written as text: bool, int, int64, byte, float, double, string, name, text, vector, vector2d, rotator,
transform, color, linearcolor, or object:/class:/softobject:/softclass:/interface:/struct:/enum: followed by a path
(/Script/Engine.Actor, /Game/BP_Door, /Game/Data/S_Item) or a short native name (Actor). A [] suffix makes an array.
Every member step is safe to run again: what exists stays. Kinds: graph, widget, patch, override, members (only the
member steps), struct, enum. The older variable keys ("type": "real", "sub": "double"; "object"; "struct"; "array")
still work.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

try:
    import unreal as ue
    IN_EDITOR = True
except ImportError:
    IN_EDITOR = False

TAG = "[Kismo]"


# ---------------------------------------------------------------------------------------------------------------
# Finding the project and the engine (so a user only has to start the agent in the project folder)
# ---------------------------------------------------------------------------------------------------------------
def find_project(start=None):
    """The .uproject in `start` (default: the current folder) or in one of its direct subfolders, or None when
    there is none or more than one candidate."""
    start = os.path.abspath(start or os.getcwd())
    try:
        names = sorted(os.listdir(start))
    except OSError:
        return None
    here = [f for f in names if f.lower().endswith(".uproject")]
    if here:
        return os.path.join(start, here[0]) if len(here) == 1 else None
    found = []
    for d in names:
        sub = os.path.join(start, d)
        if d.startswith(".") or not os.path.isdir(sub):
            continue
        try:
            found += [os.path.join(sub, f) for f in os.listdir(sub) if f.lower().endswith(".uproject")]
        except OSError:
            pass
    return found[0] if len(found) == 1 else None


def _is_engine(path):
    return bool(path) and os.path.isfile(os.path.join(path, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe"))


def find_engine(project=None):
    """The engine folder for a .uproject, from its EngineAssociation: a launcher version ("5.3") through the Epic
    launcher's install list or the registry, a source build (a GUID) through the builds UnrealVersionSelector
    registered. Without a project, UE 5.3. None if nothing is installed where Kismo looks."""
    assoc = ""
    if project and os.path.isfile(project):
        try:
            with open(project, encoding="utf-8-sig") as f:
                assoc = (json.load(f).get("EngineAssociation") or "").strip()
        except (OSError, ValueError):
            pass
    is_version = bool(re.match(r"^\d+\.\d+$", assoc))
    cands = []
    if assoc and not is_version:
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Epic Games\Unreal Engine\Builds") as k:
                cands.append(winreg.QueryValueEx(k, assoc)[0])
        except (ImportError, OSError):
            pass
    version = assoc if is_version else "5.3"
    dat = os.path.join(os.environ.get("PROGRAMDATA", r"C:\ProgramData"), "Epic", "UnrealEngineLauncher",
                       "LauncherInstalled.dat")
    try:
        with open(dat, encoding="utf-8") as f:
            for app in json.load(f).get("InstallationList", []):
                if app.get("AppName") == "UE_" + version:
                    cands.append(app.get("InstallLocation"))
    except (OSError, ValueError):
        pass
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\EpicGames\\Unreal Engine\\" + version) as k:
            cands.append(winreg.QueryValueEx(k, "InstalledDirectory")[0])
    except (ImportError, OSError):
        pass
    cands.append(os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Epic Games", "UE_" + version))
    for c in cands:
        if _is_engine(c):
            return os.path.normpath(c)
    return None


# ---------------------------------------------------------------------------------------------------------------
# Outside the editor
# ---------------------------------------------------------------------------------------------------------------
def run_outside():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Apply Blueprint graph/widget text headless with the Kismo plugin.")
    ap.add_argument("--config", required=True, help="kismo.json with engine, project and jobs")
    ap.add_argument("--engine", help="Unreal Engine root folder (overrides config and KISMO_ENGINE)")
    ap.add_argument("--project", help=".uproject (overrides config)")
    ap.add_argument("--export", metavar="DIR", help="export instead of apply: write the current graphs/widget trees to DIR")
    ap.add_argument("--render", metavar="DIR", help="pictures instead: PNGs of the --asset widget trees and graphs in DIR")
    ap.add_argument("--asset", action="append", default=[],
                    help="with --export or --render: a whole asset (/Game/...), repeatable")
    ap.add_argument("--check", action="store_true",
                    help="dry run: do every job and compile, report errors and hints, save nothing")
    ap.add_argument("--check-asset", action="append", default=[], metavar="ASSET",
                    help="compile an existing asset (/Game/...) and list hints for its graphs, save nothing")
    ap.add_argument("jobs", nargs="*", help="job names (default: all)")
    args = ap.parse_args()
    if args.asset and not (args.export or args.render):
        sys.exit("--asset only works with --export or --render")
    if args.render and not args.asset:
        sys.exit("--render needs --asset")

    cfg_path = os.path.abspath(args.config)
    base = os.path.dirname(cfg_path)
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    project = args.project or cfg.get("project")
    project = os.path.normpath(os.path.join(base, project)) if project else (find_project(base) or find_project())
    engine = args.engine or os.environ.get("KISMO_ENGINE") or cfg.get("engine") or find_engine(project)
    if not engine or not project:
        sys.exit("Need an engine folder and a .uproject (config, --engine/--project or KISMO_ENGINE; "
                 "without them Kismo looks for a .uproject next to the config or in the current folder).")
    if not os.path.isfile(project):
        sys.exit("Project not found: " + project)
    all_jobs = cfg.get("jobs", {})
    names = args.jobs or ([] if (args.asset or args.check_asset) else list(all_jobs))
    unknown = [n for n in names if n not in all_jobs]
    if unknown:
        sys.exit("Unknown job(s): " + ", ".join(unknown))
    jobs = []
    out_dir = os.path.abspath(args.export or args.render) if (args.export or args.render) else None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    for n in names:
        j = dict(all_jobs[n])
        j["name"] = n
        kind = j.get("kind", "graph")
        if args.check:
            j["dry_run"] = True
        if j.get("members_file") and not out_dir:
            merge_members(j, os.path.normpath(os.path.join(base, j["members_file"])))
        if out_dir:
            if kind not in ("graph", "widget"):
                continue
            j["mode"] = "export"
            j["out"] = os.path.join(out_dir, n + ".txt")
        elif kind in ("graph", "widget"):
            j["text"] = os.path.normpath(os.path.join(base, j["text"]))
            if not os.path.isfile(j["text"]):
                sys.exit("Job %s: text file not found: %s" % (n, j["text"]))
        elif kind == "patch":
            for op in j.get("ops", []):
                if "add_file" in op:
                    op["add_file"] = os.path.normpath(os.path.join(base, op["add_file"]))
                    if not os.path.isfile(op["add_file"]):
                        sys.exit("Job %s: add_file not found: %s" % (n, op["add_file"]))
        jobs.append(j)
    for a in args.check_asset:
        a = asset_from_arg(a)
        jobs.append({"name": a.rsplit("/", 1)[1], "mode": "check", "asset": a})
    for a in args.asset:
        a = asset_from_arg(a)
        if args.render:
            jobs.append({"name": a.rsplit("/", 1)[1], "mode": "render", "asset": a, "out_dir": out_dir, "what": ["all"]})
        else:
            jobs.append({"name": a.rsplit("/", 1)[1], "mode": "export_asset", "asset": a, "out_dir": out_dir})

    ok, lines = run_headless(engine, project, jobs)
    for line in lines:
        print(line)
    sys.exit(0 if ok else 1)


# Keys of a variable that describe the variable itself; every other key is a details-panel option (category, tooltip,
# instance_editable, read_only, expose_on_spawn, private, replication, rep_notify, replication_condition)
VARIABLE_KEYS = ("name", "type", "default", "object", "struct", "array", "sub")
MEMBER_KEYS = ("create", "skeleton", "interfaces", "variables", "dispatchers", "functions", "components", "defaults")


def merge_members(job, path):
    """Takes the members from a .members.json (written by --export) into a job; keys the job sets itself win."""
    if not os.path.isfile(path):
        sys.exit("Job %s: members_file not found: %s" % (job.get("name"), path))
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    for k in MEMBER_KEYS:
        if data.get(k) and not job.get(k):
            job[k] = data[k]
    job.pop("members_file", None)
    return job


def is_error(msg):
    return msg.startswith("ERROR") or msg.startswith("Error")


def asset_from_arg(a):
    """Git Bash (MSYS) turns /Game/X into C:/Program Files/Git/Game/X; take the asset path back out."""
    m = re.match(r"^[A-Za-z]:[\\/].*?([\\/](?:Game|Engine)[\\/].*)$", a)
    return m.group(1).replace("\\", "/") if m else a


def run_headless(engine, project, jobs):
    """Start the editor without a window, with this script and the job list. Returns (ok, Kismo's output lines).
    Usually UnrealEditor-Cmd (10 to 30 s, most of it start-up, so batch jobs into one call). Pictures (mode render)
    need a renderer, so then it starts the full editor off screen instead, which takes longer."""
    full = any(j.get("mode") == "render" for j in jobs)
    exe = os.path.join(engine, "Engine", "Binaries", "Win64", "UnrealEditor.exe" if full else "UnrealEditor-Cmd.exe")
    if not os.path.isfile(exe):
        return False, ["ERROR not found: " + exe]
    if not os.path.isfile(project):
        return False, ["ERROR project not found: " + project]
    fd, job_file = tempfile.mkstemp(prefix="kismo_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(jobs, f)
    env = dict(os.environ, KISMO_JOB=job_file, KISMO_DIR=os.path.dirname(os.path.abspath(__file__)))
    log_file = job_file[:-5] + ".log"
    try:
        if full:
            # The editor is a window program: its output goes to a log file, and the script quits it when done.
            env["KISMO_QUIT"] = "1"
            subprocess.run([exe, project, "-ExecutePythonScript=" + os.path.abspath(__file__), "-unattended", "-nop4",
                            "-nosplash", "-RenderOffScreen", "-abslog=" + log_file], env=env, stdin=subprocess.DEVNULL,
                           capture_output=True)
            with open(log_file, encoding="utf-8", errors="replace") as f:
                stdout = f.read()
        else:
            stdout = subprocess.run([exe, project, "-run=pythonscript", "-script=" + os.path.abspath(__file__),
                                     "-unattended", "-nop4", "-nosplash", "-stdout"],
                                    capture_output=True, text=True, encoding="cp1252", errors="replace", env=env,
                                    stdin=subprocess.DEVNULL).stdout
    except OSError as e:
        stdout = "Kismo: could not run the editor: %s" % e
    finally:
        for f in (job_file, log_file):
            if os.path.isfile(f):
                os.remove(f)

    ok, seen, out = True, False, []
    for line in stdout.splitlines():
        if "Warning/Error Summary" in line:
            break  # the editor repeats every warning in a summary at the end
        if TAG in line:
            seen = True
            msg = line.split(TAG, 1)[1].strip()
            out.append(msg)
            if is_error(msg):
                ok = False
        elif "Traceback" in line or "LogPython: Error" in line:
            out.append(line.strip())
            ok = False
    if not seen:
        out.append("ERROR the editor printed nothing from Kismo. Is the plugin (and Python Editor Script Plugin) "
                   "enabled in the project? Last lines of the editor output:")
        out.extend(stdout.splitlines()[-15:])
        ok = False
    return ok, out


# ---------------------------------------------------------------------------------------------------------------
# Inside the editor
# ---------------------------------------------------------------------------------------------------------------
_SINK = None  # a list while run_jobs runs in a live editor: messages are collected instead of logged


def log(m):
    if _SINK is not None:
        _SINK.append(m)
    else:
        ue.log_warning(TAG + " " + m)


def find_asset(path):
    """Load an asset, or None. Headless, the asset registry only knows /Game, so engine and plugin content
    (/Engine/..., /SomePlugin/...) is loaded directly."""
    name = path.rsplit("/", 1)[1]
    if ue.EditorAssetLibrary.does_asset_exist(path):
        return ue.load_asset(path + "." + name)
    if not path.startswith("/Game/"):
        return ue.load_asset(path + "." + name)
    return None


def load_or_create(job):
    path = job["asset"]
    folder, name = path.rsplit("/", 1)
    bp = find_asset(path)
    job["_existed"] = bool(bp)
    if bp or not job.get("create"):
        return bp
    tools = ue.AssetToolsHelpers.get_asset_tools()
    if job["create"].lower() == "interface":
        bp = tools.create_asset(name, folder, ue.Blueprint, ue.BlueprintInterfaceFactory())
        log("%s created (Blueprint Interface)" % name)
        return bp
    if job["create"].lower() == "material":
        bp = tools.create_asset(name, folder, ue.Material, ue.MaterialFactoryNew())
        log("%s created (material)" % name)
        return bp
    parent = ue.load_class(None, job["create"])
    if not parent:
        log("ERROR parent class %s not found" % job["create"])
        return None
    if job.get("skeleton"):
        skeleton = find_asset(job["skeleton"].split(".")[0])
        if not skeleton:
            log("ERROR skeleton %s not found" % job["skeleton"])
            return None
        factory, cls = ue.AnimBlueprintFactory(), ue.AnimBlueprint
        factory.set_editor_property("target_skeleton", skeleton)
    elif job.get("kind") == "widget" or parent.get_name() == "UserWidget" or job["create"].endswith(".UserWidget"):
        factory, cls = ue.WidgetBlueprintFactory(), ue.WidgetBlueprint
    else:
        factory, cls = ue.BlueprintFactory(), ue.Blueprint
    factory.set_editor_property("parent_class", parent)
    bp = tools.create_asset(name, folder, cls, factory)
    log("%s created (parent %s)" % (name, job["create"]))
    return bp


def report(what, r):
    """Log a Kismo 'ok: ...' / 'Error: ...' answer. Returns False for an error."""
    r = str(r)
    if r.startswith("Error"):
        log("ERROR %s: %s" % (what, r[len("Error: "):]))
        return False
    log("  %s" % (r[len("ok: "):] if r.startswith("ok: ") else r))
    return True


def add_members(bp, job):
    """Interfaces, variables, event dispatchers, functions, components and class defaults, in that order (each step is safe to run
    again). Returns False if one failed."""
    K, ok = ue.KismoLibrary, True
    is_bp = isinstance(bp, ue.Blueprint)
    if not is_bp and any(job.get(k) for k in ("interfaces", "variables", "dispatchers", "functions", "components",
                                               "defaults")):
        log("ERROR %s is not a Blueprint, so it has no variables, functions or components" % job["asset"])
        return False
    for i in job.get("interfaces", []):
        ok &= report("interface %s" % i, K.implement_interface(bp, i))
    for v in job.get("variables", []):
        if any(k in v for k in ("object", "struct", "array", "sub")):
            add_variable_old(bp, v)
        else:
            # The default is set with the class defaults below, where values are checked.
            ok &= report("variable %s" % v.get("name"), K.add_variable(bp, v["name"], v["type"], ""))
        options = dict((k, val) for k, val in v.items() if k not in VARIABLE_KEYS)
        if options:
            ok &= report("options", K.set_variable_options(bp, v["name"], json.dumps(options)))
    for d in job.get("dispatchers", []):
        ok &= report("dispatcher %s" % d.get("name"), K.add_event_dispatcher(bp, d["name"], d.get("params", [])))
    for f in job.get("functions", []):
        ok &= report("function %s" % f.get("name"), K.add_function(bp, f["name"], f.get("inputs", []),
                                                                    f.get("outputs", []), bool(f.get("pure"))))
    for c in job.get("components", []):
        # Without a class: only settings, for a component that is there already (one of the native parent class)
        if not c.get("class") or report("component %s" % c.get("name"),
                                         K.add_component(bp, c["name"], c["class"], c.get("parent") or "None")):
            for prop, val in c.get("set", {}).items():
                ok &= report("%s.%s" % (c["name"], prop), K.set_default(bp, c["name"], prop, json_text(val)))
        else:
            ok = False
    defaults = dict((v["name"], v["default"]) for v in job.get("variables", []) if "default" in v and "type" in v
                    and not any(k in v for k in ("object", "struct", "array", "sub")))
    defaults.update(job.get("defaults", {}))
    for prop, val in defaults.items():
        ok &= report("default %s" % prop, K.set_default(bp, "None", prop, json_text(val)))
    return ok


def json_text(v):
    """A JSON value as the editor writes it: true -> True, 3 -> 3."""
    return ("True" if v else "False") if isinstance(v, bool) else str(v)


def add_variable_old(bp, v):
    """The v0.1 variable keys: type + sub, array, object, struct."""
    K = ue.KismoLibrary
    n = v["name"]
    if "object" in v:
        added = K.add_object_member_variable(bp, n, v["object"])
    elif "struct" in v:
        added = K.add_struct_member_variable(bp, n, v["struct"], bool(v.get("array")))
    elif v.get("array"):
        added = K.add_array_member_variable(bp, n, v["type"], v.get("sub", ""))
    else:
        added = K.add_member_variable(bp, n, v["type"], v.get("sub", ""))
    log("  variable %s: %s" % (n, "added" if added else "kept (exists already, or unknown type)"))


_LATER = None  # a list while a check-only run goes: assets are thrown away at its end, so later jobs can use them


def discard(asset, name, existed):
    """Throw the changes away: reload the saved version from disk, or remove an asset this run created."""
    if _LATER is not None:
        _LATER.append((asset, name, existed))
        return
    try:
        if existed:
            ue.EditorLoadingAndSavingUtils.reload_packages([asset.get_outermost()],
                                                           ue.ReloadPackagesInteractionMode.ASSUME_POSITIVE)
            log("  %s reloaded from disk: the saved version is unchanged" % name)
        else:
            ue.EditorAssetLibrary.delete_loaded_asset(asset)
            log("  %s removed again (this run created it)" % name)
    except Exception as e:
        log("  %s could not be restored (%s); the editor holds the unsaved version" % (name, e))


def compile_and_save(bp, name, existed=True, dry=False, graphs=(), refused=0):
    """Compile, print warnings and errors and hints for the given graphs, then save (0 errors), or throw the changes
    away (errors, or a dry run). Nodes the editor refused on import count as errors: the graph is incomplete."""
    msgs = ue.KismoLibrary.compile_with_log(bp)
    errors = [m for m in msgs if m.startswith("Error")] + ["refused node"] * refused
    for m in msgs:
        if not m.startswith("Note"):
            log(m)
    for g in graphs:
        hint_graph(bp, name, g)
    if dry:
        log("check %s: %s, nothing saved" % (name, "%d errors" % len(errors) if errors else "compiles"))
        if errors:
            log("ERROR %s would not be saved (%d errors)" % (name, len(errors)))
        discard(bp, name, existed)
    elif errors:
        log("ERROR %s not saved (%d errors)" % (name, len(errors)))
        if existed:
            discard(bp, name, existed)  # load the saved version back, so an open editor doesn't keep the broken one
    else:
        log("%s saved: %s" % (name, ue.EditorAssetLibrary.save_loaded_asset(bp, only_if_is_dirty=False)))


def describe_module():
    """kismo_describe (pure Python) from this script's folder."""
    here = os.environ.get("KISMO_DIR") or os.path.dirname(os.path.abspath(globals().get("__file__", ".")))
    if here not in sys.path:
        sys.path.insert(0, here)
    import kismo_describe
    return kismo_describe


def hint_graph(asset, name, graph):
    """Log the lint hints for one graph."""
    try:
        n, text = ue.KismoLibrary.export_graph_nodes(asset, graph)
        if n <= 0:
            return
        for h in describe_module().lint(text):
            log("Hint: %s/%s: %s" % (name, graph, h))
    except Exception as e:
        log("  (no hints for %s/%s: %s)" % (name, graph, e))


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def export_job(j):
    """Asset -> text, like Ctrl+A, Ctrl+C. Mode 'export' (one graph or tree) or 'export_asset' (everything)."""
    K = ue.KismoLibrary
    path = j["asset"]
    name = path.rsplit("/", 1)[1]
    log("--- export %s" % j["name"])
    bp = find_asset(path)
    if not bp:
        log("ERROR %s not found" % path)
        return
    is_widget = isinstance(bp, ue.WidgetBlueprint)
    if j["mode"] == "export":
        if j.get("kind", "graph") == "widget":
            n, text = K.export_widget_tree(bp)
            what = "widgets"
        else:
            n, text = K.export_graph_nodes(bp, j["graph"])
            what = "nodes"
        if n < 0:
            log("ERROR %s: nothing to export (graphs: %s)" % (name, ", ".join(K.list_graphs(bp))))
            return
        write_text(j["out"], text)
        log("%s: %d %s -> %s" % (name, n, what, j["out"]))
        return
    if isinstance(bp, ue.Blueprint):
        members = str(K.export_members(bp))
        if members.startswith("Error"):
            log("ERROR %s members: %s" % (name, members))
        else:
            data = json.loads(members)
            out = os.path.join(j["out_dir"], "%s.members.json" % name)
            write_text(out, json.dumps(data, indent=2) + "\n")
            log("%s/members: %s -> %s" % (name, ", ".join("%d %s" % (len(data.get(k) or []), k) for k in
                                                         ("interfaces", "variables", "functions", "dispatchers", "components", "defaults")), out))
    for g in K.list_graphs(bp):
        n, text = K.export_graph_nodes(bp, g)
        if n > 0:
            out = os.path.join(j["out_dir"], "%s.%s.txt" % (name, g))
            write_text(out, text)
            log("%s/%s: %d nodes -> %s" % (name, g, n, out))
    if is_widget:
        n, text = K.export_widget_tree(bp)
        if n > 0:
            out = os.path.join(j["out_dir"], "%s.widget.txt" % name)
            write_text(out, text)
            log("%s/Designer: %d widgets -> %s" % (name, n, out))


def parent_of(path):
    """The parent class from the asset registry tag (ParentClass is not exposed to Python), or '?'."""
    try:
        data = ue.EditorAssetLibrary.find_asset_data(path)
        tag = data.get_tag_value("ParentClass")
        tag = str(tag) if tag else "?"
        m = re.search(r"'([^']+)'", tag)  # /Script/CoreUObject.Class'/Script/Engine.Actor' -> /Script/Engine.Actor
        return m.group(1) if m else tag
    except Exception:
        return "?"


def unique_names(text, taken):
    """Rename the snippet's nodes whose names are taken in the graph (the import would rename the EXISTING node
    instead). Returns (text, {snippet name: name in the graph})."""
    names = re.findall(r'^\s*Begin Object Class=\S+ Name="([^"]+)"', text, re.M)
    mapping, used = {}, set(taken) | set(names)
    for n in names:
        new = n
        if n in taken:
            i = 1
            while "%s_k%d" % (n, i) in used:
                i += 1
            new = "%s_k%d" % (n, i)
            used.add(new)
            text = re.sub(r"(?<![\w])%s(?![\w])" % re.escape(n), new, text)
        mapping[n] = new
    return text, mapping


def node_positions(text):
    """{node name: (x, y)} from copy/paste text."""
    out = {}
    for name, body in re.findall(r'^Begin Object Class=\S+ Name="([^"]+)".*?$(.*?)^End Object', text, re.M | re.S):
        x = re.search(r"^\s*NodePosX=(-?\d+)", body, re.M)
        y = re.search(r"^\s*NodePosY=(-?\d+)", body, re.M)
        out[name] = (int(x.group(1)) if x else 0, int(y.group(1)) if y else 0)
    return out


def place_snippet(text, graph_text, at=None):
    """Move the snippet's nodes as a group: to 'at' [x, y] (its top-left node), or, when it would overlap existing
    nodes, down below them. Node sizes are unknown here, so a node counts as 400 x 250."""
    new = node_positions(text)
    if not new:
        return text, None
    nx0, ny0 = min(p[0] for p in new.values()), min(p[1] for p in new.values())
    if at:
        dx, dy = int(at[0]) - nx0, int(at[1]) - ny0
    else:
        old = node_positions(graph_text).values()
        nx1, ny1 = max(p[0] for p in new.values()) + 400, max(p[1] for p in new.values()) + 250
        hit = [p for p in old if p[0] < nx1 and p[0] + 400 > nx0 and p[1] < ny1 and p[1] + 250 > ny0]
        if not hit:
            return text, None
        below = [p[1] for p in old if p[0] < nx1 and p[0] + 400 > nx0]
        dx, dy = 0, max(below) + 300 - ny0
    shift = lambda m, d: "%s%d" % (m.group(1), int(m.group(2)) + d)
    text = re.sub(r"^(\s*NodePosX=)(-?\d+)", lambda m: shift(m, dx), text, flags=re.M)
    text = re.sub(r"^(\s*NodePosY=)(-?\d+)", lambda m: shift(m, dy), text, flags=re.M)
    return text, (nx0 + dx, ny0 + dy)


def split_ref(ref, mapping):
    """'Node.Pin' -> (graph node name, pin). Names from this job's snippet mean the new nodes."""
    if "." not in ref:
        raise ValueError("expected Node.Pin, got %r" % ref)
    node, pin = ref.split(".", 1)
    return mapping.get(node, node), pin


def patch_graph(bp, j):
    """Ops in order: add (text or file), link, unlink, remove, set. Returns False if an op failed."""
    K = ue.KismoLibrary
    name, graph = j["asset"].rsplit("/", 1)[1], j["graph"]
    if graph not in [str(g) for g in K.list_graphs(bp)]:
        log("ERROR %s has no graph %s (graphs: %s)" % (name, graph, ", ".join(K.list_graphs(bp))))
        return False
    mapping, ok = {}, True
    for i, op in enumerate(j.get("ops", [])):
        what = next((k for k in ("add", "add_file", "link", "unlink", "remove", "set", "prop") if k in op), None)
        try:
            if what in ("add", "add_file"):
                if what == "add_file":
                    with open(op["add_file"], encoding="utf-8") as f:
                        text = f.read()
                else:
                    text = op["add"]
                text, names = unique_names(text, [str(n) for n in K.list_graph_nodes(bp, graph)])
                text, moved = place_snippet(text, K.export_graph_nodes(bp, graph)[1], op.get("at"))
                want = len(names)
                got, imported = K.add_graph_nodes(bp, graph, text)
                imported = set(str(x) for x in imported)
                mapping.update({k: v for k, v in names.items() if v in imported})
                renamed = ["%s as %s" % (k, v) for k, v in names.items() if k != v and v in imported]
                log("  add: %d of %d nodes%s%s" % (got, want, (" (" + ", ".join(renamed) + ")") if renamed else "",
                                                 (", placed at %d, %d" % moved) if moved else ""))
                if got != want:
                    ok = False
                    log("ERROR %d nodes refused by the editor: %s" % (
                        want - got, ", ".join(k for k, v in names.items() if v not in imported)))
                continue
            if what == "link":
                (a, pa), (b, pb) = split_ref(op["link"][0], mapping), split_ref(op["link"][1], mapping)
                r = K.link_pins(bp, graph, a, pa, b, pb)
            elif what == "unlink":
                a, pa = split_ref(op["unlink"][0], mapping)
                b, pb = split_ref(op["unlink"][1], mapping) if len(op["unlink"]) > 1 else ("None", "None")
                r = K.unlink_pins(bp, graph, a, pa, b, pb)
            elif what == "remove":
                r = K.remove_graph_node(bp, graph, mapping.get(op["remove"], op["remove"]))
            elif what == "set":
                a, pa = split_ref(op["set"][0], mapping)
                r = K.set_pin_default(bp, graph, a, pa, json_text(op["set"][1]))
            elif what == "prop":
                a, pa = split_ref(op["prop"][0], mapping)
                r = K.set_node_property(bp, graph, a, pa, json_text(op["prop"][1]))
            else:
                r = "Error: op %d has none of add, add_file, link, unlink, remove, set, prop" % i
        except (ValueError, IndexError, KeyError, TypeError) as e:
            r = "Error: op %d: %s" % (i, e)
        r = str(r)
        if r.startswith("Error"):
            ok = False
            log("ERROR " + r[len("Error: "):])
        else:
            log("  %s: %s" % (what, r[len("ok: "):] if r.startswith("ok: ") else r))
    return ok


def render_job(j):
    """Pictures: the widget tree (as at runtime) and/or graphs, as PNG files."""
    K = ue.KismoLibrary
    path = j["asset"]
    name = path.rsplit("/", 1)[1]
    log("--- render %s" % name)
    bp = find_asset(path)
    if not bp:
        log("ERROR %s not found" % path)
        return
    is_widget = isinstance(bp, ue.WidgetBlueprint)
    default = ["widget"] if is_widget else ["Material"] if isinstance(bp, ue.Material) else ["EventGraph"]
    what = j.get("what") or default
    if "all" in what:
        what = (["widget"] if is_widget else []) + [str(g) for g in K.list_graphs(bp)
                                                    if K.export_graph_nodes(bp, str(g))[0] > 0]
    for w in what:
        if w == "widget":
            if not is_widget:
                log("ERROR %s is not a widget Blueprint" % name)
                continue
            msgs = K.compile_with_log(bp)
            if any(m.startswith("Error") for m in msgs):
                log("ERROR %s does not compile; fix it before rendering" % name)
                continue
            out = os.path.join(j["out_dir"], "%s.widget.png" % name)
            bg = {"grey": (0.05, 0.05, 0.05, 1.0), "black": (0.0, 0.0, 0.0, 1.0), "white": (1.0, 1.0, 1.0, 1.0),
                  "transparent": (0.0, 0.0, 0.0, 0.0)}.get(j.get("background", "grey"), (0.05, 0.05, 0.05, 1.0))
            r = K.render_widget(bp, out, int(j.get("width", 1280)), int(j.get("height", 720)), ue.LinearColor(*bg))
        else:
            out = os.path.join(j["out_dir"], "%s.%s.png" % (name, w))
            r = K.render_graph(bp, w, out, int(j.get("max_size", 4096)))
        r = str(r)
        log(("%s/%s: %s" % (name, w, r[len("ok: "):])) if r.startswith("ok: ") else "ERROR %s/%s: %s" % (name, w, r))


def close_editors(bp):
    """In a live editor, close the asset's editor tabs before its graphs are replaced under them."""
    if hasattr(ue, "AssetEditorSubsystem"):
        try:
            ue.get_editor_subsystem(ue.AssetEditorSubsystem).close_all_editors_for_asset(bp)
        except Exception:
            pass


def run_jobs(jobs, sink=None):
    """Run a job list inside the editor. With sink (a list), messages go there instead of the log."""
    global _SINK, _LATER
    _SINK = sink
    # Check only: keep what each job made until the end, so a struct can use the enum of the job before it.
    _LATER = [] if jobs and all(j.get("dry_run") for j in jobs) else None
    try:
        for j in jobs:
            try:
                run_job(j)
            except Exception as e:  # one broken job must not stop the rest
                log("ERROR %s: %s: %s" % (j.get("name", j.get("asset")), type(e).__name__, e))
    finally:
        later, _LATER = _LATER or [], None
        if later:
            log("--- end of check: throwing the changes away")
        first = {}
        for asset, name, existed in later:  # an asset used by several jobs: its state before the first one counts
            first.setdefault(asset.get_path_name(), (asset, name, existed))
        for asset, name, existed in reversed(list(first.values())):  # users before what they use
            discard(asset, name, existed)
        _SINK = None
    return sink


def run_job(j):
    K = ue.KismoLibrary
    mode = j.get("mode", "")
    if mode.startswith("export"):
        export_job(j)
        return
    if mode == "render":
        render_job(j)
        return
    if mode in ("list_graphs", "compile", "check"):
        bp = find_asset(j["asset"])
        if not bp:
            log("ERROR %s not found" % j["asset"])
        elif mode == "check":
            name = j["asset"].rsplit("/", 1)[1]
            log("--- check %s" % j["asset"])
            msgs = K.compile_with_log(bp)
            for m in msgs:
                if not m.startswith("Note"):
                    log(m)
            for g in K.list_graphs(bp):
                hint_graph(bp, name, str(g))
            log("check %s: %d errors, nothing saved" % (name, len([m for m in msgs if is_error(m)])))
        elif mode == "list_graphs":
            kind = type(bp).__name__
            parent = "" if isinstance(bp, ue.Material) else ", parent %s" % parent_of(j["asset"])
            log("%s: %s%s" % (j["asset"], kind, parent))
            for g in K.list_graphs(bp):
                n, _ = K.export_graph_nodes(bp, g)
                log("  graph %s: %d nodes" % (g, n))
            if isinstance(bp, ue.WidgetBlueprint):
                n, _ = K.export_widget_tree(bp)
                log("  widget tree: %d widgets" % n)
        else:
            log("--- compile %s" % j["asset"])
            if j.get("save"):
                compile_and_save(bp, j["asset"].rsplit("/", 1)[1], existed=True)
            else:
                msgs = K.compile_with_log(bp)
                for m in msgs:
                    if not m.startswith("Note"):
                        log(m)
                log("%d errors (not saved)" % len([m for m in msgs if is_error(m)]))
        return
    kind = j.get("kind", "graph")
    name = j["asset"].rsplit("/", 1)[1]
    dry = bool(j.get("dry_run"))
    log("--- %s (%s %s%s)" % (j["name"], name, kind, ", check only" if dry else ""))
    if kind in ("struct", "enum"):
        make_type(j, dry)
        return
    bp = load_or_create(j)
    if not bp:
        log("ERROR %s not found" % j["asset"])
        return
    existed = j.get("_existed", True)
    close_editors(bp)
    if not add_members(bp, j):
        log("ERROR %s not saved (a member step failed)" % name)
        discard(bp, name, existed)
        return
    graphs = [j["graph"]] if j.get("graph") and kind in ("graph", "patch") else []

    if kind in ("variables", "members"):
        pass  # only the member steps above, then compile and save
    elif kind == "patch":
        log("%s/%s: patch" % (name, j.get("graph")))
        if not patch_graph(bp, j):
            log("ERROR %s not saved (a patch step failed)" % name)
            discard(bp, name, existed)
            return
    elif kind == "override":
        log("%s/%s: %s" % (name, j["graph"], K.add_override_forwarder(bp, j["graph"], j["text"])))
    elif kind == "graph":
        refused = 0
        with open(j["text"], encoding="utf-8") as f:
            text = f.read()
        want = len(re.findall(r"^Begin Object Class=", text, re.M))
        removed = 0
        if isinstance(bp, ue.Blueprint):
            # Empty and compile first. Otherwise the class still has the old functions, and the editor renames pasted
            # custom events that share their names (MyEvent -> MyEvent_0), breaking everything that calls them.
            removed = K.replace_graph_nodes(bp, j["graph"], "")[1]
            K.compile_with_log(bp)
        got, removed2, imported = K.replace_graph_nodes(bp, j["graph"], text)
        removed = removed or removed2
        if got < 0:
            log("ERROR %s has no graph %s (graphs: %s)" % (name, j["graph"], ", ".join(K.list_graphs(bp))))
            return
        log("%s/%s: %d old nodes removed, %d of %d imported" % (name, j["graph"], removed, got, want))
        if got != want:
            refused = want - got
            log("ERROR %d nodes refused by the editor" % refused)
            have = set(str(x) for x in imported)
            for cls_, nm in re.findall(r'^Begin Object Class=(\S+) Name="([^"]+)"', text, re.M):
                if nm not in have:
                    log("  missing: %s %s%s" % (cls_, nm, refused_reason(text, nm)))
    elif kind == "widget":
        with open(j["text"], encoding="utf-8") as f:
            text = f.read()
        got = K.replace_widget_tree(bp, text)
        log("%s/Designer: %d widgets imported" % (name, got))
        if got <= 0:
            log("ERROR no widgets imported")
    else:
        log("ERROR unknown kind %s" % kind)
        discard(bp, name, existed)
        return
    compile_and_save(bp, name, existed=existed, dry=dry, graphs=graphs, refused=refused if kind == "graph" else 0)


def refused_reason(text, node):
    """Why the editor may have refused a node: the function it calls, for a typo or a function Blueprints can't call."""
    m = re.search(r'^Begin Object Class=\S+ Name="%s".*?^End Object' % re.escape(node), text, re.M | re.S)
    if not m:
        return ""
    ref = re.search(r"(?:FunctionReference|EventReference)=\((?:MemberParent=[^']*'([^']+)'\"?,)?MemberName=\"([^\"]+)\"",
                    m.group(0))
    if not ref:
        return ""
    owner = ref.group(1).rsplit(".", 1)[-1] if ref.group(1) else "this Blueprint"
    return " (calls %s on %s: no such function, or one Blueprints may not call)" % (ref.group(2), owner)


def make_type(j, dry):
    """Kind struct or enum: create the asset or add the missing fields/entries, then save (or throw away)."""
    K, path = ue.KismoLibrary, j["asset"]
    name = path.rsplit("/", 1)[1]
    existed = ue.EditorAssetLibrary.does_asset_exist(path)
    if j["kind"] == "struct":
        ok = report(name, K.create_struct(path, j.get("fields", [])))
    else:
        ok = report(name, K.create_enum(path, j.get("entries", [])))
    asset = find_asset(path)
    if not asset:
        return
    if dry or not ok:
        if not ok:
            log("ERROR %s not saved" % name)
        else:
            log("check %s: ok, nothing saved" % name)
        discard(asset, name, existed)
    else:
        log("%s saved: %s" % (name, ue.EditorAssetLibrary.save_loaded_asset(asset, only_if_is_dirty=False)))


def run_inside():
    with open(os.environ["KISMO_JOB"], encoding="utf-8") as f:
        run_jobs(json.load(f))
    if os.environ.get("KISMO_QUIT"):
        ue.SystemLibrary.quit_editor()


if IN_EDITOR and os.environ.get("KISMO_JOB"):
    run_inside()
elif __name__ == "__main__":
    run_outside()
