"""kismo_mcp: an MCP server that gives AI agents Kismo's tools (stdio, no dependencies beyond Python 3.9+).

    python kismo_mcp.py --config path/to/kismo.json          # engine and project from a Kismo config
    python kismo_mcp.py --engine "C:/Program Files/Epic Games/UE_5.3" --project C:/Games/MyGame/MyGame.uproject

    python kismo_mcp.py                                      # started in the project folder: both found

Engine and project can also come from the environment: KISMO_ENGINE, KISMO_PROJECT. Without any of these, Kismo
takes the .uproject in the current folder (or one subfolder down) and the engine from its EngineAssociation.

Two routes to the editor, picked per call (KISMO_MODE=auto, the default):
- live: an Unreal Editor that has the project open and Remote Execution enabled (Project Settings > Plugins >
  Python > Enable Remote Execution). Calls take a second or two, and the open editor sees every change.
- headless: otherwise Kismo starts UnrealEditor-Cmd for the call, 10 to 30 seconds each.
KISMO_MODE=live or KISMO_MODE=headless forces one route.

Tools: kismo_status, kismo_list_graphs, kismo_describe, kismo_diff, kismo_export, kismo_render, kismo_patch,
kismo_apply, kismo_check, kismo_compile.
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kismo_apply  # noqa: E402  (outside the editor this only defines functions)
import kismo_describe  # noqa: E402

VERSION = "1.1.1"
PROTOCOL = "2025-06-18"
CFG = {"engine": None, "project": None, "mode": "auto"}

INSTRUCTIONS = """Kismo reads and writes Unreal Engine Blueprints, widget Blueprints, Animation Blueprints and materials as
the text the editor copies to the clipboard (Ctrl+C on nodes).
Read: kismo_list_graphs for an overview, kismo_describe for a short outline of graphs, widget trees and a Blueprint's
members (node names, exec flow, where inputs come from, typed values; variables, functions, dispatchers, components,
changed defaults), kismo_export for the full text plus <Asset>.members.json, kismo_render to SEE a widget or graph as
a picture. An exported members file plus the graph texts rebuild the Blueprint elsewhere (members_file in kismo_apply).
Build from nothing: kismo_apply jobs create the asset and add variables, functions with inputs and outputs, event
dispatchers, components and class defaults (kind members, or before a graph), and user structs and enums (kinds struct,
enum). Change a few nodes: kismo_patch (add a snippet, link/unlink pins, remove nodes, set pin values, set node
properties) on node names from kismo_describe. Rebuild a whole graph or widget tree: kismo_apply (replaces ALL nodes;
the nodes the editor never deletes, like a function entry, Output Pose or the material output, stay and take their links
from the text). Both compile, report every compiler message plus hints about typical traps, and save only with 0 errors;
a failed change is rolled back. check: true (or kismo_check) does everything without saving.
Check: kismo_check for compile errors and traps, kismo_describe or kismo_diff against the text from before, kismo_render
to look at the result. Batch work into few calls: without a live editor each call starts a headless editor (10 to 30 s).
kismo_status tells which route is active."""


# ---------------------------------------------------------------------------------------------------------------
# Routes to the editor
# ---------------------------------------------------------------------------------------------------------------
def remote_module():
    path = os.path.join(CFG["engine"], "Engine", "Plugins", "Experimental", "PythonScriptPlugin", "Content", "Python")
    if not os.path.isfile(os.path.join(path, "remote_execution.py")):
        return None
    if path not in sys.path:
        sys.path.append(path)
    import remote_execution
    return remote_execution


def find_live(wait=1.5):
    """(RemoteExecution session, node) of an editor that has our project open, or (None, reason)."""
    rx = remote_module()
    if rx is None:
        return None, "remote_execution.py not found in the engine"
    session = rx.RemoteExecution()
    try:
        session.start()
    except OSError as e:
        return None, "cannot open the remote execution socket: %s" % e
    want = os.path.normcase(os.path.normpath(os.path.dirname(CFG["project"])))
    deadline = time.time() + wait
    while time.time() < deadline:
        for node in session.remote_nodes:
            root = node.get("project_root", "")
            if root and os.path.normcase(os.path.normpath(root)) == want:
                return session, node
        time.sleep(0.1)
    others = [n.get("project_name", "?") for n in session.remote_nodes]
    session.stop()
    if others:
        return None, "an editor answered, but with another project open (%s)" % ", ".join(others)
    return None, "no editor with Remote Execution enabled answered"


def run_live(session, node, jobs):
    work = tempfile.mkdtemp(prefix="kismo_live_")
    job_file, out_file = os.path.join(work, "jobs.json"), os.path.join(work, "out.json")
    with open(job_file, "w", encoding="utf-8") as f:
        json.dump(jobs, f)
    # The messages go to a file: the stock client reads a single 8 KB packet for the command result.
    cmd = "\n".join([
        "import sys, json, importlib",
        "sys.path.insert(0, %r) if %r not in sys.path else None" % (HERE, HERE),
        "import kismo_apply",
        "importlib.reload(kismo_apply)",
        "with open(%r, encoding='utf-8') as _f: _jobs = json.load(_f)" % job_file,
        "_out = kismo_apply.run_jobs(_jobs, [])",
        "with open(%r, 'w', encoding='utf-8') as _f: json.dump(_out, _f)" % out_file,
    ])
    try:
        session.open_command_connection(node["node_id"])
        res = session.run_command(cmd, unattended=True, exec_mode="ExecuteFile", raise_on_failure=False)
    finally:
        session.stop()
    lines = []
    if os.path.isfile(out_file):
        with open(out_file, encoding="utf-8") as f:
            lines = json.load(f)
    if not res.get("success"):
        lines.append("ERROR the editor could not run the command: %s" % res.get("result", ""))
        for o in res.get("output", []):
            if o.get("type") == "Error":
                lines.append(o.get("output", "").strip())
    shutil.rmtree(work, ignore_errors=True)
    return not any(kismo_apply.is_error(m) for m in lines), lines


def editor_running():
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq UnrealEditor.exe", "/NH"], capture_output=True,
                             text=True, errors="replace", timeout=10).stdout
        return "UnrealEditor.exe" in out
    except Exception:
        return False


def run(jobs):
    """Run jobs on the live editor if there is one (and the mode allows it), else headless.
    Returns (ok, lines, route)."""
    if not CFG["engine"] or not CFG["project"]:
        return False, ["ERROR no engine or project found: start the agent in the folder with the .uproject, or pass --project/--engine (or KISMO_PROJECT/KISMO_ENGINE)"], "-"
    note = None
    if CFG["mode"] in ("auto", "live"):
        session, node = find_live()
        if session:
            ok, lines = run_live(session, node, jobs)
            return ok, lines, "live editor"
        if CFG["mode"] == "live":
            return False, ["ERROR live editor not reachable: " + node], "live"
        if editor_running():
            note = ("NOTE an Unreal Editor is running but did not answer (%s). If it has this project open, saving "
                    "headless next to it can fail or be overwritten: enable Remote Execution there, or close it." % node)
    ok, lines = kismo_apply.run_headless(CFG["engine"], CFG["project"], jobs)
    if note:
        lines.insert(0, note)
    return ok, lines, "headless editor"


# ---------------------------------------------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------------------------------------------
def tool_status(args):
    lines = ["Kismo %s" % VERSION, "engine: %s" % CFG["engine"], "project: %s" % CFG["project"], "mode: %s" % CFG["mode"]]
    if CFG["project"]:
        plug = os.path.join(os.path.dirname(CFG["project"]), "Plugins", "Kismo", "Kismo.uplugin")
        lines.append("Kismo plugin in the project: %s" % ("yes" if os.path.isfile(plug) else "NOT FOUND at " + plug))
        ini = os.path.join(os.path.dirname(CFG["project"]), "Config", "DefaultEngine.ini")
        remote = False
        if os.path.isfile(ini):
            with open(ini, encoding="utf-8", errors="replace") as f:
                remote = "bremoteexecution=true" in f.read().replace(" ", "").lower()
        lines.append("Remote Execution enabled in DefaultEngine.ini: %s" % ("yes" if remote else "no"))
    if CFG["engine"] and CFG["project"] and CFG["mode"] != "headless":
        session, node = find_live()
        if session:
            session.stop()
            lines.append("route: live editor (%s, engine %s)" % (node.get("project_name"), node.get("engine_version")))
        else:
            lines.append("route: headless editor, 10 to 30 s per call (%s)" % node)
    else:
        lines.append("route: headless editor")
    return True, "\n".join(lines)


def tool_list_graphs(args):
    assets = [kismo_apply.asset_from_arg(a) for a in args["assets"]]
    ok, lines, route = run([{"name": a, "mode": "list_graphs", "asset": a} for a in assets])
    return ok, "\n".join(lines + ["(%s)" % route])


def tool_export(args):
    assets = [kismo_apply.asset_from_arg(a) for a in args["assets"]]
    out_dir = args.get("out_dir") or tempfile.mkdtemp(prefix="kismo_export_")
    out_dir = os.path.abspath(out_dir)
    os.makedirs(out_dir, exist_ok=True)
    before = {f: os.path.getmtime(os.path.join(out_dir, f)) for f in os.listdir(out_dir)}
    ok, lines, route = run([{"name": a.rsplit("/", 1)[1], "mode": "export_asset", "asset": a, "out_dir": out_dir}
                            for a in assets])
    files = sorted(f for f in os.listdir(out_dir) if (f.endswith(".txt") or f.endswith(".members.json"))
                   and before.get(f) != os.path.getmtime(os.path.join(out_dir, f)))
    want = args.get("graphs")
    if want:
        files = [f for f in files if any(f.endswith(".%s.txt" % g) or f.endswith(".%s.json" % g) for g in want)]
    budget = int(args.get("max_inline_chars", 60000))
    parts = ["\n".join(lines + ["(%s, files in %s)" % (route, out_dir)])]
    for f in files:
        path = os.path.join(out_dir, f)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        if args.get("inline", True) and len(text) <= budget:
            budget -= len(text)
            parts.append("=== %s (%d chars)\n%s" % (path, len(text), text))
        else:
            parts.append("=== %s (%d chars, not inlined: read the file)" % (path, len(text)))
    return ok, "\n\n".join(parts)


def tool_apply(args):
    jobs, temps = [], []
    for i, j in enumerate(args["jobs"]):
        kind = j.get("kind", "graph")
        job = {"name": j.get("name") or "%s:%s" % (j["asset"].rsplit("/", 1)[1], j.get("graph", kind)),
               "asset": kismo_apply.asset_from_arg(j["asset"]), "kind": kind}
        for k in ("graph", "create", "skeleton", "interfaces", "variables", "dispatchers", "functions", "components",
                  "defaults", "fields", "entries"):
            if j.get(k):
                job[k] = j[k]
        if j.get("members_file"):
            path = os.path.abspath(j["members_file"])
            if not os.path.isfile(path):
                return False, "ERROR job %d: members_file not found: %s" % (i, path)
            kismo_apply.merge_members(job, path)
        if isinstance(j.get("members"), dict):
            for k in kismo_apply.MEMBER_KEYS:
                if j["members"].get(k) and not job.get(k):
                    job[k] = j["members"][k]
        if args.get("check"):
            job["dry_run"] = True
        if kind in ("graph", "widget"):
            if j.get("text_file"):
                job["text"] = os.path.abspath(j["text_file"])
                if not os.path.isfile(job["text"]):
                    return False, "ERROR job %d: text_file not found: %s" % (i, job["text"])
            elif j.get("text"):
                fd, path = tempfile.mkstemp(prefix="kismo_", suffix=".txt")
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                    f.write(j["text"])
                temps.append(path)
                job["text"] = path
            else:
                return False, "ERROR job %d: needs text or text_file" % i
            if kind == "graph" and not j.get("graph"):
                return False, "ERROR job %d: a graph job needs 'graph' (e.g. EventGraph)" % i
        elif kind == "override":
            if not j.get("graph") or not j.get("text"):
                return False, "ERROR job %d: override needs graph (the parent function) and text (the custom event)" % i
            job["text"] = j["text"]
        jobs.append(job)
    try:
        ok, lines, route = run(jobs)
    finally:
        for p in temps:
            os.remove(p)
    done = "OK: everything compiled, nothing saved (check)" if args.get("check") else "OK: everything compiled and saved"
    return ok, "\n".join(lines + ["(%s)" % route, done if ok else "FAILED: see above"])


def text_arg(args, key):
    """'<key>' (inline text) or '<key>_file' (a path) -> text, or None."""
    if args.get(key):
        return args[key]
    if args.get(key + "_file"):
        with open(args[key + "_file"], encoding="utf-8") as f:
            return f.read()
    return None


def export_texts(assets, graphs=None):
    """{'Asset.Graph': text} for the assets' graphs with nodes and widget trees (key 'Asset.widget')."""
    out_dir = tempfile.mkdtemp(prefix="kismo_export_")
    ok, lines, route = run([{"name": a.rsplit("/", 1)[1], "mode": "export_asset", "asset": a, "out_dir": out_dir}
                            for a in assets])
    texts = {}
    for f in sorted(os.listdir(out_dir)):
        key = f[:-5] if f.endswith(".json") else f[:-4]  # Asset.Graph.txt, Asset.widget.txt, Asset.members.json
        if graphs and key.split(".", 1)[1] not in graphs:
            continue
        with open(os.path.join(out_dir, f), encoding="utf-8") as fh:
            texts[key] = fh.read()
    shutil.rmtree(out_dir, ignore_errors=True)
    return ok, lines, route, texts


