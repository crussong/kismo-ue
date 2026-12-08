<p align="center"><img src="docs/logo.png" width="180" alt="Kismo logo"></p>

# Kismo

**Blueprints as code for Unreal Engine.**

Kismo is a small editor plugin plus a Python driver that let a script do what you do by hand in the Blueprint
editor: select all, copy, delete, paste, compile, read the errors and save. Your graphs live as text or as Python,
and can be exported, generated, diffed, reviewed and re-applied in seconds: headless with the editor closed, or
live in the open editor. An MCP server gives AI agents the same tools directly.

It was born in a game-modding project where an AI coding agent writes the Blueprints. Instead of a human pasting
text into the editor and reading the errors back, the agent runs one command and reads the compiler output itself.

```
$ python python/kismo_apply.py --config examples/hello/kismo.json
--- hello (BP_KismoHello graph)
BP_KismoHello created (parent /Script/Engine.Actor)
variable bSaidHello: added
BP_KismoHello/EventGraph: 3 old nodes removed, 7 of 7 imported
Status: 0 errors, 0 warnings
BP_KismoHello saved: True
```

## Why

Unreal's editor Python can load, save and compile Blueprints, but in 5.3 it cannot edit a graph, has no
`add_member_variable`, and cannot describe array types. What the editor *can* do is import the text it writes to
the clipboard when you copy nodes. Kismo exposes that import, plus the missing bits, as functions callable from
Python (`unreal.KismoLibrary`).

## What's inside

| Part | What it does |
|---|---|
| `Kismo/` | The editor plugin (C++, editor-only, no runtime code). |
| `python/kismo_apply.py` | The driver. Starts `UnrealEditor-Cmd` headless and runs jobs from a JSON config: create the asset, add variables, replace a graph or widget tree, compile, print messages, save only with 0 errors. With `--export` it goes the other way and writes assets out as text. |
| `python/kismo_mcp.py` | An MCP server for AI agents (Claude Code, Codex, Cursor, ...): list, export, apply and compile Blueprints as tools, in the open editor or headless. |
| `python/kismo_nodes.py` | Builds node text in Python: events, function calls, branches, variables, loops, Print String. |
| `python/kismo_widgets.py` | Builds UMG widget-tree text in Python: text, borders, boxes, buttons, size boxes, slots, colors. |
| `examples/hello/` | An actor Blueprint and a widget Blueprint with its graph, from Python to compiled assets. |

### Plugin functions (`unreal.KismoLibrary`)

| Function | Like doing this by hand |
|---|---|
| `list_graphs(bp)` | Looking at the graph list in My Blueprint |
| `export_graph_nodes(bp, graph)` | Ctrl+A, Ctrl+C in a graph. Returns `(count, text)` |
| `export_widget_tree(widget_bp)` | Selecting the root widget and Ctrl+C in the designer. Returns `(count, text)` |
| `replace_graph_nodes(bp, graph, text)` | Ctrl+A, Del, Ctrl+V in a graph. Returns `(imported, removed, imported_names)` |
| `replace_widget_tree(widget_bp, text)` | Ctrl+A, Del, Ctrl+V in the widget designer |
| `add_override_forwarder(bp, override, event)` | Overriding a parent function and forwarding it to a custom event |
| `add_member_variable(bp, name, category, sub)` | The + next to Variables (`int`, `bool`, `string`, `name`, `text`, `real`/`double`...) |
| `add_array_member_variable(bp, name, category, sub)` | The same, as an array |
| `add_object_member_variable(bp, name, class_path)` | A variable of an object type, e.g. `/Script/Engine.Actor` |
| `add_struct_member_variable(bp, name, struct_path, array)` | A variable of a struct type, e.g. `/Script/CoreUObject.Vector` |
| `compile_with_log(bp)` | Compile, then read the Compiler Results tab |

## Install

Tested with **Unreal Engine 5.3** on **Windows (Win64)**.

**Prebuilt (no Visual Studio needed):** download the release zip and copy the `Kismo` folder to
`YourProject/Plugins/Kismo`.

**From source:** build the plugin against your engine (needs Visual Studio 2022 with the C++ workload):

