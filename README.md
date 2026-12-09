<p align="center"><img src="docs/logo.png" width="180" alt="Kismo logo"></p>

![Unreal Engine](https://img.shields.io/badge/Unreal_Engine-5.3_%7C_5.7_%7C_5.8-313131?style=flat-square&logo=unrealengine)
[![License](https://img.shields.io/badge/License-MIT-27864A?style=flat-square)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.9+-3776AB?style=flat-square&logo=python&logoColor=white)
[![Sponsor Kismo](https://img.shields.io/badge/Sponsor-Kismo-EA4AAA?style=flat-square&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/crussong)

# Kismo

**Blueprints as code for Unreal Engine.**

Kismo is a small editor plugin plus a Python driver that let a script do what you do by hand in the Blueprint
editor: select all, copy, delete, paste, compile, read the errors and save. Your graphs live as text or as Python,
and can be exported, outlined, diffed, patched, checked, rendered to pictures and re-applied in seconds: headless
with the editor closed, or live in the open editor. Blueprint graphs, widget trees, material graphs and Animation
Blueprints all work, and a Blueprint can be built from zero: variables, functions, event dispatchers, components,
structs and enums. An MCP server gives AI agents the same tools directly.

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
| `python/kismo_apply.py` | The driver. Starts `UnrealEditor-Cmd` headless and runs jobs from a JSON config: create the asset, add members, create structs and enums, replace or patch a graph, replace a widget tree, compile, print messages and hints, save only with 0 errors. `--check` does all of it without saving, `--export` writes assets out as text, `--render` as pictures. |
| `python/kismo_describe.py` | Turns copy/paste text into a short outline (about 20 times smaller), diffs two versions node by node, and lints for typical traps (`--lint`). Plain Python, no editor. |
| `python/kismo_setup.py` | Installs Kismo into a project and undoes it: finds projects, shows what will change, backs up, installs, registers the MCP server, proves it works with a test build that saves nothing. |
| `python/kismo_mcp.py` | An MCP server for AI agents (Claude Code, Codex, Cursor, ...): read, outline, diff, patch, apply, check, compile and look at Blueprints and materials as tools, in the open editor or headless. |
| `python/kismo_nodes.py` | Builds node text in Python: events (interface events too), function calls, branches, variables, loops, Print String. |
| `python/kismo_widgets.py` | Builds UMG widget-tree text in Python: text, borders, boxes, buttons, size boxes, slots, colors. |
| `examples/hello/` | An actor Blueprint and a widget Blueprint with its graph, from Python to compiled assets; an enum, a struct, a Blueprint Interface, a Blueprint built from members only, and a material. |
| `tests/run_tests.py` | The test suite: the round trips below, run headless against every installed engine. |

### Plugin functions (`unreal.KismoLibrary`)

`asset` is a Blueprint (also Widget and Animation Blueprints) or a material; a material has one graph, `Material`.
Functions that return a string start it with `ok:` or `Error:`.

| Function | Like doing this by hand |
|---|---|
| `list_graphs(asset)` | Looking at the graph list in My Blueprint |
| `export_graph_nodes(asset, graph)` | Ctrl+A, Ctrl+C in a graph. Returns `(count, text)` |
| `export_widget_tree(widget_bp)` | Selecting the root widget and Ctrl+C in the designer. Returns `(count, text)` |
| `replace_graph_nodes(asset, graph, text)` | Ctrl+A, Del, Ctrl+V in a graph. Returns `(imported, removed, imported_names)` |
| `replace_widget_tree(widget_bp, text)` | Ctrl+A, Del, Ctrl+V in the widget designer |
| `add_override_forwarder(bp, override, event)` | Overriding a parent function and forwarding it to a custom event |
| `add_variable(bp, name, type, default)` | The + next to Variables, then typing a default. Type as text, see below |
| `implement_interface(bp, interface)` | Class Settings > Implemented Interfaces > Add |
| `set_variable_options(bp, name, options_json)` | Ticking a variable's boxes in the Details panel: category, tooltip, flags, replication |
| `add_function(bp, name, inputs, outputs, pure)` | The + next to Functions, then adding inputs and outputs (`["Amount:int"]`) |
| `add_event_dispatcher(bp, name, params)` | The + next to Event Dispatchers, with its parameters |
| `add_component(bp, name, class, parent)` | Add in the Components panel, dropped onto a parent (own, inherited or native) |
| `set_default(bp, component, property, value)` | Typing a value in the Details panel of the class defaults (`component` None) or of a component |
| `create_struct(path, fields)` | Creating a Structure asset and adding its fields (`["Count:int"]`) |
| `create_enum(path, entries)` | Creating an Enumeration asset and adding its entries |
| `export_members(bp)` | Reading My Blueprint, the Components panel and Class Defaults. Returns the members as JSON |
| `add_member_variable(bp, name, category, sub)` and `add_array_/object_/struct_member_variable` | Older variable functions of 0.1, still there |
| `add_graph_nodes(asset, graph, text)` | Ctrl+V without deleting anything. Returns `(imported, names)` |
| `list_graph_nodes(asset, graph)` | The node names of a graph |
| `link_pins(asset, graph, a, pin_a, b, pin_b)` | Dragging a wire between two pins (with the editor's rules and conversions) |
| `unlink_pins(asset, graph, a, pin_a, b, pin_b)` | Alt+click on a pin, or breaking one wire (`b` = None: all of the pin's wires) |
| `remove_graph_node(asset, graph, node)` | Selecting a node and pressing Del |
| `set_pin_default(asset, graph, node, pin, value)` | Typing a value into an input pin (checked like the editor's input boxes) |
| `set_node_property(asset, graph, node, property, value)` | Typing a value in a node's Details panel (material nodes: their expression, e.g. `ParameterName`) |
| `render_widget(widget_bp, png, w, h, background)` | Looking at the widget in game: renders it, Construct included, to a PNG |
| `render_graph(asset, graph, png, max_size)` | A screenshot of the whole graph as the graph editor shows it |
| `compile_with_log(asset)` | Compile (Blueprint or material), then read the Compiler Results tab |

## Easiest setup: let your agent do it

Close the Unreal Editor, start your agent (Claude Code, Codex, Cursor, ...) in your project folder, the one with
the `.uproject`, and say:

> Install Kismo from github.com/crussong/kismo-ue into this project. Follow "Setup steps for agents" in its README.

The agent walks you through five short steps: it finds your project, shows exactly what will change and asks
before it changes anything, backs up every file it touches, installs, and proves it works by building a test
Blueprint (nothing is saved). If you ever want it gone: `kismo_setup.py restore` puts everything back.

### Setup steps for agents

You are installing Kismo for a user who may not be technical. Two things matter equally: **the practice** (change
nothing the user didn't agree to, back up first, prove it works) and **the presentation** (guide them step by step,
calm and clear). `kismo_setup.py` does the work and reports every step; your job is to run it in the right order,
show its results as below, and ask the two questions. Speak the user's language.

**The five steps**

1. **Check.** Windows; Python 3.9+ (`python --version`, else `py --version`: then use `py` below). Find the
   project: a `.uproject` in the folder you run in. If there is none, look in its subfolders,
   `~/Documents/Unreal Projects` and the user's folder (3 levels deep, skip `Saved`, `Intermediate`, `Binaries`,
   `DerivedDataCache`). Read each one's `EngineAssociation`: Kismo ships for **5.3, 5.7 and 5.8**. Projects on
   another version are a `!` line ("no Kismo build for 5.6 yet"), never an answer to pick. One supported project:
   confirm it. Several: **question 1**, which one. None: stop and say so plainly (building from source is possible,
   see "Install by hand").
2. **Download** the newest release for that engine and unzip it to `~/Kismo` (`<kismo>` below is the unzipped
   `Kismo-<version>` folder). With the GitHub CLI:
   `gh release download -R crussong/kismo-ue --pattern "Kismo-*-UE5.8-Win64.zip" --dir "$HOME/Kismo"`.
   Without it (PowerShell):
   ```powershell
   $a = (Invoke-RestMethod https://api.github.com/repos/crussong/kismo-ue/releases/latest).assets |
        Where-Object name -like "*-UE5.8-Win64.zip"
   New-Item -ItemType Directory -Force "$HOME/Kismo" | Out-Null
   Invoke-WebRequest $a.browser_download_url -OutFile "$HOME/Kismo/$($a.name)"
   Expand-Archive "$HOME/Kismo/$($a.name)" "$HOME/Kismo" -Force
   ```
3. **Preview.** `python <kismo>/python/kismo_setup.py install "<.uproject>" --dry-run --json`. Show what will change
   and where the backup goes (`<project>/Saved/KismoBackup/`), then **question 2**: install now? Pass `--agent`
   for the agent you are (`claude` writes `.mcp.json`; `codex`, `cursor`, `vscode`, or `none`).
4. **Install.** The same command without `--dry-run`. It refuses while the project is open in the editor or when
   the zip is for another engine; then show the reason and what to do, and wait.
5. **Verify.** `python <kismo>/python/kismo_setup.py verify "<.uproject>" --json`. It builds and compiles the
   example Blueprints headless and saves nothing (about a minute; the first start of a big project takes longer,
   say so). Then show the finish card.

Every command exits with 0 when it worked. In `--json`, each step has a `status`: `done` (changed something),
`ok` (already right), `skipped`, `warning`, `error`. Never go on after an `error`. Change nothing yourself that the
script doesn't: no other files, no other plugins (the script names other plugins in the project; just mention
them).

**How to show it.** One message per step. Each step looks the same:

- a heading `Kismo setup · Step N of 5 · <title>` with a progress bar `▰▰▰▱▱` (filled = this step and the ones
  before);
- one sentence on what happens and why;
- the results in a `diff` block: `+` for done and ok, `-` for errors, a plain line starting with `!` for warnings;
- at most one question, with numbered answers (use your client's choice buttons if it has them).

No raw command output, no JSON, no stack traces; full paths only where the user needs them (the project, the
backup). When something fails: what happened, why, and the one thing to do, in that order. In the finish card,
the three first things to try name real assets of the project where you can (a `BP_` or `WBP_` file under
`Content`), so the user sees Kismo work on their own work.

Example, step 3:

> ### Kismo setup · Step 3 of 5 · Preview
> `▰▰▰▱▱`
>
> Nothing has changed yet. This is what installing will do in **ShooterGame**:
>
> ```diff
> + Plugins/Kismo                add Kismo 1.1.0
> + ShooterGame.uproject         enable Kismo, Python, Editor Scripting
> + Config/DefaultEngine.ini     Remote Execution on (live mode)
> + .mcp.json                    register the kismo server
> ! Other plugins in the project: GSAutomation (not touched)
> ```
>
> Every file above is copied to `Saved/KismoBackup/` first.
>
> **Install now?** 1 · Yes, install   2 · No, stop here

The finish card:

> ### ✅ Kismo is ready · Step 5 of 5
> `▰▰▰▰▰`
>
> ```diff
> + Kismo 1.1.0 for UE 5.8 in ShooterGame
> + Test build: 7 example assets built and compiled, nothing saved
> + Backup: Saved/KismoBackup/2026-12-09_143012
> ```
>
> | Next | |
> |---|---|
> | 1 | Restart me in the project folder, so I load the Kismo tools (allow the `kismo` server once) |
> | 2 | Open the project in the Unreal Editor |
>
> **Then try one of these:**
> - "Explain the Blueprint BP_ThirdPersonCharacter to me"
> - "Make a door that opens when I press E"
> - "Show me a picture of WBP_MainMenu"
>
> To undo everything: `python <kismo>/python/kismo_setup.py restore "<.uproject>"`

If the engine is installed somewhere Kismo doesn't look, add `"--engine", "<engine folder>"` to the server's args
in the MCP config.

## Install by hand

Tested with **Unreal Engine 5.3**, **5.7** and **5.8** on **Windows (Win64)**. Each release has one zip per engine.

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
`patch`, `members`, `struct`, `enum` and `override`. The exit code is 0 only when every job compiled and saved, so it
works in scripts and CI.

## Building a Blueprint from zero

A job can give a Blueprint everything that is not part of a graph: variables, functions with inputs and outputs,
event dispatchers, components and their settings, and class defaults. Structs and enums are their own jobs. From
`examples/hello/kismo.json`:

```json
"hello_mood": {"asset": "/Game/KismoExample/E_KismoMood", "kind": "enum", "entries": ["Calm", "Angry"]},
"hello_loot": {"asset": "/Game/KismoExample/S_KismoLoot", "kind": "struct",
               "fields": ["Item:name", "Amount:int", "Mood:enum:/Game/KismoExample/E_KismoMood"]},
"hello_usable": {"asset": "/Game/KismoExample/BPI_KismoUsable", "kind": "members", "create": "interface",
                 "functions": [{"name": "Use", "inputs": ["ByWho:object:Actor"]},
                               {"name": "CanUse", "inputs": ["ByWho:object:Actor"], "outputs": ["Ok:bool"]}]},
"hello_chest": {
  "asset": "/Game/KismoExample/BP_KismoChest", "kind": "members", "create": "/Script/Engine.Actor",
  "interfaces": ["/Game/KismoExample/BPI_KismoUsable"],
  "variables": [{"name": "Loot", "type": "struct:/Game/KismoExample/S_KismoLoot[]"},
                {"name": "Mood", "type": "enum:/Game/KismoExample/E_KismoMood"},
                {"name": "Speed", "type": "float", "default": 600,
                 "category": "Chest", "tooltip": "How fast the lid opens", "instance_editable": true},
                {"name": "Prices", "type": "map<name, int>", "default": "((\"Gold\",5),(\"Wood\",1))"}],
  "functions": [{"name": "TakeLoot", "inputs": ["Who:object:Actor"], "outputs": ["Got:int"]}],
  "dispatchers": [{"name": "OnLooted", "params": ["Who:object:Actor", "Amount:int"]}],
  "components": [{"name": "Box", "class": "StaticMeshComponent", "set": {"StaticMesh": "/Engine/BasicShapes/Cube.Cube"}},
                 {"name": "Lid", "class": "StaticMeshComponent", "parent": "Box",
                  "set": {"StaticMesh": "/Engine/BasicShapes/Cube.Cube", "RelativeLocation.Z": 60}}],
  "defaults": {"Mood": "Angry"}
}
```

**Variable options** are the checkboxes and fields of a variable's Details panel. All are optional; options left out
stay as they are, so a job run again doesn't undo changes made by hand in the editor.

| Option | Details panel | Values |
|---|---|---|
| `category` | Category (`"Stats\|Weapon"` nests) | text; `""` is the default category |
| `tooltip` | Description | text; `""` removes it |
| `instance_editable` | Instance Editable (the eye) | `true` / `false` |
| `read_only` | Blueprint Read Only | `true` / `false` |
| `expose_on_spawn` | Expose on Spawn | `true` / `false` |
| `private` | Private | `true` / `false` |
| `replication` | Replication | `"none"`, `"replicated"`, `"repnotify"` (adds `OnRep_<Name>` like the editor) |
| `rep_notify` | the RepNotify function, if not `OnRep_<Name>` | function name |
| `replication_condition` | Replication Condition | `"None"`, `"InitialOnly"`, `"OwnerOnly"`, `"SkipOwner"`, `"SimulatedOnly"`, `"AutonomousOnly"`, `"Custom"`, ... |

An unknown option, a misspelled value or a condition without replication is an error, and the Blueprint is not
saved.

```
--- hello_chest (BP_KismoChest members)
BP_KismoChest created (parent /Script/Engine.Actor)
variable Loot (Array of S Kismo Loot Structures)
variable Mood (E_KismoMood Enum)
variable Speed (Float (single-precision))
event dispatcher OnLooted added, new parameters: Who (Actor Object Reference), Amount (Integer)
function TakeLoot added, new parameters: Who (Actor Object Reference), Got (Integer)
component Box (StaticMeshComponent) under DefaultSceneRoot
StaticMesh = /Script/Engine.StaticMesh'/Engine/BasicShapes/Cube.Cube'
component Lid (StaticMeshComponent) under Box
StaticMesh = /Script/Engine.StaticMesh'/Engine/BasicShapes/Cube.Cube'
RelativeLocation.Z = 60.000000
Speed = 600.000000
Mood = NewEnumerator1 (Angry)
Status: 0 errors, 0 warnings
BP_KismoChest saved: True
```

- **Types are text:** `bool`, `int`, `int64`, `byte`, `float`, `double`, `string`, `name`, `text`, `vector`,
  `vector2d`, `rotator`, `transform`, `color`, `linearcolor`, or `object:`, `class:`, `softobject:`, `softclass:`,
  `interface:`, `struct:`, `enum:` followed by a path or a short native name (`Actor`). `[]` makes an array,
  `set<name>` a set and `map<name, int>` a map; set elements and map keys must be hashable (not `text`), and
  Blueprints don't nest containers. Parameters and fields are `Name:type`, e.g. `Prices:map<name, float>`.
- **Interfaces:** `"create": "interface"` makes a Blueprint Interface; give it `functions`. `"interfaces"` lists what a
  Blueprint implements (a Blueprint Interface path or a native one like `/Script/Engine.Interface_AssetUserData`).
  Interface functions with outputs get their own graph (write it with `"graph": "CanUse"`); the others are events
  for the EventGraph: `kismo_nodes.interface_event("/Game/KismoExample/BPI_KismoUsable", "Use", 0, 0)` writes one,
  or paste one copied from the editor.
- **Every step can run again.** What exists stays (`Speed exists`), what is missing is added.
- **Values are checked.** Numbers, bools and enum entries (by their display name) are checked before they are set;
  `abc` for a float is an error, not a silent 0.
- **The graph text follows.** A job with `graph` and `text` adds the members first and pastes the graph after, so
  the graph can use them; a function's graph is replaced like any other.
- Jobs run in order, so put enums before the structs that use them, and both before the Blueprints.

## Materials and Animation Blueprints

Material graphs and Animation Blueprint graphs (AnimGraph, state machines, states, transitions) use the same
copy/paste text, so export, apply, patch, describe, check and render work on them too.

```json
"hello_material": {"asset": "/Game/KismoExample/M_KismoHello", "kind": "graph", "graph": "Material",
                   "text": "hello_material.txt", "create": "Material"}
```

- A material has one graph, `Material`. Compiling it compiles its shaders and reports their errors, like
  `(Node Add) Arithmetic between types float3 and float2 are undefined`; with errors nothing is saved.
- Material node settings (a parameter's name, a constant's value) are properties of the node, not pins: patch them
  with `{"prop": ["MaterialGraphNode_1.ParameterName", "Shine"]}`.
- `"create": "/Script/Engine.AnimInstance"` plus `"skeleton": "/Game/.../MySkeleton"` creates an Animation
  Blueprint.
- Nodes the editor keeps (Material Output, Output Pose, a state machine's Entry, a state's or transition's result)
  are not replaced: Kismo moves the pasted copy's links and position onto the kept node, as with function entries.

## Check without saving

`--check` runs every job as usual (create, members, paste, compile, hints) and then throws it all away: changed
assets are reloaded from disk, new ones removed. Jobs in a check still see what the jobs before them made, so a
whole chain of enum, struct and Blueprint can be checked at once. `--check-asset /Game/BP_Door` compiles an
existing asset and lists hints without changing it.

```
python ../../python/kismo_apply.py --config kismo.json --check
```

Hints point at typical traps the compiler doesn't mention:

```
Hint: K2Node_CallFunction_4 (Call PrintString [KismetSystemLibrary]): exec input not wired, so it never runs
Hint: K2Node_CallFunction_5 (Call Concat_StrStr [KismetStringLibrary]): result not used
Hint: K2Node_CallFunction_0 (Call Concat_StrStr [KismetStringLibrary]): pure, so it runs again for each of the 3
nodes that read it, and 2.9 KB of literal data is copied into the bytecode each time; store it in a local variable once
```

They cover loose exec inputs, unused results, pure nodes read by several nodes (the 40 MB trap from the gotchas
below), pure nodes feeding a loop's array, dangling reroutes, stacked nodes, and material outputs with nothing
connected. `python kismo_describe.py --lint graph.txt` runs the same checks on text, without an editor.

## Export: the way back

Any Blueprint or widget Blueprint can be written out as the same text the editor puts on the clipboard, then
edited and applied again. Handy to start from an existing asset instead of an empty one:

```
python ../../python/kismo_apply.py --config kismo.json --export out --asset /Game/UI/WBP_Menu
```

This writes `out/WBP_Menu.<Graph>.txt` for every graph with nodes (event graph, construction script, functions),
`out/WBP_Menu.widget.txt` for the widget tree, and `out/WBP_Menu.members.json` for everything that is not in a
graph. `--export out` without `--asset` exports the graphs and trees of the config's jobs instead, as
`out/<job>.txt`. Engine and plugin content (`/Engine/...`) works too. Materials export their one graph,
`out/M_Glow.Material.txt`.

The round trip is lossless: we exported the engine's `BP_Sky_Sphere` (122 nodes in three graphs, two of them
functions), rebuilt every graph of a copy from that text, and the copy compiled with 0 errors and exported again
identical in every node, property, pin value and link.

### Members

The `.members.json` has the shape of a job: the parent class (`create`, or `interface` for a Blueprint Interface),
the implemented `interfaces`, variables with their types, defaults and details-panel options,
functions with inputs and outputs, event dispatchers, components with their parents and the settings that differ
from the component's class, settings of the parent's native components (a Character's mesh offset, say), and class
defaults that differ from the parent.

```json
{
  "asset": "/Game/Characters/BP_Hero",
  "create": "/Script/Engine.Character",
  "variables": [{"name": "Health", "type": "float", "default": "75.000000", "category": "Stats",
                 "instance_editable": true, "replication": "repnotify"}],
  "functions": [{"name": "Heal", "inputs": ["Amount:float"], "outputs": ["NewHealth:float"]}],
  "dispatchers": [{"name": "OnDied", "params": ["Killer:object:/Script/Engine.Actor"]}],
  "components": [
    {"name": "CharacterMesh0", "set": {"RelativeLocation": "(X=0.000000,Y=0.000000,Z=-90.000000)"}},
    {"name": "Lamp", "class": "/Script/Engine.PointLightComponent", "parent": "CharacterMesh0",
     "set": {"Intensity": "2500.000000"}}
  ],
  "defaults": {"bUseControllerRotationYaw": "False"}
}
```

A job takes it back with `"members_file": "out/BP_Hero.members.json"`; keys the job sets itself win. So members
first, then the graphs, rebuilds a Blueprint somewhere else. Exporting a rebuilt Blueprint again gives the same
file. `kismo_describe.py` reads it as a short list.

## Reading: outlines and diffs

Exported text is complete but long: the engine's `BP_Sky_Sphere` function `RefreshMaterial` is 225 KB. An outline
of the same graph is 10 KB, and still names every node, every exec wire, where every input comes from and every
value typed into a pin:

```
$ python python/kismo_describe.py out/BP_Hello.EventGraph.txt
# out/BP_Hello.EventGraph.txt (7 nodes)
K2Node_Event_0: Event ReceiveBeginPlay
  then -> K2Node_CallFunction_0
K2Node_CallFunction_0: Call PrintString [KismetSystemLibrary]
  then -> K2Node_VariableSet_0
  InString = "Hello from Kismo"
K2Node_VariableSet_0: Set bSaidHello
  bSaidHello = true
...
```

Widget trees come out as an indented hierarchy with each widget's changed properties and slot settings.
`--diff old.txt new.txt` compares two versions node by node: `+` new nodes, `-` removed ones, `~` changed ones with
the lines that changed.

## Patching: change part of a graph

Replacing a graph rewrites all of it. A patch job changes only what it names and leaves hand-made nodes alone. Its
ops run in order, on the node names the outline shows:

```json
"insert_print": {
  "asset": "/Game/KismoExample/BP_KismoHello",
  "kind": "patch",
  "graph": "EventGraph",
  "ops": [
    {"add_file": "new_print.txt", "at": [600, 760]},
    {"unlink": ["K2Node_CallFunction_0.then"]},
    {"link": ["K2Node_CallFunction_0.then", "NewPrint.execute"]},
    {"link": ["NewPrint.then", "K2Node_VariableSet_0.execute"]},
    {"set": ["NewPrint.InString", "Inserted by a patch"]}
  ]
}
```

This is the job `insert_print` in `examples/hello` (`make_patch.py` writes `new_print.txt`).

- `add` (text) or `add_file` pastes nodes. Later ops use the snippet's own node names. `"at": [x, y]` puts them at
  a spot; without it, pasted nodes that would land on existing ones are moved below them.
- `link` wires two pins with the editor's rules, including its automatic conversions (a bool into a string pin gets
  a To String node). `unlink` with one pin breaks all of its wires, with two pins just that one.
- `remove` deletes a node. `set` types a value into an unwired input pin: numbers, `true`/`false`, enum entries,
  structs like `(X=1,Y=2,Z=3)`, object paths, text.
- Then it compiles and saves with 0 errors. If any op fails or the compile has errors, nothing is saved, and the
  asset is reloaded from disk, so an open editor doesn't keep a half-patched Blueprint either.

## Pictures

`--render DIR --asset ...` writes PNGs: a widget Blueprint as it looks at runtime (its Construct runs, so text set
there shows), and every graph framed around all its nodes, as the graph editor draws it. Pictures are how an agent
checks a layout, and how a human reviews a generated graph without opening the editor.

![A patched graph rendered by Kismo: the new Print String sits below the others, wired in between](docs/graph-render.png)

Material graphs come out like in the material editor, with each node's preview swatch:

![A material graph rendered by Kismo: a color constant with its preview swatch, wired to the material output](docs/material-render.png)

Rendering needs a real renderer, so headless it starts the full editor off screen instead of `UnrealEditor-Cmd`
(about 15 seconds). In a live editor it takes about a second.

## Writing graphs

- **From Python:** see `kismo_nodes.py` and `examples/hello/make_hello.py`. Each helper returns a node; `link()`
  wires pins by name, `to_text()` gives the paste text. An interface's event:
  `interface_event("/Game/BPI_Usable", "Use", 0, 0)`.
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
- **Pasted nodes rename existing ones.** If a pasted node's name is taken, the editor renames the node that was
  already there, so links aimed at the old name now hit the new node. Patches give pasted nodes free names first.
- **The editor doesn't check bools and numbers.** The graph's own default-value check accepts `maybe` for a bool
  pin. `set` checks bools, numbers and enum entries itself and refuses values on wired pins, where they would do
  nothing.
- **Offscreen pictures leave out parts of the editor's drawing.** Vector icons (event diamonds, the function `f`)
  stay white boxes until the window renderer has rasterized them, and material swatches are drawn by a custom
  element the offscreen renderer skips. Kismo lets the window renderer update its atlases once, and draws each
  swatch itself from the material editor's preview material.
- **Offscreen widget pictures come out double gamma-corrected** with the obvious settings (a near-black panel turns
  mid-grey). Kismo renders linear and encodes sRGB once.
- **5.3's Python can't add variables.** There is no `add_member_variable` and no way to describe an array type,
  which is why Kismo has its own `Add*MemberVariable` functions.

## Using it with an AI coding agent (MCP)

`python/kismo_mcp.py` is an MCP server (stdio, standard library only) with these tools:

| Tool | What it does |
|---|---|
| `kismo_status` | Engine, project, whether the plugin is installed, and which route calls take |
| `kismo_list_graphs` | An asset's graphs with node counts, its parent class, its widget count |
| `kismo_describe` | Outlines of graphs, widget trees and members (from assets or text) |
| `kismo_diff` | What changed: old text against new text or the asset as it is now |
| `kismo_export` | Graphs and widget trees as copy/paste text, and members as JSON, inline or as files |
| `kismo_render` | Pictures of widgets and graphs, returned as images the agent can look at |
| `kismo_patch` | Change part of a graph (add, link, unlink, remove, set, prop), with rollback on failure |
| `kismo_apply` | Jobs like in `kismo.json` (create, members, struct, enum, graph, widget, patch, override), with the text inline or as a file; compiles, reports, saves only with 0 errors |
| `kismo_check` | Compile assets and list hints without changing them, or lint graph text offline |
| `kismo_compile` | Compile one Blueprint or material and list every message, optionally save |

`kismo_apply` and `kismo_patch` take `check: true` for a dry run.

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
`--engine` and `--project`. Both can be left out when the agent runs in the project folder: Kismo takes the
`.uproject` there (or one folder down) and finds the engine from its `EngineAssociation` (Epic launcher installs and
registered source builds).

**Two routes, picked per call:**

- **Live:** if the editor has the project open with **Remote Execution** enabled (Project Settings > Plugins >
  Python > Enable Remote Execution, then restart the editor), calls run inside it and take about a second. The
  editor shows every change at once. Kismo closes an asset's editor tabs before it replaces its graphs.
- **Headless:** otherwise every call starts `UnrealEditor-Cmd`, about 10 to 30 seconds. Batch jobs into one
  `kismo_apply` call. Don't keep the project open in an editor without Remote Execution meanwhile; Kismo warns when
  it sees one running.

`--mode live` or `--mode headless` (or `KISMO_MODE`) forces a route.

**Security note on Remote Execution.** While it is on, any program running on this PC can run Python in the open
editor, with the editor's rights. By default Unreal listens on this PC only (multicast bound to `127.0.0.1`, TTL 0),
so other machines can't reach it unless you change those settings. Turn it on in projects you work on locally, not
on shared or build machines, and leave it off where you don't need live mode: headless works without it.

The loop that works: the agent reads what is there (`kismo_describe`), changes it (`kismo_patch` for a few nodes,
`kismo_apply` for a whole graph or widget tree, by hand or generated with `kismo_nodes.py`), reads the compiler
messages and refused nodes, checks the result with `kismo_diff` and `kismo_render`, and fixes until it is right.
A human only looks at the result.

Without MCP, the same loop works with `kismo_apply.py` on the command line.

## Tests

`tests/run_tests.py` runs Kismo against every Unreal Engine 5 it finds, headless, in a fresh project per engine (in
`%TEMP%/kismo-tests`, never in your projects):

```
python tests/run_tests.py --zips <folder with the release zips>    # or --build, or --plugin 5.8=<built plugin>
python tests/run_tests.py --engine 5.8 --quick                     # one engine, without renders and template
```

| Test | What must hold |
|---|---|
| `status` | The MCP server, started in the project folder, finds project, engine and plugin by itself |
| `example` | `examples/hello` runs with 0 errors, and a second time too |
| `roundtrip` | Export, apply back, export: graphs, widget tree and material identical, node names included |
| `members` | A Blueprint's members and graphs rebuild in another Blueprint identically |
| `options` | Variable options set, exported, switched off again |
| `containers` | Sets, maps, a Blueprint Interface, a native interface and an interface event (from `kismo_nodes`), rebuilt elsewhere identically |
| `patch_check` | A patch with `--check` compiles and saves nothing |
| `errors` | Wrong types, options, names and interfaces are refused with their message, and nothing is saved |
| `render` | Pictures of a graph, a widget (1280x720) and a material |
| `template` | Epic's Third Person template: every graph and the variables round-trip; an Animation Blueprint on its skeleton |
| `installer` | `kismo_setup.py` on a bare project: the preview changes nothing, install backs up and installs, a second install changes nothing, verify builds without saving, restore gives the project back byte for byte |

It prints a table per engine and exits with 1 if anything failed; each step's log is in the work folder. Live mode
(a running editor) is not part of it.

## Limits

- Tested on UE 5.3, 5.7 and 5.8, Win64 only. 5.4 to 5.6 are not built yet; the source has the switches for 5.7, and
  the versions in between may need small changes. Reports and PRs are welcome.
- An editor in another language (e.g. German) names the material output's pins in that language. Kismo takes the
  English names too and exports English names, so material text works across editor languages.
- Editor-only. Nothing of Kismo ends up in a packaged game.
- The MCP server is tested with the official MCP Python SDK client. Live mode uses the engine's own
  `remote_execution.py` and reaches editors on this PC only.
- Replacing a graph replaces **all** of its nodes (a function keeps its entry node). To change only some, patch.
- Members: interfaces, variables (with their details-panel options; arrays, sets and maps), functions, dispatchers,
  components and defaults. Not yet: settings of components inherited from a parent Blueprint.
- Materials: material graphs only, not material functions or material instances.
- The material output's inputs take links, not typed-in values: `set` on them is refused by the material editor
  (connect a constant instead).

## Support Kismo

**Powerful tools should be accessible to everyone.**

Kismo is free, open source, and independently developed. It was built to challenge the limitations of traditional Blueprint workflows and bring programmable, automated, and AI-assisted development to Unreal Engine.

If Kismo saves you development time, simplifies your workflow, or enables new possibilities for your projects, consider supporting its continued development.

Your sponsorship helps fund:

- Expanded Unreal Engine version compatibility
- New Blueprint and asset manipulation capabilities
- Advanced automation and AI integration
- Performance and reliability improvements
- Documentation, examples, and tutorials
- Long-term development and maintenance

Sponsorship is entirely voluntary. Kismo remains free to use, modify, and integrate into personal and commercial projects under the MIT license.

Even if you cannot contribute financially, starring the repository, sharing Kismo, reporting issues, or contributing code helps the project grow.

**Build more. Wire less. Support open source.**

[![Sponsor Kismo](https://img.shields.io/badge/Sponsor-Kismo-EA4AAA?style=for-the-badge&logo=githubsponsors&logoColor=white)](https://github.com/sponsors/crussong)
[![Star this repository](https://img.shields.io/github/stars/crussong/kismo-ue?style=for-the-badge&logo=github&label=Star%20on%20GitHub)](https://github.com/crussong/kismo-ue/)

## License

MIT, see `LICENSE`. Kismo contains no engine code; it calls the engine's editor API.
Unreal and Unreal Engine are trademarks of Epic Games, Inc. Kismo is not affiliated with or endorsed by Epic Games.
