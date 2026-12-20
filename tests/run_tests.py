"""Kismo's test suite: the round trips from the changelog, run against every installed Unreal Engine.

For each engine it makes a fresh test project in a work folder (outside the repo), puts the Kismo plugin in it and
runs the checks headless, with the Python tools of this checkout:

    python tests/run_tests.py --zips path/to/release-zips          # plugin binaries from Kismo-*-UE5.x-Win64.zip
    python tests/run_tests.py --plugin 5.8=C:/build/Kismo_UE5.8      # a built plugin folder (BuildPlugin -Package)
    python tests/run_tests.py --build                                # build the plugin with RunUAT first (slow)

    --engine 5.8 (repeatable; default: every installed 5.x engine)   --quick  (no renders, no template project)
    --only roundtrip,errors  (run some tests)                         --work DIR (default: %TEMP%/kismo-tests)

Each call starts UnrealEditor-Cmd, so a full run takes some minutes per engine. It prints a table and exits with 1
if anything failed; the logs of every step are in the work folder. Live mode (a running editor) is not covered here.
Needs Windows, Python 3.9+ and the engines; nothing else.
"""
import argparse
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = os.path.join(REPO, "python")
sys.path.insert(0, PY)
import kismo_describe  # noqa: E402
import kismo_mcp  # noqa: E402
import kismo_nodes  # noqa: E402

APPLY = os.path.join(PY, "kismo_apply.py")
MCP = os.path.join(PY, "kismo_mcp.py")
EXAMPLE = os.path.join(REPO, "examples", "hello", "kismo.json")
EX = "/Game/KismoExample/"
T = "/Game/KismoTests/"
OK_STATUS = "Status: 0 errors, 0 warnings"


# ---------------------------------------------------------------------------------------------------------------
# Engines and the plugin
# ---------------------------------------------------------------------------------------------------------------
def is_engine(path):
    return os.path.isfile(os.path.join(path, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe"))


def engine_version(path):
    try:
        with open(os.path.join(path, "Engine", "Build", "Build.version"), encoding="utf-8-sig") as f:
            v = json.load(f)
        return "%d.%d" % (v["MajorVersion"], v["MinorVersion"])
    except (OSError, ValueError, KeyError):
        return None


def installed_engines():
    """{"5.8": "C:/Program Files/Epic Games/UE_5.8", ...} from the launcher's list and the default folder."""
    found = []
    dat = os.path.join(os.environ.get("PROGRAMDATA", "C:/ProgramData"), "Epic", "UnrealEngineLauncher",
                       "LauncherInstalled.dat")
    try:
        with open(dat, encoding="utf-8") as f:
            found += [e.get("InstallLocation", "") for e in json.load(f).get("InstallationList", [])
                      if str(e.get("AppName", "")).startswith("UE_")]
    except (OSError, ValueError):
        pass
    found += glob.glob(os.path.join(os.environ.get("PROGRAMFILES", "C:/Program Files"), "Epic Games", "UE_5.*"))
    engines = {}
    for path in found:
        if path and is_engine(path):
            v = engine_version(path)
            if v:
                engines.setdefault(v, os.path.normpath(path))
    return dict(sorted(engines.items(), key=lambda kv: [int(x) for x in kv[0].split(".")]))


def plugin_version(folder):
    with open(os.path.join(folder, "Kismo.uplugin"), encoding="utf-8-sig") as f:
        return json.load(f).get("VersionName")


def plugin_from_zip(zips, ver, dest):
    """Unpacks the Kismo folder of Kismo-*-UE<ver>-Win64.zip (the newest) to dest. Returns dest or None."""
    cands = sorted(glob.glob(os.path.join(zips, "Kismo-*-UE%s-Win64.zip" % ver)) +
                   glob.glob(os.path.join(zips, "**", "Kismo-*-UE%s-Win64.zip" % ver), recursive=True),
                   key=os.path.getmtime)
    if not cands:
        return None
    shutil.rmtree(dest, ignore_errors=True)
    with zipfile.ZipFile(cands[-1]) as z:
        for info in z.infolist():
            parts = info.filename.split("/")
            if len(parts) > 2 and parts[1] == "Kismo" and not info.is_dir():
                out = os.path.join(dest, *parts[2:])
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(info) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
    return dest


def plugin_by_build(engine, work):
    """Builds the plugin of this checkout with RunUAT BuildPlugin into the work folder."""
    out = os.path.join(work, "build")
    shutil.rmtree(out, ignore_errors=True)
    uat = os.path.join(engine, "Engine", "Build", "BatchFiles", "RunUAT.bat")
    log_path = os.path.join(work, "build.log")
    with open(log_path, "w", encoding="utf-8") as log:
        r = subprocess.run([uat, "BuildPlugin", "-Plugin=" + os.path.join(REPO, "Kismo", "Kismo.uplugin"),
                            "-Package=" + out, "-TargetPlatforms=Win64", "-Rocket"],
                           stdout=log, stderr=subprocess.STDOUT)
    if r.returncode != 0 or not os.path.isdir(os.path.join(out, "Binaries")):
        raise RuntimeError("BuildPlugin failed, see " + log_path)
    return out


def make_project(folder, name, ver, plugin):
    """A fresh project with the plugin, Python, editor scripting and Remote Execution."""
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "Config"))
    os.makedirs(os.path.join(folder, "Content"))
    copy_plugin(plugin, folder)
    with open(os.path.join(folder, name + ".uproject"), "w", encoding="utf-8") as f:
        json.dump({"FileVersion": 3, "EngineAssociation": ver, "Category": "", "Description": "",
                   "Plugins": [{"Name": n, "Enabled": True}
                               for n in ("Kismo", "PythonScriptPlugin", "EditorScriptingUtilities")]}, f, indent="\t")
    with open(os.path.join(folder, "Config", "DefaultEngine.ini"), "w", encoding="utf-8") as f:
        f.write("[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=True\n")
    return os.path.join(folder, name + ".uproject")