def tool_describe(args):
    text = text_arg(args, "text")
    if text is not None:
        return True, kismo_describe.describe(text, args.get("text_file") or "text")
    assets = [kismo_apply.asset_from_arg(a) for a in args.get("assets") or []]
    if not assets:
        return False, "ERROR give assets, text or text_file"
    ok, lines, route, texts = export_texts(assets, args.get("graphs"))
    errors = [l for l in lines if kismo_apply.is_error(l)]
    parts = [kismo_describe.describe(t, k) for k, t in texts.items()]
    if not parts:
        parts = ["(nothing to describe)"] + lines
    return ok, "\n\n".join(errors + parts + ["(%s)" % route])


def tool_diff(args):
    old = text_arg(args, "old")
    if old is None:
        return False, "ERROR give old (text) or old_file"
    new = text_arg(args, "new")
    label = "new"
    if new is None:
        if not args.get("asset") or not args.get("graph"):
            return False, "ERROR give new / new_file, or asset and graph to compare with the current asset"
        a = kismo_apply.asset_from_arg(args["asset"])
        ok, lines, route, texts = export_texts([a], [args["graph"]])
        key = "%s.%s" % (a.rsplit("/", 1)[1], args["graph"])
        if key not in texts:
            return False, "\n".join(lines + ["ERROR %s has no graph %s with nodes" % (a, args["graph"])])
        new, label = texts[key], "%s (now)" % key
    return True, kismo_describe.diff(old, new, args.get("old_file") or "old", label)