```
"C:\Program Files\Epic Games\UE_5.3\Engine\Build\BatchFiles\RunUAT.bat" BuildPlugin ^
  -Plugin="C:\path\to\kismo-ue\Kismo\Kismo.uplugin" ^
  -Package="C:\path\to\Kismo_UE5.3" -TargetPlatforms=Win64 -Rocket
```

Copy `Binaries`, `Source` and `Kismo.uplugin` from the package folder to `YourProject/Plugins/Kismo`.

Then enable, in the project, **Kismo**, **Python Editor Script Plugin** and **Editor Scripting Utilities**
(Edit > Plugins, or the `Plugins` list of the `.uproject`).

The driver and the MCP server need Python 3.9+ on your PC (standard library only).

## Quick start

1. Close the editor (the driver opens the project itself, and two editors on one project fight over files).
2. In `examples/hello/kismo.json`, set `project` to your `.uproject` (or pass `--project`).
3. Generate the graph text and apply it:

```
cd examples/hello
python make_hello.py
python ../../python/kismo_apply.py --config kismo.json
```

Open the project: `/Game/KismoExample/BP_KismoHello` now has an event graph that prints "Hello from Kismo" on
BeginPlay, sets `bSaidHello`, and a custom event `SayAgain` that greets again once it has.

The widget example builds `/Game/KismoExample/WBP_KismoHello` (a panel with a title, a line of text and a
button), then its event graph, which sets the title on Construct:

```
python make_hello_widget.py
python ../../python/kismo_apply.py --config kismo.json hello_widget hello_widget_graph
```

![The generated widget in the designer: hierarchy on the left, the panel on the right](docs/widget-example.png)

The designer shows "(not constructed yet)"; in game, Construct runs and the title becomes "Hello from Kismo".
The two jobs run in this order on purpose: the graph reads the widget `Title`, which only exists once the tree is
compiled.

The config format is documented at the top of `python/kismo_apply.py`. Job kinds are `graph`, `widget`,
`variables` and `override`. The exit code is 0 only when every job compiled and saved, so it works in scripts and CI.

## Export: the way back

Any Blueprint or widget Blueprint can be written out as the same text the editor puts on the clipboard, then
edited and applied again. Handy to start from an existing asset instead of an empty one:

```
python ../../python/kismo_apply.py --config kismo.json --export out --asset /Game/UI/WBP_Menu
```

This writes `out/WBP_Menu.<Graph>.txt` for every graph with nodes (event graph, construction script, functions)
and `out/WBP_Menu.widget.txt` for the widget tree. `--export out` without `--asset` exports the graphs and trees of
the config's jobs instead, as `out/<job>.txt`. Engine and plugin content (`/Engine/...`) works too.

The round trip is lossless: we exported the engine's `BP_Sky_Sphere` (122 nodes in three graphs, two of them
functions), rebuilt every graph of a copy from that text, and the copy compiled with 0 errors and exported again
identical in every node, property, pin value and link.

## Writing graphs

- **From Python:** see `kismo_nodes.py` and `examples/hello/make_hello.py`. Each helper returns a node; `link()`
  wires pins by name, `to_text()` gives the paste text.
- **From the editor:** select nodes, Ctrl+C, paste into a text file. That text is a valid job, and it is the best
  way to learn how a node you have never generated looks (pin names, hidden pins, defaults).
- **Widgets:** `kismo_widgets.py` builds designer trees (see `examples/hello/make_hello_widget.py`). Or copy
  widgets in the designer, keep the text, and apply it with kind `widget`. Widgets marked `variable=True` become
  variables your graph can use.

## Gotchas we hit (so you don't have to)

- **The editor drops nodes silently.** Calls to functions marked `BlueprintInternalUseOnly` (and a few other
  cases) are refused on paste with no message. The driver counts the `Begin Object` blocks against the imported
  nodes and names every missing one.
- **Empty and compile before pasting.** If the old graph is still compiled into the class, the editor renames pasted
  custom events that share a name (`MyEvent` becomes `MyEvent_0`), and everything calling them breaks. The driver
  empties the graph and compiles first.
- **Zero defaults get replaced.** A pin default of `0`, `false` or `0.0` that matches the autogenerated default
  is treated as untouched and swapped for the function's C++ default when the node is rebuilt (Subtract's `B`
  becomes 1). `kismo_nodes` writes a differing `AutogeneratedDefaultValue` to keep your value.
