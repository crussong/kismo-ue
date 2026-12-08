# Changelog

## 0.4.0 (unreleased)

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
