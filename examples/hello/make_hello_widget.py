"""Generate the widget example WBP_KismoHello:

    hello_widget.txt  the designer tree: a dark panel with a title, a line of text and a button
    hello_widget_graph.txt  its event graph: Event Construct -> Title.SetText("Hello from Kismo")

The title starts as "(not constructed yet)", so you can see that the graph ran.
Then apply it:  python ../../python/kismo_apply.py --config kismo.json hello_widget hello_widget_graph
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "python"))
import kismo_nodes as kn  # noqa: E402
from kismo_widgets import border, button, center, overlay, pad, rgba, text, to_text, vbox, vslot  # noqa: E402

ASSET = "/Game/KismoExample/WBP_KismoHello"
TEXTBLOCK = "/Script/UMG.TextBlock"

# Designer tree: a full-screen overlay with the panel centered in it
root = overlay(name="Root")
panel = root.add(border(rgba("1b1b1b", 0.92), padding=pad(32, 24, 32, 24), name="Panel"), center())
col = panel.add(vbox(name="Column"))
col.add(text("(not constructed yet)", size=28, typeface="Bold", name="Title", variable=True), vslot())
col.add(text("This widget and its graph were written by a script.", size=14, color="8d8c88"), vslot(top=8))
col.add(button(text("Nice", size=14, typeface="Bold"), name="NiceButton"), vslot(top=20, halign="HAlign_Left"))

# Event graph: Construct -> Title.SetText
construct = kn.event("/Script/UMG.UserWidget", "Construct", 0, 0)
title = kn.var_get("Title", "object", 0, 200, sub_object=kn.OBJ(TEXTBLOCK))
set_text = kn.fn(TEXTBLOCK, "SetText", 350, 0, [("InText", "text", "", "in", "Hello from Kismo", "None")])
kn.link(construct, "then", set_text, "execute")
kn.link(title, "Title", set_text, "self")

for name, content in (("hello_widget.txt", to_text(root, ASSET)),
                      ("hello_widget_graph.txt", kn.to_text([construct, title, set_text]))):
    path = os.path.join(HERE, name)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    print(path)