def tool_patch(args):
    job = {"name": "%s:%s patch" % (args["asset"].rsplit("/", 1)[1], args["graph"]),
           "asset": kismo_apply.asset_from_arg(args["asset"]), "kind": "patch", "graph": args["graph"],
           "ops": []}
    if args.get("variables"):
        job["variables"] = args["variables"]
    if args.get("check"):
        job["dry_run"] = True
    for i, op in enumerate(args["ops"]):
        op = dict(op)
        if "add_file" in op:
            op["add_file"] = os.path.abspath(op["add_file"])
            if not os.path.isfile(op["add_file"]):
                return False, "ERROR op %d: add_file not found: %s" % (i, op["add_file"])
        job["ops"].append(op)
    ok, lines, route = run([job])
    done = "OK: patched and compiled, nothing saved (check)" if args.get("check") else "OK: patched, compiled and saved"
    return ok, "\n".join(lines + ["(%s)" % route, done if ok else "FAILED: see above"])


def tool_render(args):
    assets = [kismo_apply.asset_from_arg(a) for a in args["assets"]]
    out_dir = os.path.abspath(args.get("out_dir") or tempfile.mkdtemp(prefix="kismo_render_"))
    os.makedirs(out_dir, exist_ok=True)
    jobs = []
    for a in assets:
        j = {"name": a.rsplit("/", 1)[1], "mode": "render", "asset": a, "out_dir": out_dir}
        for k in ("what", "width", "height", "max_size", "background"):
            if args.get(k) is not None:
                j[k] = args[k]
        jobs.append(j)
    ok, lines, route = run(jobs)
    content = [{"type": "text", "text": "\n".join(lines + ["(%s, files in %s)" % (route, out_dir)])}]
    pngs = re.findall(r": (\S.*?\.png) \d+x\d+$", "\n".join(lines), re.M)
    budget = int(args.get("max_inline_images", 4))
    for path in pngs:
        if budget <= 0 or not args.get("inline", True):
            break
        if os.path.isfile(path) and os.path.getsize(path) < 4 * 1024 * 1024:
            with open(path, "rb") as f:
                content.append({"type": "image", "data": base64.b64encode(f.read()).decode("ascii"),
                                "mimeType": "image/png"})
            budget -= 1
    return ok, content