def copy_plugin(plugin, project_folder):
    dest = os.path.join(project_folder, "Plugins", "Kismo")
    shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(plugin, dest, ignore=shutil.ignore_patterns("Intermediate", "*.pdb"))


# ---------------------------------------------------------------------------------------------------------------
# Running Kismo
# ---------------------------------------------------------------------------------------------------------------
class Fail(Exception):
    pass


class Env:
    def __init__(self, ver, engine, project, work):
        self.ver, self.engine, self.project, self.work = ver, engine, project, work
        self.calls = 0

    def path(self, *parts):
        p = os.path.join(self.work, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def run(self, jobs=None, args=(), config=None, label="call", project=None):
        """kismo_apply with these jobs (or an existing config). Returns (exit code, output); the output is logged."""
        self.calls += 1
        if config is None:
            config = self.path("configs", "%02d_%s.json" % (self.calls, label))
            with open(config, "w", encoding="utf-8") as f:
                json.dump({"engine": self.engine, "project": project or self.project, "jobs": jobs}, f, indent=1)
            extra = []
        else:
            extra = ["--engine", self.engine, "--project", project or self.project]
        r = subprocess.run([sys.executable, APPLY, "--config", config] + extra + list(args),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600)
        out = r.stdout + r.stderr
        with open(self.path("logs", "%02d_%s.log" % (self.calls, label)), "w", encoding="utf-8") as f:
            f.write(out)
        return r.returncode, out

    def apply_ok(self, jobs, label, args=(), project=None):
        code, out = self.run(jobs, args, label=label, project=project)
        errors = [l for l in out.splitlines() if l.startswith("ERROR")]
        if code != 0 or errors or OK_STATUS not in out:
            raise Fail("%s: %s" % (label, (errors or ["exit %d, no clean status" % code])[0]))
        return out

    def export(self, assets, label, project=None):
        out_dir = self.path("exports", "%02d_%s" % (self.calls + 1, label), "x")
        out_dir = os.path.dirname(out_dir)
        shutil.rmtree(out_dir, ignore_errors=True)
        args = ["--export", out_dir]
        for a in assets:
            args += ["--asset", a]
        code, out = self.run({}, args, label="export_" + label, project=project)
        if code != 0 or "ERROR" in out:
            raise Fail("export %s: %s" % (label, next((l for l in out.splitlines() if "ERROR" in l), "exit %d" % code)))
        return out_dir

    def mcp(self, requests, cwd):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                             "clientInfo": {"name": "kismo-tests", "version": "1"}}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"}]
        for i, (name, args) in enumerate(requests):
            lines.append({"jsonrpc": "2.0", "id": 10 + i, "method": "tools/call",
                          "params": {"name": name, "arguments": args}})
        env = dict(os.environ, KISMO_MODE="headless")
        r = subprocess.run([sys.executable, MCP], input="\n".join(json.dumps(l) for l in lines) + "\n", cwd=cwd,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3600, env=env)
        answers = {}
        for line in r.stdout.splitlines():
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if m.get("id", 0) >= 10:
                answers[m["id"] - 10] = m.get("result") or {"isError": True, "content": [{"text": str(m.get("error"))}]}
        return [answers.get(i, {"isError": True, "content": [{"text": "no answer: " + r.stderr[-400:]}]})
                for i in range(len(requests))]


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def same_graph(a_path, b_path, rename=()):
    """(True, "") if two exported graphs are the same in nodes, names, values and links."""
    a, b = read(a_path), read(b_path)
    for old, new in rename:
        a = a.replace(old, new)
    d = kismo_describe.diff(a, b, a_path, b_path)
    return d.rstrip().endswith("(no differences)"), d


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


# ---------------------------------------------------------------------------------------------------------------
# The tests. Each raises Fail with the reason, or returns a short note.
# ---------------------------------------------------------------------------------------------------------------
def t_status(env):
    """MCP server started in the project folder finds project and engine by itself."""
    r = env.mcp([("kismo_status", {})], os.path.dirname(env.project))[0]
    text = r["content"][0]["text"]
    want = ["engine: " + os.path.normpath(env.engine), "Kismo plugin in the project: yes",
            "Remote Execution enabled in DefaultEngine.ini: yes"]
    missing = [w for w in want if w.lower() not in text.lower()]
    if r.get("isError") or missing:
        raise Fail("kismo_status: missing %s in: %s" % (missing, text[:300]))
    return text.splitlines()[0]


def t_example(env):
    """examples/hello runs clean, and again (every step can run twice)."""
    for label in ("example", "example_again"):
        code, out = env.run(config=EXAMPLE, label=label)
        errors = [l for l in out.splitlines() if l.startswith("ERROR")]
        n = out.count(OK_STATUS)
        if code != 0 or errors or n < 7:
            raise Fail("%s: %s" % (label, (errors or ["exit %d, %d clean statuses" % (code, n)])[0]))
    return "%d jobs clean, twice" % n


