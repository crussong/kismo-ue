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

Pictures (PNG; this starts the full editor off screen, so it takes a bit longer):

    python kismo_apply.py --config kismo.json --render pics/ --asset /Game/UI/WBP_Menu
        # pics/WBP_Menu.widget.png as at runtime, and pics/WBP_Menu.<Graph>.png for every graph with nodes

A job of kind "patch" changes part of a graph instead of replacing it. Its "ops" run in order:

    {"add_file": "snippet.txt"} or {"add": "<text>"}   paste nodes (optional "at": [x, y]); later ops use their names
    {"link": ["A.then", "B.execute"]}                   wire two pins
    {"unlink": ["A.then"]} / {"unlink": ["A.then", "B.execute"]}   break all wires of a pin / one wire
    {"remove": "NodeName"}                              delete a node
    {"set": ["Node.Pin", "value"]}                      type a value into an unwired input pin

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
    ap.add_argument("--render", metavar="DIR", help="pictures instead: PNGs of the --asset widget trees and graphs in DIR")
    ap.add_argument("--asset", action="append", default=[],
                    help="with --export or --render: a whole asset (/Game/...), repeatable")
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
    out_dir = os.path.abspath(args.export or args.render) if (args.export or args.render) else None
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
        elif kind == "patch":
            for op in j.get("ops", []):
                if "add_file" in op:
                    op["add_file"] = os.path.normpath(os.path.join(base, op["add_file"]))
                    if not os.path.isfile(op["add_file"]):
                        sys.exit("Job %s: add_file not found: %s" % (n, op["add_file"]))
        jobs.append(j)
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
    env = dict(os.environ, KISMO_JOB=job_file)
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


def compile_and_save(bp, name, restore=False):
    msgs = ue.KismoLibrary.compile_with_log(bp)
    errors = [m for m in msgs if m.startswith("Error")]
    for m in msgs:
        if not m.startswith("Note"):
            log(m)
    if errors:
        log("ERROR %s not saved (%d errors)" % (name, len(errors)))
        if restore:
            # Load the saved version back, so an open editor doesn't keep the broken one
            try:
                ue.EditorLoadingAndSavingUtils.reload_packages([bp.get_outermost()],
                                                               ue.ReloadPackagesInteractionMode.ASSUME_POSITIVE)
                log("  %s reloaded from disk: the saved version is unchanged" % name)
            except Exception as e:
                log("  %s could not be reloaded (%s); the editor holds the unsaved, broken version" % (name, e))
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
        what = next((k for k in ("add", "add_file", "link", "unlink", "remove", "set") if k in op), None)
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
                r = K.set_pin_default(bp, graph, a, pa, str(op["set"][1]))
            else:
                r = "Error: op %d has none of add, add_file, link, unlink, remove, set" % i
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
    what = j.get("what") or (["widget"] if is_widget else ["EventGraph"])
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
    if mode == "render":
        render_job(j)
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
    elif kind == "patch":
        log("%s/%s: patch" % (name, j.get("graph")))
        if not patch_graph(bp, j):
            log("ERROR %s not saved (a patch step failed)" % name)
            if j.get("_existed"):
                try:
                    ue.EditorLoadingAndSavingUtils.reload_packages([bp.get_outermost()],
                                                                   ue.ReloadPackagesInteractionMode.ASSUME_POSITIVE)
                    log("  %s reloaded from disk: the saved version is unchanged" % name)
                except Exception as e:
                    log("  %s could not be reloaded (%s)" % (name, e))
            return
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
    compile_and_save(bp, name, restore=j.get("_existed", False))


def run_inside():
    with open(os.environ["KISMO_JOB"], encoding="utf-8") as f:
        run_jobs(json.load(f))
    if os.environ.get("KISMO_QUIT"):
        ue.SystemLibrary.quit_editor()


if IN_EDITOR and os.environ.get("KISMO_JOB"):
    run_inside()
elif __name__ == "__main__":
    run_outside()
