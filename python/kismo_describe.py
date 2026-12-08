"""kismo_describe: read Blueprint copy/paste text as a short outline, and diff two versions. No editor needed.

    python kismo_describe.py BP_Menu.EventGraph.txt              # outline of a graph or a widget tree
    python kismo_describe.py --diff old.txt new.txt               # what changed, node by node
    python kismo_describe.py --lint BP_Menu.EventGraph.txt        # typical traps only

A graph outline lists every node by its name (the names patch jobs use), in execution order: events first, then
what they call, each data node right before the node that reads it. For every node it shows the exec wires going
out (then -> Node), where each input comes from (InString <- Node.ReturnValue) and every value typed into a pin
that differs from the default. A 200 KB export typically becomes a few KB.

A widget-tree outline shows the hierarchy with each widget's type, name, changed properties and slot settings.

A .members.json (written by kismo_apply --export) becomes a list of variables, functions, dispatchers, components and
changed class defaults.
"""
import argparse
import difflib
import json
import re
import sys

LONG = 160  # values longer than this are cut


# ---------------------------------------------------------------------------------------------------------------
# Parsing the clipboard text
# ---------------------------------------------------------------------------------------------------------------
def split_top(s, sep=","):
    """Split at sep outside quotes and brackets."""
    out, cur, depth, quote = [], [], 0, False
    i = 0
    while i < len(s):
        c = s[i]
        if quote:
            cur.append(c)
            if c == "\\" and i + 1 < len(s):
                cur.append(s[i + 1])
                i += 1
            elif c == '"':
                quote = False
        elif c == '"':
            quote = True
            cur.append(c)
        elif c in "([{":
            depth += 1
            cur.append(c)
        elif c in ")]}":
            depth -= 1
            cur.append(c)
        elif c == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    if cur:
        out.append("".join(cur))
    return out