def t_roundtrip(env):
    """Export, apply the text back, export: every graph, widget tree and material identical (names included)."""
    assets = [EX + "BP_KismoHello", EX + "WBP_KismoHello", EX + "M_KismoHello", EX + "BP_KismoChest"]
    first = env.export(assets, "rt1")
    jobs = {}
    for f in sorted(glob.glob(os.path.join(first, "*.txt"))):
        name, part = os.path.basename(f)[:-4].split(".", 1)
        asset = next(a for a in assets if a.endswith("/" + name))
        if part == "widget":
            jobs[name + "_widget"] = {"asset": asset, "kind": "widget", "text": f}
        else:
            jobs[name + "_" + part] = {"asset": asset, "kind": "graph", "graph": part, "text": f}
    if len(jobs) < 6:
        raise Fail("only %d graphs exported" % len(jobs))
    env.apply_ok(jobs, "rt_apply")
    second = env.export(assets, "rt2")
    for f in sorted(glob.glob(os.path.join(first, "*.txt"))):
        g = os.path.join(second, os.path.basename(f))
        if not os.path.isfile(g):
            raise Fail("%s missing after the round trip" % os.path.basename(f))
        if os.path.basename(f).endswith(".widget.txt"):
            if read(f) != read(g):
                raise Fail("widget tree changed: " + os.path.basename(f))
            continue
        same, d = same_graph(f, g)
        if not same:
            raise Fail("%s changed:\n%s" % (os.path.basename(f), d[-600:]))
    return "%d graphs and trees identical" % len(jobs)


