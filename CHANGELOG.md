# Changelog

## 0.2.0 (unreleased)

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
