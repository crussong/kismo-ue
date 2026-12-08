"""kismo_mcp: an MCP server that gives AI agents Kismo's tools (stdio, no dependencies beyond Python 3.9+).

    python kismo_mcp.py --config path/to/kismo.json          # engine and project from a Kismo config
    python kismo_mcp.py --engine "C:/Program Files/Epic Games/UE_5.3" --project C:/Games/MyGame/MyGame.uproject

Engine and project can also come from the environment: KISMO_ENGINE, KISMO_PROJECT.

Two routes to the editor, picked per call (KISMO_MODE=auto, the default):
- live: an Unreal Editor that has the project open and Remote Execution enabled (Project Settings > Plugins >
  Python > Enable Remote Execution). Calls take a second or two, and the open editor sees every change.
- headless: otherwise Kismo starts UnrealEditor-Cmd for the call, 10 to 30 seconds each.
KISMO_MODE=live or KISMO_MODE=headless forces one route.

Tools: kismo_status, kismo_list_graphs, kismo_export, kismo_apply, kismo_compile.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import kismo_apply  # noqa: E402  (outside the editor this only defines functions)

VERSION = "0.3.0"
PROTOCOL = "2025-06-18"
CFG = {"engine": None, "project": None, "mode": "auto"}

INSTRUCTIONS = """Kismo reads and writes Unreal Engine Blueprints and widget Blueprints as the text the editor copies to the
clipboard (Ctrl+C on nodes). Typical loop: kismo_list_graphs to see an asset, kismo_export to read a graph or widget
tree, edit or generate the text, kismo_apply to replace the graph (it compiles, reports every compiler message and
nodes the editor refused, and saves only with 0 errors), then kismo_export again to check.
Rules: kismo_apply replaces ALL nodes of a graph (a function keeps its entry node), so send the complete graph.
Variables a graph uses must exist: add them in the same job ('variables'). Batch several jobs into one kismo_apply
call: without a live editor every call starts a headless editor (10 to 30 s). kismo_status tells which route is
active."""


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
        return False, ["ERROR no engine or project configured (--config, --engine/--project, KISMO_ENGINE/KISMO_PROJECT)"], "-"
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
    files = sorted(f for f in os.listdir(out_dir)
                   if f.endswith(".txt") and before.get(f) != os.path.getmtime(os.path.join(out_dir, f)))
    want = args.get("graphs")
    if want:
        files = [f for f in files if any(f.endswith(".%s.txt" % g) for g in want)]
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
        for k in ("graph", "create", "variables"):
            if j.get(k):
                job[k] = j[k]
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
    return ok, "\n".join(lines + ["(%s)" % route, "OK: everything compiled and saved" if ok else "FAILED: see above"])


def tool_compile(args):
    a = kismo_apply.asset_from_arg(args["asset"])
    ok, lines, route = run([{"name": a, "mode": "compile", "asset": a, "save": bool(args.get("save"))}])
    return ok, "\n".join(lines + ["(%s)" % route])


VARIABLE = {
    "type": "object",
    "description": "A member variable. Either type (bool, int, int64, real, string, name, text, byte; real takes "
                   "sub 'double' or 'float'), object (a class path like /Script/Engine.Actor) or struct (like "
                   "/Script/CoreUObject.Vector). array: true makes it an array. Existing variables are kept.",
    "properties": {"name": {"type": "string"}, "type": {"type": "string"}, "sub": {"type": "string"},
                   "object": {"type": "string"}, "struct": {"type": "string"}, "array": {"type": "boolean"}},
    "required": ["name"],
}
ASSETS = {"type": "array", "items": {"type": "string"}, "minItems": 1,
          "description": "Asset paths like /Game/UI/WBP_Menu (no .Name suffix). /Engine/... works too."}

TOOLS = [
    {"name": "kismo_status",
     "description": "Show the configured engine and project, whether the Kismo plugin is in the project, and which "
                    "route calls take (live editor or headless).",
     "inputSchema": {"type": "object", "properties": {}},
     "annotations": {"readOnlyHint": True},
     "fn": tool_status},
    {"name": "kismo_list_graphs",
     "description": "List an asset's graphs (event graph, construction script, functions, macros) with node counts, "
                    "its parent class, and for widget Blueprints the widget count.",
     "inputSchema": {"type": "object", "properties": {"assets": ASSETS}, "required": ["assets"]},
     "annotations": {"readOnlyHint": True},
     "fn": tool_list_graphs},
    {"name": "kismo_export",
     "description": "Export Blueprints as copy/paste text: every graph with nodes as <Asset>.<Graph>.txt and a widget "
                    "tree as <Asset>.widget.txt. Texts are returned inline up to max_inline_chars in total; larger "
                    "ones only as file paths. The text can be edited and sent back with kismo_apply.",
     "inputSchema": {"type": "object", "properties": {
         "assets": ASSETS,
         "graphs": {"type": "array", "items": {"type": "string"},
                    "description": "Only return these graphs (e.g. EventGraph, widget). Default: all."},
         "out_dir": {"type": "string", "description": "Folder for the files. Default: a new temp folder."},
         "inline": {"type": "boolean", "default": True},
         "max_inline_chars": {"type": "integer", "default": 60000}},
         "required": ["assets"]},
     "annotations": {"readOnlyHint": True},
     "fn": tool_export},
    {"name": "kismo_apply",
     "description": "Write Blueprints. Each job can create the asset, add member variables, then replace one graph "
                    "(kind graph: ALL its nodes, a function keeps its entry node) or the whole widget tree (kind "
                    "widget) with copy/paste text, or only add variables (kind variables), or forward a parent "
                    "function to a custom event (kind override). Then it compiles, lists every warning and error and "
                    "every node the editor refused, and saves only with 0 errors. Batch jobs into one call.",
     "inputSchema": {"type": "object", "properties": {"jobs": {"type": "array", "minItems": 1, "items": {
         "type": "object",
         "properties": {
             "asset": {"type": "string", "description": "/Game/Path/BP_Name"},
             "kind": {"type": "string", "enum": ["graph", "widget", "variables", "override"], "default": "graph"},
             "graph": {"type": "string", "description": "Graph name (kind graph), or the parent function (override)"},
             "text": {"type": "string", "description": "The copy/paste text (graph, widget), or the custom event name (override)"},
             "text_file": {"type": "string", "description": "Instead of text: a file with the copy/paste text"},
             "create": {"type": "string", "description": "Create the asset if missing, with this parent class, "
                                                         "e.g. /Script/Engine.Actor or /Script/UMG.UserWidget"},
             "variables": {"type": "array", "items": VARIABLE},
             "name": {"type": "string", "description": "Optional label for the messages"}},
         "required": ["asset"]}}}, "required": ["jobs"]},
     "annotations": {"destructiveHint": True},
     "fn": tool_apply},
    {"name": "kismo_compile",
     "description": "Compile one Blueprint and list every warning and error. save: true saves it when there are 0 errors.",
     "inputSchema": {"type": "object", "properties": {"asset": {"type": "string"}, "save": {"type": "boolean"}},
                     "required": ["asset"]},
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
        return {"content": [{"type": "text", "text": text}], "isError": not ok}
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
    CFG["engine"] = args.engine or engine
    CFG["project"] = os.path.normpath(os.path.abspath(args.project or project)) if (args.project or project) else None
    CFG["mode"] = args.mode or os.environ.get("KISMO_MODE", "auto")
    serve()


if __name__ == "__main__":
    main()