def tool_check(args):
    """Compile without saving and list hints for every graph; or lint copy/paste text offline."""
    text = text_arg(args, "text")
    parts, ok = [], True
    if text is not None:
        hints = kismo_describe.lint(text)
        parts.append("%s: %s" % (args.get("text_file") or "text", "%d hints" % len(hints) if hints else "nothing stands out"))
        parts.extend("Hint: " + h for h in hints)
    assets = [kismo_apply.asset_from_arg(a) for a in args.get("assets") or []]
    if assets:
        ok, lines, route = run([{"name": a.rsplit("/", 1)[1], "mode": "check", "asset": a} for a in assets])
        parts.extend(lines + ["(%s)" % route])
    if not parts:
        return False, "ERROR give assets, text or text_file"
    return ok, "\n".join(parts)


def tool_compile(args):
    a = kismo_apply.asset_from_arg(args["asset"])
    ok, lines, route = run([{"name": a, "mode": "compile", "asset": a, "save": bool(args.get("save"))}])
    return ok, "\n".join(lines + ["(%s)" % route])


TYPES = ("Types are text: bool, int, int64, byte, float, double, string, name, text, vector, vector2d, rotator, "
         "transform, color, linearcolor, or object:/class:/softobject:/softclass:/interface:/struct:/enum: plus a path "
         "(/Script/Engine.Actor, /Game/BP_Door, /Game/Data/S_Item) or a short native name (Actor). [] makes an array, "
         "set<type> a set, map<key, value> a map (no nesting; set elements and map keys must be hashable, not text).")
