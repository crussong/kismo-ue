"""kismo_apply: write Blueprint graphs and widget trees from text files, headless, with the Kismo plugin.

Usage (editor closed):

    python kismo_apply.py --config kismo.json            # every job in the config
    python kismo_apply.py --config kismo.json hello      # only the named jobs

For each job it can create the asset, add member variables, replace a graph or a widget tree with the copy/paste
text, compile, print every compiler warning and error, and save only when there are 0 errors. Nodes the editor
refused on import (fewer imported than 'Begin Object' blocks in the text) are reported as errors by name.

Export (the way back: asset -> text, like Ctrl+A, Ctrl+C):

    python kismo_apply.py --config kismo.json --export out/              # every graph/widget job -> out/<job>.txt
    python kismo_apply.py --config kismo.json --export out/ hello        # only the named jobs
    python kismo_apply.py --config kismo.json --export out/ --asset /Game/UI/WBP_Menu   # a whole asset:
        # out/WBP_Menu.<Graph>.txt for every graph with nodes, out/WBP_Menu.widget.txt for a widget tree

Exported text is exactly what the editor puts on the clipboard, so it can be edited and applied again.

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
          "variables": [                                     # optional: member variables added before the paste
            {"name": "bSaidHello", "type": "bool"},
            {"name": "Speed", "type": "real", "sub": "double"},
            {"name": "Names", "type": "string", "array": true},
            {"name": "Target", "object": "/Script/Engine.Actor"},
            {"name": "Spots", "struct": "/Script/CoreUObject.Vector", "array": true}
          ]
        }
      }
    }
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
# Outside the editor
# ---------------------------------------------------------------------------------------------------------------
def run_outside():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Apply Blueprint graph/widget text headless with the Kismo plugin.")
    ap.add_argument("--config", required=True, help="kismo.json with engine, project and jobs")
    ap.add_argument("--engine", help="Unreal Engine root folder (overrides config and KISMO_ENGINE)")
    ap.add_argument("--project", help=".uproject (overrides config)")
    ap.add_argument("--export", metavar="DIR", help="export instead of apply: write the current graphs/widget trees to DIR")
    ap.add_argument("--asset", action="append", default=[], help="with --export: a whole asset (/Game/...), repeatable")
    ap.add_argument("jobs", nargs="*", help="job names (default: all)")
    args = ap.parse_args()
    if args.asset and not args.export:
        sys.exit("--asset only works with --export")

    cfg_path = os.path.abspath(args.config)
    base = os.path.dirname(cfg_path)
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    engine = args.engine or os.environ.get("KISMO_ENGINE") or cfg.get("engine")
    project = args.project or cfg.get("project")
    if not engine or not project:
        sys.exit("Need an engine folder and a .uproject (config, --engine/--project or KISMO_ENGINE).")
    project = os.path.normpath(os.path.join(base, project))
    if not os.path.isfile(project):
        sys.exit("Project not found: " + project)
    all_jobs = cfg.get("jobs", {})
    names = args.jobs or ([] if args.asset else list(all_jobs))
    unknown = [n for n in names if n not in all_jobs]
    if unknown:
        sys.exit("Unknown job(s): " + ", ".join(unknown))
    jobs = []
    out_dir = os.path.abspath(args.export) if args.export else None
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    for n in names:
        j = dict(all_jobs[n])
        j["name"] = n
        kind = j.get("kind", "graph")
        if out_dir:
            if kind not in ("graph", "widget"):
                continue
            j["mode"] = "export"
            j["out"] = os.path.join(out_dir, n + ".txt")
        elif kind in ("graph", "widget"):
            j["text"] = os.path.normpath(os.path.join(base, j["text"]))
            if not os.path.isfile(j["text"]):
                sys.exit("Job %s: text file not found: %s" % (n, j["text"]))
        jobs.append(j)
    for a in args.asset:
        a = asset_from_arg(a)
        jobs.append({"name": a.rsplit("/", 1)[1], "mode": "export_asset", "asset": a, "out_dir": out_dir})

    ok, lines = run_headless(engine, project, jobs)
    for line in lines:
        print(line)
    sys.exit(0 if ok else 1)


def is_error(msg):
    return msg.startswith("ERROR") or msg.startswith("Error")


def asset_from_arg(a):
    """Git Bash (MSYS) turns /Game/X into C:/Program Files/Git/Game/X; take the asset path back out."""
    m = re.match(r"^[A-Za-z]:[\\/].*?([\\/](?:Game|Engine)[\\/].*)$", a)
    return m.group(1).replace("\\", "/") if m else a


def run_headless(engine, project, jobs):
    """Start UnrealEditor-Cmd with this script and the job list. Returns (ok, Kismo's output lines).
    Takes about half a minute per call, most of it editor start-up, so batch jobs into one call."""
    ue_cmd = os.path.join(engine, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe")
    if not os.path.isfile(ue_cmd):
        return False, ["ERROR UnrealEditor-Cmd.exe not found: " + ue_cmd]
    if not os.path.isfile(project):
        return False, ["ERROR project not found: " + project]
    fd, job_file = tempfile.mkstemp(prefix="kismo_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(jobs, f)
    env = dict(os.environ, KISMO_JOB=job_file)
    try:
        p = subprocess.run([ue_cmd, project, "-run=pythonscript", "-script=" + os.path.abspath(__file__),
                            "-unattended", "-nop4", "-nosplash", "-stdout"],
                           capture_output=True, text=True, encoding="cp1252", errors="replace", env=env,
                           stdin=subprocess.DEVNULL)
    finally:
        os.remove(job_file)

    ok, seen, out = True, False, []
    for line in p.stdout.splitlines():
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
        out.extend(p.stdout.splitlines()[-15:])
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
    if bp or not job.get("create"):
        return bp
    parent = ue.load_class(None, job["create"])
    if not parent:
        log("ERROR parent class %s not found" % job["create"])
        return None
    if job.get("kind") == "widget" or parent.get_name() == "UserWidget" or job["create"].endswith(".UserWidget"):
        factory, cls = ue.WidgetBlueprintFactory(), ue.WidgetBlueprint
    else:
        factory, cls = ue.BlueprintFactory(), ue.Blueprint
    factory.set_editor_property("parent_class", parent)
    bp = ue.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, cls, factory)
    log("%s created (parent %s)" % (name, job["create"]))
    return bp


def add_variables(bp, job):
    K = ue.KismoLibrary
    for v in job.get("variables", []):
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


def compile_and_save(bp, name):
    msgs = ue.KismoLibrary.compile_with_log(bp)
    errors = [m for m in msgs if m.startswith("Error")]
    for m in msgs:
        if not m.startswith("Note"):
            log(m)
    if errors:
        log("ERROR %s not saved (%d errors)" % (name, len(errors)))
    else:
        log("%s saved: %s" % (name, ue.EditorAssetLibrary.save_loaded_asset(bp, only_if_is_dirty=False)))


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


def close_editors(bp):
    """In a live editor, close the asset's editor tabs before its graphs are replaced under them."""
    if hasattr(ue, "AssetEditorSubsystem"):
        try:
            ue.get_editor_subsystem(ue.AssetEditorSubsystem).close_all_editors_for_asset(bp)
        except Exception:
            pass


def run_jobs(jobs, sink=None):
    """Run a job list inside the editor. With sink (a list), messages go there instead of the log."""
    global _SINK
    _SINK = sink
    try:
        for j in jobs:
            try:
                run_job(j)
            except Exception as e:  # one broken job must not stop the rest
                log("ERROR %s: %s: %s" % (j.get("name", j.get("asset")), type(e).__name__, e))
    finally:
        _SINK = None
    return sink


def run_job(j):
    K = ue.KismoLibrary
    mode = j.get("mode", "")
    if mode.startswith("export"):
        export_job(j)
        return
    if mode in ("list_graphs", "compile"):
        bp = find_asset(j["asset"])
        if not bp:
            log("ERROR %s not found" % j["asset"])
        elif mode == "list_graphs":
            kind = "WidgetBlueprint" if isinstance(bp, ue.WidgetBlueprint) else "Blueprint"
            log("%s: %s, parent %s" % (j["asset"], kind, parent_of(j["asset"])))
            for g in K.list_graphs(bp):
                n, _ = K.export_graph_nodes(bp, g)
                log("  graph %s: %d nodes" % (g, n))
            if kind == "WidgetBlueprint":
                n, _ = K.export_widget_tree(bp)
                log("  widget tree: %d widgets" % n)
        else:
            log("--- compile %s" % j["asset"])
            if j.get("save"):
                compile_and_save(bp, j["asset"].rsplit("/", 1)[1])
            else:
                msgs = K.compile_with_log(bp)
                for m in msgs:
                    if not m.startswith("Note"):
                        log(m)
                log("%d errors (not saved)" % len([m for m in msgs if is_error(m)]))
        return
    kind = j.get("kind", "graph")
    name = j["asset"].rsplit("/", 1)[1]
    log("--- %s (%s %s)" % (j["name"], name, kind))
    bp = load_or_create(j)
    if not bp:
        log("ERROR %s not found" % j["asset"])
        return
    close_editors(bp)
    add_variables(bp, j)

    if kind == "variables":
        pass  # only the variables above, then compile and save
    elif kind == "override":
        log("%s/%s: %s" % (name, j["graph"], K.add_override_forwarder(bp, j["graph"], j["text"])))
    elif kind == "graph":
        with open(j["text"], encoding="utf-8") as f:
            text = f.read()
        want = len(re.findall(r"^Begin Object Class=", text, re.M))
        # Empty and compile first. Otherwise the class still has the old functions, and the editor renames pasted
        # custom events that share their names (MyEvent -> MyEvent_0), breaking everything that calls them.
        first = K.replace_graph_nodes(bp, j["graph"], "")
        K.compile_with_log(bp)
        got, _, imported = K.replace_graph_nodes(bp, j["graph"], text)
        removed = first[1]
        if got < 0:
            log("ERROR %s has no graph %s (graphs: %s)" % (name, j["graph"], ", ".join(K.list_graphs(bp))))
            return
        log("%s/%s: %d old nodes removed, %d of %d imported" % (name, j["graph"], removed, got, want))
        if got != want:
            log("ERROR %d nodes refused by the editor (e.g. BlueprintInternalUseOnly)" % (want - got))
            have = set(str(x) for x in imported)
            for cls_, nm in re.findall(r'^Begin Object Class=(\S+) Name="([^"]+)"', text, re.M):
                if nm not in have:
                    log("  missing: %s %s" % (cls_, nm))
    elif kind == "widget":
        with open(j["text"], encoding="utf-8") as f:
            text = f.read()
        got = K.replace_widget_tree(bp, text)
        log("%s/Designer: %d widgets imported" % (name, got))
        if got <= 0:
            log("ERROR no widgets imported")
    else:
        log("ERROR unknown kind %s" % kind)
        return
    compile_and_save(bp, name)


def run_inside():
    with open(os.environ["KISMO_JOB"], encoding="utf-8") as f:
        run_jobs(json.load(f))


if IN_EDITOR and os.environ.get("KISMO_JOB"):
    run_inside()
elif __name__ == "__main__":
    run_outside()
