"""kismo_apply: write Blueprint graphs and widget trees from text files, headless, with the Kismo plugin.

Usage (editor closed):

    python kismo_apply.py --config kismo.json            # every job in the config
    python kismo_apply.py --config kismo.json hello      # only the named jobs

For each job it can create the asset, add member variables, replace a graph or a widget tree with the copy/paste
text, compile, print every compiler warning and error, and save only when there are 0 errors. Nodes the editor
refused on import (fewer imported than 'Begin Object' blocks in the text) are reported as errors by name.

The script runs twice: outside the editor it writes the job list and starts UnrealEditor-Cmd with itself;
inside the editor (where `import unreal` works) it does the work. Exit code 0 = everything compiled and saved.

Config (JSON, paths relative to the config file):

    {
      "engine": "C:/Program Files/Epic Games/UE_5.3",      # or env KISMO_ENGINE, or --engine
      "project": "MyGame/MyGame.uproject",                 # or --project
      "jobs": {
        "hello": {
          "asset": "/Game/KismoExample/BP_Hello",
          "kind": "graph",                                   # graph | widget | override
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
    ap.add_argument("jobs", nargs="*", help="job names (default: all)")
    args = ap.parse_args()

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
    ue_cmd = os.path.join(engine, "Engine", "Binaries", "Win64", "UnrealEditor-Cmd.exe")
    if not os.path.isfile(ue_cmd):
        sys.exit("UnrealEditor-Cmd.exe not found: " + ue_cmd)

    all_jobs = cfg.get("jobs", {})
    names = args.jobs or list(all_jobs)
    unknown = [n for n in names if n not in all_jobs]
    if unknown:
        sys.exit("Unknown job(s): " + ", ".join(unknown))
    jobs = []
    for n in names:
        j = dict(all_jobs[n])
        j["name"] = n
        if j.get("kind", "graph") in ("graph", "widget"):
            j["text"] = os.path.normpath(os.path.join(base, j["text"]))
        jobs.append(j)

    fd, job_file = tempfile.mkstemp(prefix="kismo_", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(jobs, f)
    env = dict(os.environ, KISMO_JOB=job_file)
    try:
        p = subprocess.run([ue_cmd, project, "-run=pythonscript", "-script=" + os.path.abspath(__file__),
                            "-unattended", "-nop4", "-nosplash", "-stdout"],
                           capture_output=True, text=True, encoding="cp1252", errors="replace", env=env)
    finally:
        os.remove(job_file)

    ok, seen = True, False
    for line in p.stdout.splitlines():
        if "Warning/Error Summary" in line:
            break  # the editor repeats every warning in a summary at the end
        if TAG in line:
            seen = True
            msg = line.split(TAG, 1)[1].strip()
            print(msg)
            if msg.startswith("ERROR") or msg.startswith("Error"):
                ok = False
        elif "Traceback" in line or "LogPython: Error" in line:
            print(line.strip())
            ok = False
    if not seen:
        print("The editor printed nothing from Kismo. Is the plugin (and Python Editor Script Plugin) enabled in the "
              "project? Last lines of the editor output:")
        print("\n".join(p.stdout.splitlines()[-15:]))
        ok = False
    sys.exit(0 if ok else 1)


# ---------------------------------------------------------------------------------------------------------------
# Inside the editor
# ---------------------------------------------------------------------------------------------------------------
def log(m):
    ue.log_warning(TAG + " " + m)


def load_or_create(job):
    path = job["asset"]
    folder, name = path.rsplit("/", 1)
    bp = ue.load_asset(path + "." + name) if ue.EditorAssetLibrary.does_asset_exist(path) else None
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


def run_inside():
    K = ue.KismoLibrary
    with open(os.environ["KISMO_JOB"], encoding="utf-8") as f:
        jobs = json.load(f)
    for j in jobs:
        kind = j.get("kind", "graph")
        name = j["asset"].rsplit("/", 1)[1]
        log("--- %s (%s %s)" % (j["name"], name, kind))
        bp = load_or_create(j)
        if not bp:
            log("ERROR %s not found" % j["asset"])
            continue
        add_variables(bp, j)

        if kind == "override":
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
                continue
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
            continue
        compile_and_save(bp, name)


if IN_EDITOR:
    run_inside()
elif __name__ == "__main__":
    run_outside()