PARAMS = {"type": "array", "items": {"type": "string"}, "description": "\"Name:type\" entries. " + TYPES}
VARIABLE = {
    "type": "object",
    "description": "A member variable: name, type (" + TYPES + "), optional default as the editor writes it (600, "
                   "true, (X=1,Y=2,Z=3)). Existing variables are kept; options given are set again on every run, "
                   "options left out stay as they are.",
    "properties": {"name": {"type": "string"}, "type": {"type": "string"}, "default": {},
                   "category": {"type": "string"}, "tooltip": {"type": "string"},
                   "instance_editable": {"type": "boolean"}, "read_only": {"type": "boolean"},
                   "expose_on_spawn": {"type": "boolean"}, "private": {"type": "boolean"},
                   "replication": {"type": "string", "enum": ["none", "replicated", "repnotify"],
                                   "description": "repnotify adds the function OnRep_<name>, like the editor"},
                   "rep_notify": {"type": "string", "description": "another RepNotify function name"},
                   "replication_condition": {"type": "string",
                                             "description": "e.g. None, InitialOnly, OwnerOnly, SkipOwner, "
                                                            "SimulatedOnly, AutonomousOnly, Custom"}},
    "required": ["name", "type"],
}
ASSETS = {"type": "array", "items": {"type": "string"}, "minItems": 1,
          "description": "Asset paths like /Game/UI/WBP_Menu (no .Name suffix). /Engine/... works too."}