def kv(s):
    """'A=1,B="x",C=(..)' -> dict (first '=' splits)."""
    d = {}
    for part in split_top(s):
        if "=" in part:
            k, v = part.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def unquote(v):
    if v and len(v) >= 2 and v[0] == '"' and v[-1] == '"':
        return v[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return v


def parse_objects(text):
    """Top-level 'Begin Object' blocks -> list of {cls, name, props (list of (key, value)), pins, children}."""
    objs, stack = [], []
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("Begin Object"):
            m_cls = re.search(r"Class=(\S+)", line)
            m_name = re.search(r'Name="([^"]+)"', line)
            obj = {"cls": m_cls.group(1) if m_cls else "", "name": m_name.group(1) if m_name else "",
                   "props": [], "pins": [], "children": []}
            (stack[-1]["children"] if stack else objs).append(obj)
            stack.append(obj)
        elif line.startswith("End Object"):
            if stack:
                stack.pop()
        elif stack:
            if line.startswith("CustomProperties Pin "):
                body = line[len("CustomProperties Pin "):].strip()
                if body.startswith("(") and body.endswith(")"):
                    body = body[1:-1]
                stack[-1]["pins"].append(kv(body))
            elif "=" in line:
                k, v = line.split("=", 1)
                stack[-1]["props"].append((k.strip(), v.strip()))
    return objs


def short_class(path):
    """/Script/Engine.KismetSystemLibrary or "/Script/CoreUObject.Class'/Script/UMG.UserWidget'" -> KismetSystemLibrary."""
    if not path:
        return ""
    m = re.search(r"'([^']+)'", path)
    if m:
        path = m.group(1)
    path = unquote(path).rstrip("'\"")
    return re.split(r"[./:]", path)[-1]


def member(ref):
    """(MemberParent=...,MemberName="X",bSelfContext=True) -> (name, parent short or '')"""
    if not ref:
        return "", ""
    d = kv(ref.strip()[1:-1]) if ref.strip().startswith("(") else {}
    return unquote(d.get("MemberName", "")), ("" if d.get("bSelfContext") == "True" else short_class(d.get("MemberParent", "")))


def cut(v):
    v = v.replace("\n", "\\n")
    return v if len(v) <= LONG else v[:LONG] + "...(%d chars)" % len(v)


def text_value(v):
    """NSLOCTEXT("ns", "key", "Hello") / INVTEXT("Hello") / LOCGEN... -> "Hello"."""
    strings = re.findall(r'"((?:[^"\\]|\\.)*)"', v)
    return strings[-1] if strings else v


# ---------------------------------------------------------------------------------------------------------------
# Graph outline
# ---------------------------------------------------------------------------------------------------------------
MATERIAL_NOISE = {"Material", "Function", "GraphNode", "MaterialExpressionGuid", "MaterialExpressionEditorX",
                  "MaterialExpressionEditorY", "ExpressionGUID", "Outputs", "bCollapsed", "Desc", "SubgraphExpression",
                  "bRealtimePreview", "bNeedToUpdatePreview", "bShowOutputNameOnPin", "bHidePreviewWindow"}


def expression(o):
    """The material expression inside a material graph node's block, or None. The text declares it once with its
    class and then fills it in a second block of the same name, so both are merged."""
    for child in o["children"]:
        if "MaterialExpression" in child["cls"]:
            props = [kv_ for c in o["children"] if c["name"] == child["name"] for kv_ in c["props"]]
            return {"cls": child["cls"], "name": child["name"], "props": props}
    return None


def node_title(o):
    cls = o["cls"].rsplit(".", 1)[-1]
    p = dict(o["props"])
    kind = cls.replace("K2Node_", "")
    if cls == "MaterialGraphNode_Root":
        return "Material Output"
    if cls.startswith("MaterialGraphNode"):
        e = expression(o)
        if e:
            name = e["cls"].rsplit(".", 1)[-1].replace("MaterialExpression", "")
            ep = dict(e["props"])
            param = ep.get("ParameterName")
            return "%s%s" % (name, " %s" % unquote(param) if param else "")
        return kind
    graph = lambda key: short_class(p.get(key, "")) or "?"
    if cls == "AnimGraphNode_StateMachine":
        return "State Machine %s" % graph("EditorStateMachineGraph")
    if cls.startswith("AnimGraphNode_"):
        return {"Root": "Output Pose", "StateResult": "State Result", "TransitionResult": "Transition Result"}.get(
            cls[len("AnimGraphNode_"):], "Anim " + cls[len("AnimGraphNode_"):])
    if cls == "AnimStateEntryNode":
        return "Entry"
    if cls == "AnimStateNode":
        return "State %s" % graph("BoundGraph")
    if cls == "AnimStateConduitNode":
        return "Conduit %s" % graph("BoundGraph")
    if cls == "AnimStateTransitionNode":
        return "Transition"
    if cls == "EdGraphNode_Comment":
        return 'Comment "%s"' % cut(unquote(p.get("NodeComment", "")))
    if cls == "K2Node_CustomEvent":
        return "Custom Event %s" % unquote(p.get("CustomFunctionName", "?"))
    if cls == "K2Node_ComponentBoundEvent":
        return "Event %s of %s" % (unquote(p.get("DelegatePropertyName", "?")), unquote(p.get("ComponentPropertyName", "?")))
    if "EventReference" in p:
        name, _ = member(p["EventReference"])
        return "Event %s" % name
    if cls in ("K2Node_FunctionEntry", "K2Node_FunctionResult"):
        name, _ = member(p.get("FunctionReference", ""))
        return ("Entry %s" if cls == "K2Node_FunctionEntry" else "Return %s") % name
    if "FunctionReference" in p:
        name, parent = member(p["FunctionReference"])
        return "%s %s%s" % ("Call" if kind == "CallFunction" else kind, name, " [%s]" % parent if parent else "")
    if "VariableReference" in p:
        name, parent = member(p["VariableReference"])
        verb = {"K2Node_VariableGet": "Get", "K2Node_VariableSet": "Set"}.get(cls, kind)
        return "%s %s%s" % (verb, name, " [%s]" % parent if parent else "")
    if cls == "K2Node_MacroInstance":
        m = re.search(r":([A-Za-z0-9_]+)'", p.get("MacroGraphReference", ""))
        return "Macro %s" % (m.group(1) if m else "?")
    if cls == "K2Node_DynamicCast":
        return "Cast to %s" % short_class(p.get("TargetType", ""))
    if cls == "K2Node_IfThenElse":
        return "Branch"
    if cls == "K2Node_ExecutionSequence":
        return "Sequence"
    if cls == "K2Node_Knot":
        return "Reroute"
    if cls == "K2Node_Self":
        return "Self"
    for key in ("StructType", "Enum", "TargetType", "ProxyFactoryFunctionName", "TimelineName", "InputKey",
                "InputActionName", "DelegateReference"):
        if key in p:
            val = member(p[key])[0] if p[key].startswith("(") else (short_class(p[key]) or unquote(p[key]))
            return "%s %s" % (kind, val)
    return kind


def pin_value(pin):
    if "DefaultObject" in pin and pin["DefaultObject"] not in ("None", '""'):
        return short_class(pin["DefaultObject"]) or pin["DefaultObject"]
    if "DefaultTextValue" in pin:
        t = text_value(pin["DefaultTextValue"])
        return '"%s"' % cut(t) if t else None
    if "DefaultValue" in pin:
        v = unquote(pin["DefaultValue"])
        auto = unquote(pin.get("AutogeneratedDefaultValue", ""))
        if v == "" or v == auto:
            return None
        if pin.get("PinType.PinCategory") in ('"string"', '"name"'):
            return '"%s"' % cut(v)
        return cut(v)
    return None


def outline_graph(objs, title=None):
    nodes = {o["name"]: o for o in objs}
    pin_owner = {}
    for o in objs:
        for pin in o["pins"]:
            if "PinId" in pin:
                pin_owner[(o["name"], pin["PinId"])] = unquote(pin.get("PinName", "?"))

    def links(pin):
        lt = pin.get("LinkedTo", "")
        if not lt.startswith("("):
            return []
        out = []
        for ref in split_top(lt[1:-1]):
            ref = ref.strip()
            if " " in ref:
                n, pid = ref.split(" ", 1)
                out.append((n, pin_owner.get((n, pid.strip()), "?")))
        return out

    def is_exec(pin):
        return pin.get("PinType.PinCategory") == '"exec"'

    def is_out(pin):
        return pin.get("Direction") == '"EGPD_Output"'

    def has_exec(o):
        return any(is_exec(p) for p in o["pins"])

    order, seen = [], set()

    def visit(name):
        if name in seen or name not in nodes:
            return
        seen.add(name)
        o = nodes[name]
        for pin in o["pins"]:  # data providers first, so the outline reads top to bottom
            if not is_out(pin) and not is_exec(pin):
                for n, _ in links(pin):
                    if n in nodes and not has_exec(nodes[n]):
                        visit(n)
        order.append(name)
        for pin in o["pins"]:
            if is_out(pin) and is_exec(pin):
                for n, _ in links(pin):
                    visit(n)

    def pos(o):
        p = dict(o["props"])
        return int(p.get("NodePosY", 0) or 0), int(p.get("NodePosX", 0) or 0)

    roots = [o for o in objs if has_exec(o) and not any(is_exec(p) and not is_out(p) and links(p) for p in o["pins"])]
    for o in sorted(roots, key=pos):
        visit(o["name"])
    for o in sorted(objs, key=pos):  # whatever no event reaches: loose nodes, comments
        visit(o["name"])

    lines = ["# %s (%d nodes)" % (title or "graph", len(objs))]
    for name in order:
        o = nodes[name]
        head = "%s: %s" % (name, node_title(o))
        comment = dict(o["props"]).get("NodeComment")
        if comment and not o["cls"].endswith("EdGraphNode_Comment"):
            head += '   // %s' % cut(unquote(comment))
        lines.append(head)
        e = expression(o) if o["cls"].rsplit(".", 1)[-1].startswith("MaterialGraphNode") else None
        if e:  # a material node's values live on its expression, not on pins
            on_pins = {unquote(p.get("PinName", "")).replace(" ", "") for p in o["pins"]}
            for k, v in e["props"]:
                if k not in MATERIAL_NOISE and not k.startswith("Outputs(") and k != "ParameterName" and k not in on_pins:
                    lines.append("  %s = %s" % (k, cut(unquote(v))))
        for pin in o["pins"]:
            if pin.get("bHidden") == "True" or pin.get("bOrphanedPin") == "True":
                continue
            pname = unquote(pin.get("PinName", "?"))
            src = links(pin)
            if is_out(pin):
                if is_exec(pin) and src:
                    lines.append("  %s -> %s" % (pname, ", ".join(n for n, _ in src)))
            elif not is_exec(pin):
                if src:
                    lines.append("  %s <- %s" % (pname, ", ".join("%s.%s" % s for s in src)))
                else:
                    v = pin_value(pin)
                    if v is not None:
                        lines.append("  %s = %s" % (pname, v))
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------
# Widget-tree outline
# ---------------------------------------------------------------------------------------------------------------
NOISE = {"bExpandedInDesigner", "Slot", "DisplayLabel", "bIsVariable", "Parent", "Content"}


def outline_widgets(objs, title=None):
    objs = [o for o in objs if not o["cls"].endswith("WidgetSlotPair")]
    widgets = {o["name"]: o for o in objs}
    slots, children, contents = {}, {}, set()
    for o in objs:
        for child in o["children"]:  # slot objects live inside their panel's block
            p = dict(child["props"])
            if "Content" in p:
                c = re.search(r"'([^']+)'", p["Content"])
                if c:
                    slots[c.group(1)] = child
                    children.setdefault(o["name"], []).append(c.group(1))
                    contents.add(c.group(1))
        for k, v in o["props"]:  # keep the order the Slots(i) list gives
            if k.startswith("Slots("):
                pass
    roots = [n for n in widgets if n not in contents]
    lines = ["# %s (%d widgets)" % (title or "widget tree", len(widgets))]

    def props_of(o, skip_slots=True):
        out = []
        for k, v in o["props"]:
            if k in NOISE or k.startswith("Slots(") or (k == "Text" and False):
                continue
            if k == "Text":
                v = '"%s"' % text_value(v)
            out.append("%s=%s" % (k, cut(v)))
        return out

    def walk(name, depth):
        o = widgets.get(name)
        if not o:
            lines.append("%s%s (missing)" % ("  " * depth, name))
            return
        p = dict(o["props"])
        head = "%s%s %s" % ("  " * depth, o["cls"].rsplit(".", 1)[-1], name)
        if p.get("bIsVariable") == "True":
            head += " (variable)"
        lines.append(head)
        props = props_of(o)
        if props:
            lines.append("%s  | %s" % ("  " * depth, ", ".join(props)))
        if name in slots:
            sp = [x for x in props_of(slots[name])]
            if sp:
                lines.append("%s  | slot: %s" % ("  " * depth, ", ".join(sp)))
        for c in children.get(name, []):
            walk(c, depth + 1)

    for r in roots:
        walk(r, 0)
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------------------
# Lint: typical traps, read from the text alone
# ---------------------------------------------------------------------------------------------------------------
CHEAP = {"K2Node_VariableGet", "K2Node_Self", "K2Node_Knot", "K2Node_Literal", "K2Node_GetSubsystem"}
LOOP_MACROS = ("ForEachLoop", "ForEachLoopWithBreak", "ReverseForEachLoop")


def lint(text, title=None):
    """Hints about a graph: nodes that never run, results nobody uses, pure nodes evaluated again for every node that
    reads them (and on every loop step), dangling reroutes, nodes on top of each other, an unwired material output.
    Returns a list of lines, empty when nothing stands out."""
    objs = parse_objects(text)
    if not objs or any("/Script/UMG." in o["cls"] for o in objs):
        return []
    nodes = {o["name"]: o for o in objs}
    cls = {o["name"]: o["cls"].rsplit(".", 1)[-1] for o in objs}
    material = any(c.startswith("MaterialGraphNode") for c in cls.values())

    def links(pin):
        lt = pin.get("LinkedTo", "")
        if not lt.startswith("("):
            return []
        return [r.strip().split(" ", 1)[0] for r in split_top(lt[1:-1]) if " " in r.strip()]

    def visible(o):
        return [p for p in o["pins"] if p.get("bHidden") != "True" and p.get("bOrphanedPin") != "True"]

    def is_exec(p):
        return p.get("PinType.PinCategory") == '"exec"'

    def is_out(p):
        return p.get("Direction") == '"EGPD_Output"'

    def has_exec(name):
        return any(is_exec(p) for p in nodes[name]["pins"])

    def label(name):
        return "%s (%s)" % (name, node_title(nodes[name]))

    comment = lambda n: cls[n].endswith("Comment")
    hints = []

    for n, o in nodes.items():
        if comment(n):
            continue
        pins = visible(o)
        c = cls[n]
        if c == "K2Node_Knot":
            ins = [p for p in pins if not is_out(p)]
            outs = [p for p in pins if is_out(p)]
            if (ins and not any(links(p) for p in ins)) or (outs and not any(links(p) for p in outs)):
                hints.append("%s: reroute with a loose end" % n)
            continue
        if c.endswith("_Root") or (c.startswith("AnimGraphNode") and c.endswith("Result")) or c.startswith("AnimState"):
            continue  # results, and state machine nodes (a state without a way out is normal)
        exec_in = [p for p in pins if is_exec(p) and not is_out(p)]
        if exec_in and not any(links(p) for p in exec_in):
            hints.append("%s: exec input not wired, so it never runs" % label(n))
            continue
        if material:
            outs = [p for p in pins if is_out(p)]
            if outs and not any(links(p) for p in outs):
                hints.append("%s: output not connected, so it does nothing" % label(n))
            continue
        if not has_exec(n) and c not in ("K2Node_FunctionEntry", "K2Node_Tunnel"):
            outs = [p for p in pins if is_out(p)]
            if outs and not any(links(p) for p in outs):
                hints.append("%s: result not used" % label(n))

    if material:
        roots = [n for n in nodes if cls[n] == "MaterialGraphNode_Root"]
        if roots and not any(links(p) for p in nodes[roots[0]]["pins"]):
            hints.append("nothing is connected to the material output")
    else:
        # The pure-node trap: a pure node runs again for every node with an exec pin that reads it (directly or through
        # other pure nodes), and its literal inputs are written into the bytecode once per reader. A ForEachLoop reads its
        # Array on every step.
        literal = {}
        for n, o in nodes.items():
            size = 0
            for p in o["pins"]:
                if not is_out(p) and not links(p):
                    size += len(unquote(p.get("DefaultValue", ""))) + len(p.get("DefaultTextValue", ""))
            literal[n] = size
        readers, in_loop = {}, set()

        def upstream(name, pins, acc):
            for p in pins:
                if is_out(p) or is_exec(p):
                    continue
                for src in links(p):
                    if src in nodes and not has_exec(src) and src not in acc:
                        acc.add(src)
                        upstream(src, nodes[src]["pins"], acc)
            return acc

        for n, o in nodes.items():
            if not has_exec(n):
                continue
            for src in upstream(n, o["pins"], set()):
                readers.setdefault(src, set()).add(n)
            if cls[n] == "K2Node_MacroInstance" and node_title(o).split(" ", 1)[-1] in LOOP_MACROS:
                arr = [p for p in o["pins"] if unquote(p.get("PinName", "")) == "Array"]
                in_loop |= upstream(n, arr, set())
        total = 0
        for src, rs in sorted(readers.items()):
            if cls[src] in CHEAP:
                continue
            chain = literal[src] + sum(literal[x] for x in upstream(src, nodes[src]["pins"], set()))
            total += (len(rs) - 1) * chain
            if len(rs) >= 3 or (len(rs) >= 2 and chain >= 1000):
                size = (", and %s of literal data is copied into the bytecode each time" % kb(chain)) if chain >= 1000 else ""
                hints.append("%s: pure, so it runs again for each of the %d nodes that read it%s; store it in a local "
                             "variable once" % (label(src), len(rs), size))
        for src in sorted(in_loop):
            if cls[src] not in CHEAP:
                hints.append("%s: pure and feeds a ForEachLoop's Array, so it runs again on every loop step; store the "
                             "array in a variable before the loop" % label(src))
        if total >= 100000:
            hints.append("pure nodes repeat about %s of literal data in the compiled bytecode" % kb(total))

    pos = []
    for n, o in nodes.items():
        if comment(n):
            continue
        p = dict(o["props"])
        pos.append((int(p.get("NodePosX", 0) or 0), int(p.get("NodePosY", 0) or 0), n))
    pos.sort()
    for i, (x, y, n) in enumerate(pos):
        for x2, y2, n2 in pos[i + 1:]:
            if x2 - x > 10:
                break
            if abs(y2 - y) <= 10:
                hints.append("%s and %s lie on top of each other" % (n, n2))
    return hints


def kb(n):
    return "%.1f KB" % (n / 1024.0) if n < 1024 * 1024 else "%.1f MB" % (n / 1024.0 / 1024.0)


# ---------------------------------------------------------------------------------------------------------------
def describe_members(data, title=None):
    """A Blueprint's members (the JSON of KismoLibrary.export_members) as an outline."""
    params = lambda ps: ", ".join(p.replace(":", " ", 1) for p in ps or [])
    out = ["# %s (members of %s, parent %s)" % (title or "members", data.get("asset", "?"), data.get("create", "?"))]
    for v in data.get("variables") or []:
        out.append("variable %s: %s%s" % (v["name"], v["type"], " = " + cut(v["default"]) if "default" in v else ""))
    for f in data.get("functions") or []:
        out.append("function %s: (%s) -> (%s)%s" % (f["name"], params(f.get("inputs")), params(f.get("outputs")),
                                                    " pure" if f.get("pure") else ""))
    for d in data.get("dispatchers") or []:
        out.append("dispatcher %s: (%s)" % (d["name"], params(d.get("params"))))
    for c in data.get("components") or []:
        if c.get("class"):
            out.append("component %s: %s%s" % (c["name"], c["class"].rsplit(".", 1)[-1],
                                                " under " + c["parent"] if c.get("parent") else ""))
        else:
            out.append("component %s: (of the parent class)" % c["name"])
        for k, v in (c.get("set") or {}).items():
            out.append("  %s = %s" % (k, cut(v)))
    for k, v in (data.get("defaults") or {}).items():
        out.append("default %s: %s" % (k, cut(v)))
    if len(out) == 1:
        out.append("(no members)")
    return "\n".join(out)


def describe(text, title=None):
    if text.lstrip().startswith("{"):
        try:
            return describe_members(json.loads(text), title)
        except ValueError:
            pass
    objs = parse_objects(text)
    if not objs:
        return "# %s: no objects in the text" % (title or "text")
    if any("/Script/UMG." in o["cls"] for o in objs):
        return outline_widgets(objs, title)
    return outline_graph(objs, title)


def blocks(outline):
    """Outline lines -> ordered {block key: [lines]}: one block per node (or widget), keyed by its name."""
    out, key = {}, None
    for line in outline.splitlines()[1:]:
        if not line.startswith(" "):
            key = line.split(":", 1)[0] if ":" in line else line.strip()
            out[key] = [line]
        elif key is not None:
            out[key].append(line)
    return out


def diff(old_text, new_text, old_label="old", new_label="new"):
    """Node by node: '+' new nodes, '-' removed nodes, '~' changed nodes with their changed lines."""
    a_out, b_out = describe(old_text, old_label), describe(new_text, new_label)
    if any(o["cls"].startswith("/Script/UMG.") for o in parse_objects(new_text)):
        # widget trees: the hierarchy is the content, so a plain line diff reads best
        lines = list(difflib.unified_diff(a_out.splitlines()[1:], b_out.splitlines()[1:], old_label, new_label,
                                          n=1, lineterm=""))
        return "\n".join([a_out.splitlines()[0], b_out.splitlines()[0]] + (lines or ["(no differences)"]))
    a, b = blocks(a_out), blocks(b_out)
    out = [a_out.splitlines()[0], b_out.splitlines()[0]]
    for k in b:
        if k not in a:
            out.append("+ " + b[k][0])
            out.extend("+ " + l for l in b[k][1:])
    for k in a:
        if k not in b:
            out.append("- " + a[k][0])
    for k in b:
        if k in a and a[k] != b[k]:
            out.append("~ " + b[k][0])
            old_set, new_set = set(a[k][1:]), set(b[k][1:])
            out.extend("  - " + l.strip() for l in a[k][1:] if l not in new_set)
            out.extend("  + " + l.strip() for l in b[k][1:] if l not in old_set)
            if a[k][0] != b[k][0]:
                out.append("  (was: %s)" % a[k][0])
    if len(out) == 2:
        out.append("(no differences)")
    return "\n".join(out)


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Outline Blueprint copy/paste text, or diff two versions.")
    ap.add_argument("files", nargs="+", help="one or more text files, or two with --diff")
    ap.add_argument("--diff", action="store_true", help="show what changed from the first file to the second")
    ap.add_argument("--lint", action="store_true", help="only list typical traps (loose exec pins, unused nodes, "
                                                         "pure nodes evaluated many times, ...)")
    args = ap.parse_args()
    read = lambda f: open(f, encoding="utf-8").read()
    if args.lint:
        for f in args.files:
            hints = lint(read(f))
            print("# %s: %s" % (f, "%d hints" % len(hints) if hints else "nothing stands out"))
            for h in hints:
                print("  " + h)
        return
    if args.diff:
        if len(args.files) != 2:
            sys.exit("--diff takes two files")
        print(diff(read(args.files[0]), read(args.files[1]), args.files[0], args.files[1]))
    else:
        print("\n\n".join(describe(read(f), f) for f in args.files))


if __name__ == "__main__":
    main()
