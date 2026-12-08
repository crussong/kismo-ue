# Changelog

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