def t_members(env):
    """A Blueprint's members (interface, variables with options, set/map, functions, dispatchers, components,
    defaults) rebuild in another Blueprint, with its graphs, identically."""
    first = env.export([EX + "BP_KismoChest"], "mem1")
    jobs = {"copy": {"asset": T + "BP_ChestCopy", "kind": "members",
                     "members_file": os.path.join(first, "BP_KismoChest.members.json")}}
    graphs = {}
    for f in glob.glob(os.path.join(first, "BP_KismoChest.*.txt")):
        part = os.path.basename(f)[len("BP_KismoChest."):-4]
        text = read(f).replace(EX + "BP_KismoChest", T + "BP_ChestCopy")
        p = env.path("texts", "chest_" + part + ".txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        graphs[part] = p
        jobs["g_" + part] = {"asset": T + "BP_ChestCopy", "kind": "graph", "graph": part, "text": p}
    env.apply_ok(jobs, "mem_rebuild")
    second = env.export([T + "BP_ChestCopy"], "mem2")
    a = json.loads(read(os.path.join(first, "BP_KismoChest.members.json")))
    b = json.loads(read(os.path.join(second, "BP_ChestCopy.members.json")))
    for k in sorted(set(a) | set(b)):
        if k != "asset" and a.get(k) != b.get(k):
            raise Fail("members differ in %s:\n  %s\n  %s" % (k, json.dumps(a.get(k))[:300], json.dumps(b.get(k))[:300]))
    for part, p in graphs.items():
        same, d = same_graph(p, os.path.join(second, "BP_ChestCopy.%s.txt" % part))
        if not same:
            raise Fail("graph %s changed:\n%s" % (part, d[-600:]))
    if not a.get("interfaces") or not any("map<" in v["type"] for v in a["variables"]):
        raise Fail("the example chest lost its interface or map")
    return "members + %d graphs identical" % len(graphs)


def t_options(env):
    """Variable options: set, exported, switched off again; checked by the export."""
    on = [{"name": "Health", "type": "float", "default": 100, "category": "Stats", "tooltip": "Hit points",
           "instance_editable": True, "expose_on_spawn": True, "replication": "repnotify",
           "replication_condition": "OwnerOnly"},
          {"name": "Ammo", "type": "int", "category": "Stats|Weapon", "read_only": True, "private": True,
           "replication": "replicated"}]
    env.apply_ok({"on": {"asset": T + "BP_Options", "kind": "members", "create": "/Script/Engine.Actor",
                         "variables": on}}, "options_on")
    m = json.loads(read(os.path.join(env.export([T + "BP_Options"], "opt1"), "BP_Options.members.json")))
    got = {v["name"]: v for v in m["variables"]}
    for want in on:
        for k, val in want.items():
            if k != "default" and got.get(want["name"], {}).get(k) != val:
                raise Fail("%s.%s: exported %r, wanted %r" % (want["name"], k, got.get(want["name"], {}).get(k), val))
    if "OnRep_Health" not in [f["name"] for f in m["functions"]]:
        raise Fail("repnotify made no OnRep_Health")
    env.apply_ok({"off": {"asset": T + "BP_Options", "kind": "members", "variables": [
        {"name": "Health", "type": "float", "category": "", "tooltip": "", "instance_editable": False,
         "expose_on_spawn": False, "replication": "none"},
        {"name": "Ammo", "type": "int", "read_only": False, "private": False}]}}, "options_off")
    m = json.loads(read(os.path.join(env.export([T + "BP_Options"], "opt2"), "BP_Options.members.json")))
    got = {v["name"]: v for v in m["variables"]}
    left = {k for k in got["Health"] if k not in ("name", "type", "default")}
    if left or set(got["Ammo"]) - {"name", "type", "category", "replication", "default"}:
        raise Fail("options left after switching off: %s / %s" % (got["Health"], got["Ammo"]))
    return "9 options on and off"


def t_containers_interfaces(env):
    """Sets, maps and interfaces from nothing, rebuilt elsewhere; an interface event from kismo_nodes wired."""
    jobs = {
        "item": {"asset": T + "S_Item", "kind": "struct", "fields": ["Id:name", "Count:int"]},
        "bpi": {"asset": T + "BPI_Usable", "kind": "members", "create": "interface",
                "functions": [{"name": "Use", "inputs": ["ByWho:object:Actor"]},
                              {"name": "CanUse", "inputs": ["ByWho:object:Actor"], "outputs": ["Ok:bool"]}]},
        "bp": {"asset": T + "BP_Store", "kind": "members", "create": "/Script/Engine.Actor",
               "interfaces": [T + "BPI_Usable", "/Script/Engine.Interface_AssetUserData"],
               "variables": [{"name": "Labels", "type": "set<name>", "default": '("Gold","Wood")'},
                             {"name": "Stock", "type": "map<name, int>", "default": '(("Gold",3),("Wood",12))'},
                             {"name": "Items", "type": "map<string, struct:%sS_Item>" % T},
                             {"name": "Owners", "type": "set<object:Actor>"}],
               "functions": [{"name": "Count", "inputs": ["Wanted:set<name>", "Prices:map<name, float>"],
                              "outputs": ["Total:map<name, int>"]}],
               "dispatchers": [{"name": "OnStock", "params": ["Changes:map<name, int>"]}]},
    }
    env.apply_ok(jobs, "containers")
    kismo_nodes.reset_names()
    ev = kismo_nodes.interface_event(T + "BPI_Usable", "Use", 0, 0)
    say = kismo_nodes.print_string("used", 300, 0)
    kismo_nodes.link(ev, "then", say, "execute")
    p = env.path("texts", "use_event.txt")
    with open(p, "w", encoding="utf-8") as f:
        f.write(kismo_nodes.to_text([ev, say]))
    env.apply_ok({"ev": {"asset": T + "BP_Store", "kind": "graph", "graph": "EventGraph", "text": p}}, "iface_event")
    first = env.export([T + "BP_Store", T + "BPI_Usable"], "cont1")
    m = json.loads(read(os.path.join(first, "BP_Store.members.json")))
    types = {v["name"]: v["type"] for v in m["variables"]}
    want = {"Labels": "set<name>", "Stock": "map<name, int>", "Owners": "set<object:/Script/Engine.Actor>"}
    for k, v in want.items():
        if types.get(k) != v:
            raise Fail("%s exported as %r, wanted %r" % (k, types.get(k), v))
    if not types.get("Items", "").startswith("map<string, struct:" + T + "S_Item"):
        raise Fail("Items exported as %r" % types.get("Items"))
    if len(m.get("interfaces", [])) != 2:
        raise Fail("interfaces exported: %s" % m.get("interfaces"))
    if json.loads(read(os.path.join(first, "BPI_Usable.members.json"))).get("create") != "interface":
        raise Fail("the Blueprint Interface doesn't export as create: interface")
    desc = kismo_describe.describe(read(os.path.join(first, "BP_Store.EventGraph.txt"))) \
        if hasattr(kismo_describe, "describe") else read(os.path.join(first, "BP_Store.EventGraph.txt"))
    if "Use" not in desc or not os.path.isfile(os.path.join(first, "BP_Store.CanUse.txt")):
        raise Fail("interface event or the CanUse graph missing")
    # rebuild everything in another folder from the export
    U = T + "Copy/"
    ren = [(T + "BPI_Usable", U + "BPI_Usable"), (T + "BP_Store", U + "BP_Store")]
    jobs = {}
    for n in ("BPI_Usable", "BP_Store"):
        text = read(os.path.join(first, n + ".members.json"))
        for a, b in ren:
            text = text.replace(a, b)
        mem = json.loads(text)
        mem.pop("asset", None)
        jobs["m_" + n] = dict(mem, asset=U + n, kind="members")
    for f in glob.glob(os.path.join(first, "BP_Store.*.txt")):
        part = os.path.basename(f)[len("BP_Store."):-4]
        text = read(f)
        for a, b in ren:
            text = text.replace(a, b)
        p = env.path("texts", "store_" + part + ".txt")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        jobs["g_" + part] = {"asset": U + "BP_Store", "kind": "graph", "graph": part, "text": p}
    env.apply_ok(jobs, "cont_rebuild")
    second = env.export([U + "BP_Store", U + "BPI_Usable"], "cont2")
    for n in ("BP_Store", "BPI_Usable"):
        a = read(os.path.join(first, n + ".members.json"))
        for x, y in ren:
            a = a.replace(x, y)
        a, b = json.loads(a), json.loads(read(os.path.join(second, n + ".members.json")))
        a.pop("asset"), b.pop("asset")
        if a != b:
            raise Fail("%s members differ after the rebuild" % n)
    for f in glob.glob(os.path.join(first, "BP_Store.*.txt")):
        same, d = same_graph(f, os.path.join(second, os.path.basename(f)), ren)
        if not same:
            raise Fail("%s changed:\n%s" % (os.path.basename(f), d[-600:]))
    return "set, map, 2 interfaces, interface event; rebuild identical"


def t_patch_check(env):
    """A patch with --check compiles but saves nothing."""
    before = read(os.path.join(env.export([EX + "BP_KismoHello"], "chk1"), "BP_KismoHello.EventGraph.txt"))
    node = next((re.search(r'Name="([^"]+)"', b).group(1) for b in before.split("Begin Object")[1:]
                 if 'PinName="InString"' in b), None)
    if not node:
        raise Fail("no Print String in the example graph")
    code, out = env.run({"p": {"asset": EX + "BP_KismoHello", "kind": "patch", "graph": "EventGraph",
                               "ops": [{"set": [node + ".InString", "changed by a check"]}]}},
                        ["--check"], label="patch_check")
    if code != 0 or OK_STATUS not in out or "ERROR" in out:
        raise Fail("check run: " + out.strip().splitlines()[-1])
    after = read(os.path.join(env.export([EX + "BP_KismoHello"], "chk2"), "BP_KismoHello.EventGraph.txt"))
    if "changed by a check" in after:
        raise Fail("--check saved the change")
    return "checked, not saved"


ERROR_CASES = [
    ({"variables": [{"name": "V", "type": "set<text>"}]}, "can't be a set element"),
    ({"variables": [{"name": "V", "type": "map<name>"}]}, "a map is map<key, value>"),
    ({"variables": [{"name": "V", "type": "set<int[]>"}]}, "don't nest containers"),
    ({"variables": [{"name": "V", "type": "set<name"}]}, "ends with >"),
    ({"variables": [{"name": "V", "type": "floaty"}]}, "unknown type"),
    ({"variables": [{"name": "Tags", "type": "int"}]}, "already has a property Tags"),
    ({"variables": [{"name": "V", "type": "bool", "replicaton": "replicated"}]}, "unknown option replicaton"),
    ({"variables": [{"name": "V", "type": "bool", "replication_condition": "OwnerOnly"}]}, "needs replication"),
    ({"variables": [{"name": "V", "type": "bool", "replication": "replicated", "replication_condition": "Sometimes"}]},
     "unknown replication_condition"),
    ({"interfaces": ["/Script/Engine.Actor"]}, "is not an interface"),
    ({"defaults": {"NetUpdateFrequency": "abc"}}, "takes a number, not abc"),
]


def t_errors(env):
    """Wrong input is refused with its message, and nothing is saved."""
    jobs = {}
    for i, (job, _) in enumerate(ERROR_CASES):
        jobs["bad%02d" % i] = dict(job, asset=T + "BP_Bad%02d" % i, kind="members", create="/Script/Engine.Actor")
    code, out = env.run(jobs, label="errors")
    blocks = re.split(r"(?m)^--- ", out)
    for i, (job, msg) in enumerate(ERROR_CASES):
        block = next((b for b in blocks if b.startswith("bad%02d " % i)), "")
        if "ERROR" not in block or (msg and msg not in block):
            raise Fail("case %d (%s) not refused as expected:\n%s" % (i, msg or json.dumps(job), block[:400]))
        if "removed again" not in block and "not saved" not in block:
            raise Fail("case %d: the Blueprint may have been saved:\n%s" % (i, block[:400]))
    if code == 0:
        raise Fail("exit code 0 with errors")
    return "%d wrong inputs refused" % len(ERROR_CASES)


def t_render(env):
    """Pictures of a graph, a widget at runtime and a material."""
    out_dir = env.path("render", "x")
    out_dir = os.path.dirname(out_dir)
    shutil.rmtree(out_dir, ignore_errors=True)
    code, out = env.run({}, ["--render", out_dir, "--asset", EX + "BP_KismoHello", "--asset", EX + "WBP_KismoHello",
                             "--asset", EX + "M_KismoHello"], label="render")
    want = {"BP_KismoHello.EventGraph.png": None, "WBP_KismoHello.widget.png": (1280, 720),
            "M_KismoHello.Material.png": None}
    for name, size in want.items():
        p = os.path.join(out_dir, name)
        if not os.path.isfile(p) or os.path.getsize(p) < 2000:
            raise Fail("%s missing or empty (%s)" % (name, next((l for l in out.splitlines() if "ERROR" in l), "")))
        got = png_size(p)
        if not got or (size and got != size):
            raise Fail("%s is %s, wanted %s" % (name, got, size))
    return "3 pictures"


def t_template(env, plugin):
    """Epic's Third Person template: every graph and the variables of character and controller round-trip, and an
    Animation Blueprint is made on its mannequin skeleton."""
    src = os.path.join(env.engine, "Templates", "TP_ThirdPersonBP")
    if not os.path.isdir(src):
        return "skipped (no Third Person template in this engine)"
    folder = os.path.join(env.work, "TP")
    shutil.rmtree(folder, ignore_errors=True)
    shutil.copytree(src, folder)
    defs = read(os.path.join(folder, "Config", "TemplateDefs.ini"))
    for pack in re.findall(r'(?m)^SharedContentPacks=\(MountName="(\w+)"', defs):
        content = os.path.join(env.engine, "Templates", "TemplateResources", "High", pack, "Content")
        if os.path.isdir(content):
            shutil.copytree(content, os.path.join(folder, "Content"), dirs_exist_ok=True)
    old = glob.glob(os.path.join(folder, "*.uproject"))[0]
    with open(old, encoding="utf-8-sig") as f:
        up = json.load(f)
    os.remove(old)
    up["EngineAssociation"] = env.ver
    names = {p["Name"] for p in up.get("Plugins", [])}
    up.setdefault("Plugins", []).extend({"Name": n, "Enabled": True}
                                        for n in ("Kismo", "PythonScriptPlugin", "EditorScriptingUtilities")
                                        if n not in names)
    project = os.path.join(folder, "TP.uproject")
    with open(project, "w", encoding="utf-8") as f:
        json.dump(up, f, indent="\t")
    with open(os.path.join(folder, "Config", "DefaultEngine.ini"), "a", encoding="utf-8") as f:
        f.write("\n[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\nbRemoteExecution=True\n")
    copy_plugin(plugin, folder)
    B = "/Game/ThirdPerson/Blueprints/"
    assets = [B + os.path.basename(f)[:-len(".uasset")] for f in
              sorted(glob.glob(os.path.join(folder, "Content", "ThirdPerson", "Blueprints", "BP_*.uasset")))]
    if not any(a.endswith("Character") for a in assets):
        raise Fail("no character Blueprint in the template: %s" % assets)
    first = env.export(assets, "tp1", project=project)
    jobs = {}
    for f in sorted(glob.glob(os.path.join(first, "*.txt"))):
        name, part = os.path.basename(f)[:-4].split(".", 1)
        jobs[name + "_" + part] = {"asset": B + name, "kind": "graph", "graph": part, "text": f}
    for a in assets:
        n = a.rsplit("/", 1)[1]
        jobs[n + "_members"] = {"asset": "/Game/KismoTests/" + n + "Copy", "kind": "members",
                                "members_file": os.path.join(first, n + ".members.json")}
    env.apply_ok(jobs, "tp_apply", project=project)
    second = env.export(assets + ["/Game/KismoTests/" + a.rsplit("/", 1)[1] + "Copy" for a in assets], "tp2",
                        project=project)
    for f in sorted(glob.glob(os.path.join(first, "*.txt"))):
        same, d = same_graph(f, os.path.join(second, os.path.basename(f)))
        if not same:
            raise Fail("%s changed:\n%s" % (os.path.basename(f), d[-600:]))
    for a in assets:
        n = a.rsplit("/", 1)[1]
        x = json.loads(read(os.path.join(first, n + ".members.json")))["variables"]
        y = json.loads(read(os.path.join(second, n + "Copy.members.json")))["variables"]
        if x != y:
            raise Fail("%s variables differ in the copy" % n)
    note = "%d graphs + variables" % len(glob.glob(os.path.join(first, "*.txt")))
    skel = []
    for pattern in ("SK_Mannequin_Skeleton.uasset", "SK_Mannequin.uasset", "*_Skeleton.uasset"):
        skel = skel or glob.glob(os.path.join(folder, "Content", "**", pattern), recursive=True)
    if not skel:
        raise Fail("no mannequin skeleton in the template content, so no Animation Blueprint test")
    if skel:
        rel = os.path.relpath(skel[0], os.path.join(folder, "Content"))[:-len(".uasset")].replace(os.sep, "/")
        env.apply_ok({"abp": {"asset": "/Game/KismoTests/ABP_Test", "kind": "members",
                              "create": "/Script/Engine.AnimInstance", "skeleton": "/Game/" + rel,
                              "variables": [{"name": "Speed", "type": "float", "category": "Anim"}]}},
                     "tp_abp", project=project)
        a1 = env.export(["/Game/KismoTests/ABP_Test"], "abp1", project=project)
        f = os.path.join(a1, "ABP_Test.AnimGraph.txt")
        env.apply_ok({"g": {"asset": "/Game/KismoTests/ABP_Test", "kind": "graph", "graph": "AnimGraph", "text": f}},
                     "tp_abp_rt", project=project)
        a2 = env.export(["/Game/KismoTests/ABP_Test"], "abp2", project=project)
        same, d = same_graph(f, os.path.join(a2, "ABP_Test.AnimGraph.txt"))
        if not same:
            raise Fail("AnimGraph changed:\n" + d[-600:])
        note += ", Animation Blueprint"
    return note


def t_setup(env, plugin):
    """kismo_setup.py on a bare project: preview changes nothing, install backs up and installs, a second install
    changes nothing, verify builds the example without saving, restore gives back the project byte for byte."""
    kit = os.path.join(env.work, "kit")
    shutil.rmtree(kit, ignore_errors=True)
    shutil.copytree(plugin, os.path.join(kit, "Kismo"), ignore=shutil.ignore_patterns("Intermediate", "*.pdb"))
    shutil.copytree(PY, os.path.join(kit, "python"), ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(os.path.dirname(EXAMPLE), os.path.join(kit, "examples", "hello"))
    folder = os.path.join(env.work, "SetupProject")
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(os.path.join(folder, "Config"))
    os.makedirs(os.path.join(folder, "Plugins", "OtherTool"))
    up = os.path.join(folder, "SetupProject.uproject")
    files = {
        up: '{\r\n\t"FileVersion": 3,\r\n\t"EngineAssociation": "%s",\r\n\t"Plugins": [\r\n\t\t{\r\n'
            '\t\t\t"Name": "PythonScriptPlugin",\r\n\t\t\t"Enabled": false\r\n\t\t}\r\n\t]\r\n}\r\n' % env.ver,
        os.path.join(folder, "Config", "DefaultEngine.ini"):
            "[/Script/EngineSettings.GameMapsSettings]\r\nGameDefaultMap=/Engine/Maps/Entry\r\n\r\n"
            "[/Script/PythonScriptPlugin.PythonScriptPluginSettings]\r\nbRemoteExecution=False\r\n",
        os.path.join(folder, ".mcp.json"): '{"mcpServers": {"other": {"command": "node", "args": ["x.js"]}}}\n',
        os.path.join(folder, "Plugins", "OtherTool", "OtherTool.uplugin"): '{"FileVersion": 3}\n',
    }
    for path, text in files.items():
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    script = os.path.join(kit, "python", "kismo_setup.py")

    def setup(*a):
        r = subprocess.run([sys.executable, script] + list(a) + ["--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=3600)
        with open(env.path("logs", "setup_%s.log" % a[0]), "a", encoding="utf-8") as f:
            f.write(r.stdout + r.stderr)
        try:
            return json.loads(r.stdout)
        except ValueError:
            raise Fail("kismo_setup %s: no JSON: %s" % (a[0], (r.stdout + r.stderr)[-300:]))

    def status(res):
        return {s["step"]: s["status"] for s in res["steps"]}

    res = setup("install", up, "--dry-run")
    if not res["ok"] or any(read(p) != t.replace("\r\n", "\n") for p, t in files.items()) or \
            os.path.isdir(os.path.join(folder, "Plugins", "Kismo")):
        raise Fail("the preview changed something or failed: %s" % res)
    res = setup("install", up)
    st = status(res)
    want = {"backup": "done", "plugin": "done", "uproject": "done", "remote_execution": "done", "mcp": "done",
            "other_plugins": "ok"}
    if not res["ok"] or st != want:
        raise Fail("install: %s" % res.get("problems") or st)
    with open(os.path.join(folder, "Config", "DefaultEngine.ini"), encoding="utf-8", newline="") as f:
        ini = f.read()
    if "bRemoteExecution=True\r\n" not in ini or ini.count("\n") != ini.count("\r\n"):
        raise Fail("DefaultEngine.ini lost its CRLF line ends or Remote Execution: %r" % ini)
    servers = json.loads(read(os.path.join(folder, ".mcp.json")))["mcpServers"]
    if set(servers) != {"other", "kismo"}:
        raise Fail(".mcp.json servers: %s" % sorted(servers))
    res = setup("install", up)
    if set(status(res).values()) - {"ok", "skipped"}:
        raise Fail("a second install changed something: %s" % status(res))
    res = setup("verify", up)
    if not res["ok"] or status(res).get("build_test") != "ok":
        raise Fail("verify: %s" % [s["detail"] for s in res["steps"] if s["status"] != "ok"])
    res = setup("restore", up)
    if not res["ok"]:
        raise Fail("restore: %s" % res.get("problems"))
    for path, text in files.items():
        with open(path, encoding="utf-8", newline="") as f:
            if f.read() != text:
                raise Fail("restore: %s is not as before" % os.path.relpath(path, folder))
    if os.path.isdir(os.path.join(folder, "Plugins", "Kismo")):
        raise Fail("restore left Plugins/Kismo")
    return "preview, install, no-op reinstall, verify, restore byte for byte"


TESTS = [("status", t_status), ("example", t_example), ("roundtrip", t_roundtrip), ("members", t_members),
         ("options", t_options), ("containers", t_containers_interfaces), ("patch_check", t_patch_check),
         ("errors", t_errors), ("render", t_render), ("template", t_template), ("installer", t_setup)]
SLOW = {"render", "template"}
NEEDS_EXAMPLE = {"roundtrip", "members", "patch_check", "render"}


# ---------------------------------------------------------------------------------------------------------------
def offline_checks():
    """Checks that need no engine: the Python tools load, kismo_nodes writes what the editor expects."""
    kismo_nodes.reset_names()
    ev = kismo_nodes.interface_event("/Game/A/BPI_U", "Use", 0, 0)
    assert "MemberParent=\"/Script/CoreUObject.Class'/Game/A/BPI_U.BPI_U_C'\",MemberName=\"Use\"" in ev.text()
    ev = kismo_nodes.interface_event("/Script/Engine.Interface_AssetUserData", "X", 0, 0)
    assert "'/Script/Engine.Interface_AssetUserData'" in ev.text()
    a = "Begin Object Class=/Script/BlueprintGraph.K2Node_Event Name=\"E\"\nEnd Object\n"
    assert kismo_describe.diff(a, a).rstrip().endswith("(no differences)")
    for f in (APPLY, MCP):
        compile(read(f), f, "exec")
    tools = {t["name"]: t.get("annotations", {}) for t in kismo_mcp.handle({"method": "tools/list", "id": 1})["tools"]}
    for name, hints in tools.items():
        assert set(hints) == {"readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"} and \
            all(isinstance(v, bool) for v in hints.values()), "%s: set all four hints" % name
        assert not (hints["readOnlyHint"] and hints["destructiveHint"]), "%s: read only and destructive" % name
    assert {n for n, h in tools.items() if h["readOnlyHint"]} == \
        {"kismo_status", "kismo_list_graphs", "kismo_describe", "kismo_diff", "kismo_check"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--engine", action="append", default=[], help="5.8 or an engine folder (repeatable)")
    ap.add_argument("--zips", help="folder with Kismo-*-UE<ver>-Win64.zip release zips")
    ap.add_argument("--plugin", action="append", default=[], metavar="VER=DIR", help="a built plugin folder per engine")
    ap.add_argument("--build", action="store_true", help="build the plugin of this checkout with RunUAT")
    ap.add_argument("--quick", action="store_true", help="skip the slow tests (render, template)")
    ap.add_argument("--only", help="comma-separated test names: " + ", ".join(n for n, _ in TESTS))
    ap.add_argument("--work", default=os.path.join(tempfile.gettempdir(), "kismo-tests"))
    args = ap.parse_args()

    offline_checks()
    print("offline checks: ok")
    engines = installed_engines()
    if args.engine:
        chosen = {}
        for e in args.engine:
            if os.path.isdir(e) and is_engine(e):
                chosen[engine_version(e)] = os.path.normpath(e)
            elif e in engines:
                chosen[e] = engines[e]
            else:
                sys.exit("engine %s not found (installed: %s)" % (e, ", ".join(engines) or "none"))
        engines = chosen
    if not engines:
        sys.exit("no Unreal Engine 5 found; pass --engine <folder>")
    plugins = dict(p.split("=", 1) for p in args.plugin)
    only = set(args.only.split(",")) if args.only else None
    tests = [(n, f) for n, f in TESTS if (not only or n in only) and not (args.quick and n in SLOW)]
    with open(os.path.join(REPO, "Kismo", "Kismo.uplugin"), encoding="utf-8-sig") as f:
        repo_version = json.load(f)["VersionName"]

    results = []  # (engine, test, ok, note, seconds)
    skipped = []  # engines without a plugin zip
    for ver, engine in engines.items():
        work = os.path.join(args.work, "UE" + ver)
        os.makedirs(work, exist_ok=True)
        print("\n=== UE %s  (%s)" % (ver, engine))
        try:
            if ver in plugins:
                plugin = plugins[ver]
            elif args.zips:
                plugin = plugin_from_zip(args.zips, ver, os.path.join(work, "plugin"))
            elif args.build:
                print("building the plugin (some minutes) ...")
                plugin = plugin_by_build(engine, work)
            else:
                plugin = None
            if (not plugin or not os.path.isdir(os.path.join(plugin, "Binaries"))) and not args.engine and args.zips:
                skipped.append(ver)  # found on this PC, but no zip for it: not a failure
                print("  skipped: no Kismo zip for UE %s in %s" % (ver, args.zips))
                continue
            if not plugin or not os.path.isdir(os.path.join(plugin, "Binaries")):
                raise RuntimeError("no plugin binaries for %s: pass --zips, --plugin %s=DIR or --build" % (ver, ver))
            pv = plugin_version(plugin)
            if pv != repo_version:
                print("note: plugin %s, Python tools of this checkout %s" % (pv, repo_version))
            project = make_project(os.path.join(work, "KismoTests"), "KismoTests", ver, plugin)
        except Exception as e:  # noqa: BLE001
            results.append((ver, "setup", False, str(e), 0))
            print("  setup FAILED: %s" % e)
            continue
        env = Env(ver, engine, project, work)
        if not any(n == "example" for n, _ in tests) and any(n in NEEDS_EXAMPLE for n, _ in tests):
            try:
                t_example(env)  # the assets the other tests start from
            except Fail as e:
                results.append((ver, "example", False, "needed by the other tests: %s" % e, 0))
                print("  example (needed by the other tests) FAILED: %s" % e)
                continue
        for name, fn in tests:
            t0 = time.time()
            try:
                note = fn(env, plugin) if name in ("template", "installer") else fn(env)
                ok = True
            except Fail as e:
                ok, note = False, str(e)
            except Exception:  # noqa: BLE001
                ok, note = False, traceback.format_exc(limit=3)
            secs = time.time() - t0
            results.append((ver, name, ok, note, secs))
            print("  %-12s %s  %4.0fs  %s" % (name, "ok  " if ok else "FAIL", secs, note.splitlines()[0] if note else ""))
            if not ok and "\n" in note:
                print("      " + "\n      ".join(note.splitlines()[1:12]))

    print("\n%-6s " % "" + " ".join("%-11s" % n for n, _ in tests))
    for ver in engines:
        if ver in skipped:
            print("UE%-4s skipped (no zip for this engine)" % ver)
            continue
        row = {t: ok for v, t, ok, _, _ in results if v == ver}
        if "setup" in row:
            print("UE%-4s setup failed" % ver)
            continue
        print("UE%-4s " % ver + " ".join("%-11s" % ("ok" if row.get(n) else "FAIL") for n, _ in tests))
    failed = [r for r in results if not r[2]]
    with open(os.path.join(args.work, "results.json"), "w", encoding="utf-8") as f:
        json.dump([{"engine": v, "test": t, "ok": ok, "note": n, "seconds": round(s)} for v, t, ok, n, s in results],
                  f, indent=1)
    print("\n%d of %d passed. Logs: %s" % (len(results) - len(failed), len(results), args.work))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