- **Pasted loops need their type.** A ForEachLoop over objects stays untyped after a paste unless the text
  carries `ResolvedWildcardType`. `kismo_nodes.for_each()` writes it.
- **Pure nodes run once per consumer.** A pure node with a huge literal (a long string table, say) is evaluated
  again for every pin it feeds. In one project this bloated a Blueprint's bytecode to 40 MB; caching the value in a
  variable once brought it down to 2.3 MB.
- **Function entry nodes can't be pasted twice.** The editor refuses a pasted entry node while the function
  graph has one, and silently drops every link to it: the function compiles fine and does nothing. Kismo keeps
  the graph's entry node, takes the pasted one in, moves its links, position and local variables over, and
  removes it.
- **Git Bash rewrites `/Game/...`.** MSYS turns arguments like `/Game/UI/WBP_Menu` into
  `C:/Program Files/Git/Game/UI/WBP_Menu`. The driver undoes that; other tools may need `MSYS_NO_PATHCONV=1`.
- **5.3's Python can't add variables.** There is no `add_member_variable` and no way to describe an array type,
  which is why Kismo has its own `Add*MemberVariable` functions.

## Using it with an AI coding agent (MCP)

`python/kismo_mcp.py` is an MCP server (stdio, standard library only) with five tools:

| Tool | What it does |
|---|---|
| `kismo_status` | Engine, project, whether the plugin is installed, and which route calls take |
| `kismo_list_graphs` | An asset's graphs with node counts, its parent class, its widget count |
| `kismo_export` | Graphs and widget trees as copy/paste text, inline or as files |
| `kismo_apply` | Jobs like in `kismo.json` (create, variables, graph, widget, override), with the text inline or as a file; compiles, reports, saves only with 0 errors |
| `kismo_compile` | Compile one Blueprint and list every message, optionally save |

Register it with your agent. For Claude Code, a `.mcp.json` in your project:

```json
{
  "mcpServers": {
    "kismo": {
      "command": "python",
      "args": ["C:/path/to/kismo-ue/python/kismo_mcp.py",
               "--engine", "C:/Program Files/Epic Games/UE_5.3",
               "--project", "C:/path/to/MyGame/MyGame.uproject"]
    }
  }
}
```

Other agents take the same command and arguments in their own MCP config. `--config kismo.json` works instead of
`--engine` and `--project`.

**Two routes, picked per call:**

- **Live:** if the editor has the project open with **Remote Execution** enabled (Project Settings > Plugins >
  Python > Enable Remote Execution, then restart the editor), calls run inside it and take about a second. The
  editor shows every change at once. Kismo closes an asset's editor tabs before it replaces its graphs.
- **Headless:** otherwise every call starts `UnrealEditor-Cmd`, about 10 to 30 seconds. Batch jobs into one
  `kismo_apply` call. Don't keep the project open in an editor without Remote Execution meanwhile; Kismo warns when
  it sees one running.

`--mode live` or `--mode headless` (or `KISMO_MODE`) forces a route.

The loop that works: the agent exports what is there, writes or generates the new text (by hand or with
`kismo_nodes.py`), applies it, reads the compiler messages and refused nodes, fixes and applies again. A human
only looks at the result.

Without MCP, the same loop works with `kismo_apply.py` on the command line.

## Limits

- Tested on UE 5.3, Win64 only. Other 5.x versions will likely need small changes; reports and PRs are welcome.
- Editor-only. Nothing of Kismo ends up in a packaged game.
- The MCP server is tested with the official MCP Python SDK client. Live mode uses the engine's own
  `remote_execution.py` and reaches editors on this PC only.
- Replacing a graph replaces **all** of its nodes (a function keeps its entry node). Keep hand-made nodes in a
  separate graph or function, or export first and edit the text.
- Export and apply work on graphs and widget trees. Variables, function signatures and components are not part of
  the text; add variables with the `variables` list of a job.

## License

MIT, see `LICENSE`. Kismo contains no engine code; it calls the engine's editor API.
Unreal and Unreal Engine are trademarks of Epic Games, Inc. Kismo is not affiliated with or endorsed by Epic Games.