# The annotations tell a client when to ask first. readOnlyHint: changes no asset and no file of the user. export and
# render overwrite files of the same name in out_dir. compile can save, and on errors it reloads the saved version.
# idempotentHint: the same call twice leaves the same result; a patch would paste its nodes again. openWorldHint: no
# tool leaves this PC.
TOOLS = [
    {"name": "kismo_status",
     "description": "Show the configured engine and project, whether the Kismo plugin is in the project, and which "
                    "route calls take (live editor or headless).",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_status},
    {"name": "kismo_list_graphs",
     "description": "List an asset's graphs (event graph, construction script, functions, macros, event "
                    "dispatchers; anim graph, state machines, states and transitions; Material for a material) with "
                    "node counts, its type and parent class, and for widget Blueprints the widget count.",
     "inputSchema": {"type": "object", "properties": {"assets": ASSETS}, "required": ["assets"]},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_list_graphs},
    {"name": "kismo_export",
     "description": "Export Blueprints and materials as copy/paste text: every graph with nodes as "
                    "<Asset>.<Graph>.txt, a widget tree as <Asset>.widget.txt, and a Blueprint's members (parent, "
                    "variables with defaults, functions, dispatchers, components with their settings, changed class "
                    "defaults) as <Asset>.members.json in the shape of a kismo_apply job. Texts are returned inline up "
                    "to max_inline_chars in total; larger ones only as file paths. Edit and send back with kismo_apply "
                    "(members_file for the members).",
     "inputSchema": {"type": "object", "properties": {
         "assets": ASSETS,
         "graphs": {"type": "array", "items": {"type": "string"},
                    "description": "Only return these graphs (e.g. EventGraph, widget, members). Default: all."},
         "out_dir": {"type": "string", "description": "Folder for the files. Default: a new temp folder."},
         "inline": {"type": "boolean", "default": True},
         "max_inline_chars": {"type": "integer", "default": 60000}},
         "required": ["assets"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_export},
    {"name": "kismo_apply",
     "description": "Write Blueprints, Animation Blueprints, materials, structs and enums. Each job can create the "
                    "asset, implement interfaces, add variables, event dispatchers, functions (inputs, outputs, pure), components (with "
                    "parents and property values) and class defaults, then replace one graph (kind graph: ALL its "
                    "nodes; nodes the editor never deletes, like a function entry, Output Pose or the material output, "
                    "stay and take their links from the text) or the whole widget tree (kind widget). Kind members "
                    "does only the member steps; kinds struct and enum create user structs (fields) and enums "
                    "(entries); kind override forwards a parent function to a custom event. Every member step is safe "
                    "to repeat. Then it compiles, lists every warning, error, refused node and hint about typical "
                    "traps, and saves only with 0 errors. check: true saves nothing. Order jobs so types exist before "
                    "they are used (enum, struct, then the Blueprint). Batch jobs into one call.",
     "inputSchema": {"type": "object", "properties": {"jobs": {"type": "array", "minItems": 1, "items": {
         "type": "object",
         "properties": {
             "asset": {"type": "string", "description": "/Game/Path/BP_Name"},
             "kind": {"type": "string", "enum": ["graph", "widget", "members", "struct", "enum", "override", "variables"],
                      "default": "graph"},
             "graph": {"type": "string", "description": "Graph name (kind graph; Material for a material), or the "
                                                        "parent function (override)"},
             "text": {"type": "string", "description": "The copy/paste text (graph, widget), or the custom event name (override)"},
             "text_file": {"type": "string", "description": "Instead of text: a file with the copy/paste text"},
             "create": {"type": "string", "description": "Create the asset if missing: a parent class (/Script/Engine.Actor, "
                                                         "/Script/UMG.UserWidget, /Script/Engine.AnimInstance with "
                                                         "skeleton), interface (a Blueprint Interface: give it "
                                                         "functions) or Material"},
             "interfaces": {"type": "array", "items": {"type": "string"},
                            "description": "Interfaces to implement: /Game/BPI_Usable or /Script/Module.Name. Functions "
                                           "with outputs get graphs (write them with kind graph, graph = the function "
                                           "name); the others are events for the EventGraph."},
             "skeleton": {"type": "string", "description": "For a new Animation Blueprint: the skeleton asset path"},
             "members_file": {"type": "string", "description": "An <Asset>.members.json from kismo_export: its parent, "
                                                               "interfaces, variables, functions, dispatchers, components "
                                                               "and defaults (keys given in the job win)"},
             "members": {"type": "object", "description": "The same as members_file, inline"},
             "variables": {"type": "array", "items": VARIABLE},
             "functions": {"type": "array", "items": {"type": "object", "properties": {
                 "name": {"type": "string"}, "inputs": PARAMS, "outputs": PARAMS, "pure": {"type": "boolean"}},
                 "required": ["name"]}},
             "dispatchers": {"type": "array", "items": {"type": "object", "properties": {
                 "name": {"type": "string"}, "params": PARAMS}, "required": ["name"]}},
             "components": {"type": "array", "items": {"type": "object", "properties": {
                 "name": {"type": "string"},
                 "class": {"type": "string", "description": "e.g. StaticMeshComponent, PointLightComponent, or a path"},
                 "parent": {"type": "string", "description": "A scene component of this Blueprint, a parent Blueprint "
                                                            "or the native parent (e.g. Mesh). Empty: the root."},
                 "set": {"type": "object", "description": "Property -> value, e.g. {\"StaticMesh\": "
                                                         "\"/Engine/BasicShapes/Cube.Cube\", \"RelativeLocation.Z\": 50}"}},
                 "required": ["name"]},
                 "description": "Without class: only set values on a component the native parent class has (e.g. Mesh)"},
             "defaults": {"type": "object", "description": "Class defaults: property -> value (variables included)"},
             "fields": {"type": "array", "items": {"type": "string"}, "description": "kind struct: \"Name:type\""},
             "entries": {"type": "array", "items": {"type": "string"}, "description": "kind enum: entry names"},
             "name": {"type": "string", "description": "Optional label for the messages"}},
         "required": ["asset"]}},
         "check": {"type": "boolean", "description": "Dry run: do and compile everything, report errors and hints, "
                                                      "save nothing (new assets are removed again)"}},
         "required": ["jobs"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_apply},
    {"name": "kismo_describe",
     "description": "A short outline of Blueprint graphs and widget trees, far smaller than the export text: every "
                    "node by name (the names kismo_patch takes) in execution order, its exec wires (then -> Node), "
                    "where each input comes from (InString <- Node.ReturnValue) and values typed into pins; for "
                    "widgets the hierarchy with changed properties and slots; for assets also the members (variables "
                    "with types and defaults, functions, dispatchers, components, changed defaults). Give assets "
                    "(exported first) or text.",
     "inputSchema": {"type": "object", "properties": {
         "assets": ASSETS,
         "graphs": {"type": "array", "items": {"type": "string"},
                    "description": "Only these graphs (e.g. EventGraph, widget, members). Default: all."},
         "text": {"type": "string", "description": "Instead of assets: copy/paste text"},
         "text_file": {"type": "string", "description": "Instead of assets: a file with copy/paste text"}}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_describe},
    {"name": "kismo_diff",
     "description": "What changed between two versions of a graph or widget tree, as a diff of their outlines. Old: "
                    "text or file. New: text or file, or asset + graph for the asset as it is now.",
     "inputSchema": {"type": "object", "properties": {
         "old": {"type": "string"}, "old_file": {"type": "string"},
         "new": {"type": "string"}, "new_file": {"type": "string"},
         "asset": {"type": "string"}, "graph": {"type": "string", "description": "e.g. EventGraph, or widget"}}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_diff},
    {"name": "kismo_patch",
     "description": "Change part of a graph and keep the rest. Ops run in order: {add: text} or {add_file: path} "
                    "pastes nodes (optional at: [x, y]; otherwise they are moved off existing nodes; names that are "
                    "taken get a _k1 suffix, and later ops may use the snippet's names), {link: [\"A.then\", "
                    "\"B.execute\"]} wires two pins with the editor's rules, {unlink: [\"A.then\"]} or [\"A.then\", "
                    "\"B.execute\"] removes wires, {remove: \"Node\"} deletes a node, {set: [\"Node.Pin\", \"value\"]} "
                    "types a value into an unwired input, {prop: [\"Node.Property\", \"value\"]} sets a node "
                    "property (on material nodes the expression's: ParameterName, Constant, R, Texture, ...). Works "
                    "on Blueprint, Animation Blueprint and material graphs (graph Material). Node names come from "
                    "kismo_describe. Then it compiles and saves with 0 errors; if an op or the compile fails, nothing "
                    "is saved and the asset is reloaded. check: true saves nothing.",
     "inputSchema": {"type": "object", "properties": {
         "asset": {"type": "string"}, "graph": {"type": "string", "description": "e.g. EventGraph"},
         "ops": {"type": "array", "minItems": 1, "items": {"type": "object"}},
         "variables": {"type": "array", "items": VARIABLE},
         "check": {"type": "boolean", "description": "Dry run: patch and compile, report, save nothing"}},
         "required": ["asset", "graph", "ops"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False,
                     "openWorldHint": False},
     "fn": tool_patch},
    {"name": "kismo_render",
     "description": "Pictures to look at: a widget Blueprint as it looks at runtime (Construct runs) and/or graphs as "
                    "the graph editor shows them, framed around all nodes. Returned as images and saved as PNG. "
                    "what: [\"widget\"], graph names, or [\"all\"] (default: the widget for widget Blueprints, the "
                    "graph for materials, else EventGraph). Headless this starts the full editor off screen (slower than other calls).",
     "inputSchema": {"type": "object", "properties": {
         "assets": ASSETS,
         "what": {"type": "array", "items": {"type": "string"}},
         "width": {"type": "integer", "default": 1280}, "height": {"type": "integer", "default": 720},
         "background": {"type": "string", "enum": ["grey", "black", "white", "transparent"], "default": "grey"},
         "max_size": {"type": "integer", "default": 4096, "description": "graphs: longest side in pixels"},
         "out_dir": {"type": "string"},
         "inline": {"type": "boolean", "default": True},
         "max_inline_images": {"type": "integer", "default": 4}},
         "required": ["assets"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_render},
    {"name": "kismo_check",
     "description": "Check without saving. assets: compile each and list errors, warnings and hints about typical "
                    "traps in every graph: nodes whose exec input is not wired (they never run), results nobody "
                    "uses, pure nodes that run again for every node reading them (and copy their literal data into "
                    "the bytecode each time) or on every ForEachLoop step, dangling reroutes, nodes on top of each "
                    "other, a material output with nothing connected. text / text_file: the same hints for copy/paste "
                    "text, offline. To check a change before saving it, use kismo_apply or kismo_patch with check: true.",
     "inputSchema": {"type": "object", "properties": {
         "assets": ASSETS, "text": {"type": "string"}, "text_file": {"type": "string"}}},
     "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_check},
    {"name": "kismo_compile",
     "description": "Compile one Blueprint or material and list every warning and error. save: true saves it when "
                    "there are 0 errors.",
     "inputSchema": {"type": "object", "properties": {"asset": {"type": "string"}, "save": {"type": "boolean"}},
                     "required": ["asset"]},
     "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": True,
                     "openWorldHint": False},
     "fn": tool_compile},
]
BY_NAME = {t["name"]: t for t in TOOLS}


# ---------------------------------------------------------------------------------------------------------------
# MCP over stdio (JSON-RPC 2.0, one message per line)
# ---------------------------------------------------------------------------------------------------------------
def handle(msg):
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "kismo", "version": VERSION},
                "instructions": INSTRUCTIONS}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": [{k: v for k, v in t.items() if k != "fn"} for t in TOOLS]}
    if method == "tools/call":
        tool = BY_NAME.get(params.get("name"))
        if not tool:
            raise LookupError("unknown tool: %s" % params.get("name"))
        try:
            ok, text = tool["fn"](params.get("arguments") or {})
        except KeyError as e:
            ok, text = False, "ERROR missing argument: %s" % e
        except Exception as e:
            ok, text = False, "ERROR %s: %s" % (type(e).__name__, e)
        content = text if isinstance(text, list) else [{"type": "text", "text": text}]
        return {"content": content, "isError": not ok}
    if mid is None:
        return None  # notifications (initialized, cancelled) need no answer
    raise NotImplementedError(method)


def serve():
    stdin = open(sys.stdin.fileno(), encoding="utf-8", closefd=False)
    stdout = open(sys.stdout.fileno(), "w", encoding="utf-8", newline="\n", closefd=False)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            mid = msg.get("id")
            try:
                result = handle(msg)
                if mid is None:
                    continue
                reply = {"jsonrpc": "2.0", "id": mid, "result": result}
            except NotImplementedError as e:
                reply = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "method not found: %s" % e}}
            except Exception as e:
                reply = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": str(e)}}
        stdout.write(json.dumps(reply) + "\n")
        stdout.flush()


def main():
    ap = argparse.ArgumentParser(description="Kismo MCP server (stdio).")
    ap.add_argument("--config", help="kismo.json with engine and project")
    ap.add_argument("--engine", help="Unreal Engine root folder")
    ap.add_argument("--project", help=".uproject")
    ap.add_argument("--mode", choices=["auto", "live", "headless"], help="route to the editor (default auto)")
    args = ap.parse_args()
    engine, project = os.environ.get("KISMO_ENGINE"), os.environ.get("KISMO_PROJECT")
    if args.config:
        cfg_path = os.path.abspath(args.config)
        with open(cfg_path, encoding="utf-8") as f:
            cfg = json.load(f)
        engine = cfg.get("engine") or engine
        if cfg.get("project"):
            project = os.path.join(os.path.dirname(cfg_path), cfg["project"])
    project = args.project or project or kismo_apply.find_project()
    CFG["project"] = os.path.normpath(os.path.abspath(project)) if project else None
    CFG["engine"] = args.engine or engine or kismo_apply.find_engine(CFG["project"])
    CFG["mode"] = args.mode or os.environ.get("KISMO_MODE", "auto")
    serve()


if __name__ == "__main__":
    main()
