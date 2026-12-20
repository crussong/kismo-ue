# Changelog

## 1.1.1 (2026-12-20)

- MCP: every tool now carries all four hints (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`), so
  clients know when to ask first. Two were wrong before: `kismo_export` and `kismo_render` said read-only, but they
  overwrite files of the same name in `out_dir`. `kismo_compile` had none, although it can save. Your client may now
  ask before these three. The test suite checks the hints.

## 1.1.0 (2026-12-09)

- Guided setup. `python/kismo_setup.py` installs Kismo into a project the same way for every user and agent:
  `scan` lists Unreal projects (engine, Kismo version, editor open), `install --dry-run` shows what will change,
  `install` copies every file it changes to `<project>/Saved/KismoBackup/<time>/` first and then installs the
  plugin, enables the three plugins, turns on Remote Execution and registers the MCP server (`--agent claude`,
  `codex`, `cursor`, `vscode`), `verify` builds and compiles the example headless without saving anything, and
  `restore` gives the project back byte for byte. It refuses while the project is open in the editor and when the
  zip is built for another engine (by the engine's build id), keeps the files' line ends, and a second install
  changes nothing. `--json` for agents.
- "Setup steps for agents" rewritten around it: five steps (check, download, preview, install, verify), two
  questions (which project, install now?), and a fixed way to present them: step headings with a progress bar,
  results as a colored list, one question at a time, a finish card with the backup, the next steps and three
  first things to try.
- The test suite has a new test, `installer`, for all of the above (11 tests per engine now).

## 1.0.0 (2026-12-09)

- Test suite: `tests/run_tests.py` runs the round trips of this changelog headless against every installed engine,
  in a fresh project per engine: the example (twice), export → apply → export identical (graphs, widget tree,
  material, node names), members rebuilt elsewhere, variable options on and off, sets, maps and interfaces,
  `--check` saving nothing, wrong input refused with nothing saved, pictures, and Epic's Third Person template with
  an Animation Blueprint. It prints a table per engine and exits with 1 on a failure. Run against 0.6.1, it fails
  where features are missing, so it really checks.
- `kismo_nodes.interface_event(interface, member, x, y)` writes an interface's event for the EventGraph (a
  Blueprint Interface path or a native interface); the README uses it instead of raw node text.
- Passed 30 of 30 on 5.3, 5.7 and 5.8. The plugin binaries are the same as in 0.9.0.

## 0.9.0 (2026-12-09)

- Sets and maps: `set<name>`, `map<name, struct:/Game/S_Item>` for variables, function and dispatcher parameters and
  struct fields, exported the same way. Non-hashable set elements and map keys (text) and nested containers are
  refused with a clear message, like the editor would.
- Interfaces: `"interfaces": [...]` implements Blueprint Interfaces and native ones (their function graphs appear,
  their events go in the EventGraph), `"create": "interface"` makes a Blueprint Interface with `functions`, and
  `.members.json` exports both, so a Blueprint with its interfaces rebuilds elsewhere. New UFUNCTION
  `implement_interface`.
- Tested on 5.3, 5.7 and 5.8: interface + sets + maps built, exported, rebuilt in another folder (members and every
  graph identical), an interface event pasted and wired, wrong types refused.

## 0.8.0 (2026-12-09)

- Variable options, like a variable's Details panel: `category`, `tooltip`, `instance_editable`, `read_only`,
  `expose_on_spawn`, `private`, `replication` (`none`, `replicated`, `repnotify` with its `OnRep_` function),
  `rep_notify` and `replication_condition`. Jobs set them, `.members.json` exports them (only where they differ from
  a new variable), and `set_variable_options` sets them from Python. Options left out stay as they are.
- Tested on 5.3, 5.7 and 5.8: set, export, rebuild in another Blueprint (identical), switch off again, wrong input
  refused before anything changes; checked against the engine's own object dump. The Third Person template's
  variables (categories like "Input|Touch Controls") rebuild identically.

## 0.7.0 (2026-12-09)

- Unreal Engine 5.7: a third prebuilt zip. Tested like 5.8: the example, an Animation Blueprint, the video
  Blueprints, renders, live mode, a Substrate material (round trip identical) and the Third Person template (every
  graph applied back with no changes).
- `kismo_render` without `what` shows a material's graph instead of looking for an EventGraph.
- Node names stay stable: a node the graph keeps (a function's entry, Output Pose) takes back its name from the text
  when a graph is applied, so export, apply, export gives the same names and earlier patches keep working.
- README: a security note on Remote Execution (what it allows, that it stays on this PC by default, when to leave it
  off).

## 0.6.1 (2026-12-09)

- Material output pins whose name the engine extends with the material's state ("Opacity Override" instead of
  Opacity while a Substrate front material is connected) are found under either name, in text and in patches.
- Tested on 5.8 with Substrate (Slab BSDF into Front Material, export, apply, compare: identical) and on the Third
  Person template (every Blueprint graph exported, applied back and exported again: no changes besides the function
  entry's object name).

## 0.6.0 (2026-12-09)

- Unreal Engine 5.8: the plugin builds and runs on 5.8.4 (one zip per engine, `UE5.3` and `UE5.8`). Tested headless
  and live: graphs, widget trees, patches, members, structs, enums, materials, pictures and checks.
- Editors in other languages: the material output's pins have translated names there ("Basisfarbe"), so links to the
  output from text got lost. Kismo now also takes the English names when it applies text and patches, and writes
  English names when it exports, so material text works across editor languages.
- Pictures: widget renders wait for their images' textures to finish compiling and streaming. 5.8 builds textures
  in the background, so a render could show empty images.

## 0.5.2 (2026-12-09)

- Setup in one sentence: the README has "Setup steps for agents", so a user can tell their agent "Install Kismo from
  github.com/crussong/kismo-ue into this project" and it does the download, plugin, `.uproject`, Remote Execution and
  MCP registration.
- `kismo_mcp.py` and `kismo_apply.py` find the project and the engine themselves: the `.uproject` in the current
  folder (or one folder down, or next to the config) and the engine from its `EngineAssociation`, through the Epic
  launcher's install list, the registry or registered source builds. `claude mcp add kismo -- python kismo_mcp.py`
  needs no paths.

## 0.5.1 (2026-12-08)

- Fix: when the editor refused nodes on import (a typo in a function name, or a function Blueprints may not call), a
  graph job reported an error but still counted as compiled, so `--check` said "compiles" and a real run saved the
  incomplete graph. Refused nodes now count as errors: nothing is saved, the check fails, and each missing node names
  the function it calls (`calls Sine on KismetMathLibrary: no such function, or one Blueprints may not call`).

## 0.5.0 (2026-12-08)

- Blueprints from zero: jobs add variables (types as text, with defaults), functions with inputs and outputs (pure
  or not), event dispatchers, components under own, inherited or native parents, component settings and class
  defaults. Job kinds `members`, `struct` and `enum` create and extend structs and enums. Plugin: `AddVariable`,
  `AddFunction`, `AddEventDispatcher`, `AddComponent`, `SetDefault`, `CreateStruct`, `CreateEnum`.
- Check without saving: `--check`, `--check-asset` and `check: true` in the MCP tools run everything, compile, and
  throw it away (reload, or remove new assets). Hints for typical traps after every graph: loose exec inputs,
  unused results, pure nodes read many times (the bytecode bloat trap), stacked nodes, dangling reroutes, empty
  material outputs. `kismo_describe.py --lint` and MCP tool `kismo_check`.
- Materials and Animation Blueprints: export, apply, patch, describe, check and render material graphs, AnimGraphs,
  state machines, states and transitions. Material compiles report shader errors. Patch op `prop` and plugin
  `SetNodeProperty` set node properties such as a parameter's name. Kept nodes (Material Output, Output Pose,
  results, Entry) take over the links of their pasted copy.
- Members export: `--export` and `kismo_export` write `<Asset>.members.json` (parent, variables with defaults,
  functions, dispatchers, components with settings, native component settings, changed class defaults) in the shape
  of a job; `members_file` in a job takes it back. Lossless round trip tested. Plugin: `ExportMembers`.
- Pictures: material graphs with their preview swatches, as in the material editor; vector icons (event, function,
  branch) are no longer white boxes in graph pictures.
- Values for properties, pins and defaults are checked (numbers, bools, enum entries by display name).
- The graph functions of the plugin take any asset (`UObject*`) instead of `UBlueprint*`.

## 0.4.0 (2026-12-08)

- Outlines: `kismo_describe.py` turns graph and widget text into a short outline (about 20 times smaller: node
  names, exec flow, data sources, typed values; widget hierarchy with properties and slots) and diffs two versions
  node by node. MCP tools `kismo_describe` and `kismo_diff`.
- Patching: job kind `patch` and MCP tool `kismo_patch` change part of a graph: add nodes, link and unlink pins,
  remove nodes, set pin values. Pasted nodes get free names and a free spot. A failed patch or compile saves
  nothing and reloads the asset. Plugin: `AddGraphNodes`, `ListGraphNodes`, `LinkPins`, `UnlinkPins`,
  `RemoveGraphNode`, `SetPinDefault`.
- Pictures: `--render` and MCP tool `kismo_render` render widget Blueprints as at runtime and graphs as the graph
  editor shows them, to PNG; the MCP tool returns them as images. Plugin: `RenderWidget`, `RenderGraph`.
- A failed compile in a live editor reloads the saved version, so the editor doesn't keep a broken Blueprint.

## 0.3.0 (2026-12-08)

- MCP server (`python/kismo_mcp.py`, stdio, no dependencies): `kismo_status`, `kismo_list_graphs`, `kismo_export`,
  `kismo_apply`, `kismo_compile`. Tested with the official MCP Python SDK client.
- Live route: with Remote Execution enabled in the open editor, calls run inside it in about a second, and the
  editor shows the changes at once. Otherwise headless as before.
- Driver: new job kind `variables` (add variables only, then compile and save), and `run_jobs`/`run_headless` as
  functions for other tools. A broken job no longer stops the jobs after it.

## 0.2.0 (2026-12-08)

- Export: `ExportGraphNodes` and `ExportWidgetTree` in the plugin, `--export DIR` in the driver, for job assets or
  whole assets with `--asset` (every graph with nodes plus the widget tree). Tested as a lossless round trip on
  the engine's `BP_Sky_Sphere` (122 nodes, two functions) and on the examples.
- Fix: replacing a function graph (also the construction script) kept no entry node, so links to it were lost and
  the function did nothing. The entry node is now kept and the pasted one merged into it.
- Driver: loads engine and plugin content (`/Engine/...`) headless, undoes Git Bash's rewriting of `/Game/...`
  paths, and stops with a clear message when a job's text file is missing.

## 0.1.0 (2026-12-08)

First public version, tested on Unreal Engine 5.3 (Win64).

- Plugin `Kismo` with `ListGraphs`, `ReplaceGraphNodes`, `ReplaceWidgetTree`, `AddOverrideForwarder`,
  `AddMemberVariable`, `AddArrayMemberVariable`, `AddObjectMemberVariable`, `AddStructMemberVariable` and
  `CompileWithLog`.
- `python/kismo_apply.py`: headless driver with a JSON config. It creates assets, adds variables, pastes, compiles,
  reports refused nodes and saves only with 0 errors.
- `python/kismo_nodes.py`: builds node text in Python.
- `python/kismo_widgets.py`: builds UMG widget-tree text in Python.
- `examples/hello`: an actor Blueprint with a graph and variable, and a widget Blueprint with its designer tree and
  a Construct graph, from Python to compiled assets.
