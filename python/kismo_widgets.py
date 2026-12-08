"""kismo_widgets: build UMG widget-tree text in Python.

The UMG designer copies widgets to the clipboard as text. This module writes that text, so a whole widget layout can
live in Python and be applied by kismo_apply.py (job kind "widget") or pasted by hand into the designer.

    from kismo_widgets import *
    root = border(rgba("1b1b1b", 0.9), padding=pad(24, 16, 24, 16))
    col = root.add(vbox())
    col.add(text("Hello", size=28, name="Title", variable=True), vslot())
    open("widget.txt", "w").write(to_text(root, "/Game/UI/WBP_Hello"))

Every widget takes a list of raw properties (as the designer writes them, e.g. 'Visibility=Collapsed'), and every
child a list of slot properties. Copy a widget from the designer and read its text to find a property's spelling.
"""

__all__ = [
    "W", "to_text", "reset_names", "rgba", "pad", "font", "ROBOTO",
    "text", "border", "vbox", "hbox", "overlay", "sized", "button", "spacer",
    "vslot", "hslot", "center",
]

ROBOTO = "/Script/Engine.Font'/Engine/EngineFonts/Roboto.Roboto'"

SLOT_CLASS = {
    "Border": "BorderSlot", "VerticalBox": "VerticalBoxSlot", "HorizontalBox": "HorizontalBoxSlot",
    "Button": "ButtonSlot", "SizeBox": "SizeBoxSlot", "Overlay": "OverlaySlot",
    "WidgetSwitcher": "WidgetSwitcherSlot", "WrapBox": "WrapBoxSlot", "CanvasPanel": "CanvasPanelSlot",
    "ScrollBox": "ScrollBoxSlot",
}


class W:
    """One widget. cls is the UMG class name without path (TextBlock, Border, VerticalBox...)."""
    counters = {}

    def __init__(self, cls, props=None, name=None, variable=False):
        if name is None:
            n = W.counters.get(cls, 0)
            W.counters[cls] = n + 1
            name = "%s_%d" % (cls, n)
        self.cls, self.name, self.props, self.variable = cls, name, list(props or []), variable
        self.children = []  # (W, slot_props)

    def add(self, child, slot=None):
        """Add a child with slot properties; returns the child."""
        if self.cls not in SLOT_CLASS:
            raise ValueError("%s cannot have children" % self.cls)
        self.children.append((child, list(slot or [])))
        return child

    def emit(self, out, tree_path):
        ep = lambda c, n: "ExportPath=\"/Script/UMG.%s'%s.%s'\"" % (c, tree_path, n)
        lines = ['Begin Object Class=/Script/UMG.%s Name="%s" %s' % (self.cls, self.name, ep(self.cls, self.name))]
        slot_cls = SLOT_CLASS.get(self.cls)
        slot_names = ["%s_%d" % (slot_cls, i) for i in range(len(self.children))]
        for sn in slot_names:
            lines += ['   Begin Object Class=/Script/UMG.%s Name="%s" %s' % (slot_cls, sn, ep(slot_cls, self.name + "." + sn)),
                      "   End Object"]
        for (child, slot_props), sn in zip(self.children, slot_names):
            lines.append('   Begin Object Name="%s" %s' % (sn, ep(slot_cls, self.name + "." + sn)))
            lines += ["      " + p for p in slot_props]
            lines.append("      Parent=\"/Script/UMG.%s'%s'\"" % (self.cls, self.name))
            lines.append("      Content=\"/Script/UMG.%s'%s'\"" % (child.cls, child.name))
            lines.append("   End Object")
        for i, sn in enumerate(slot_names):
            lines.append("   Slots(%d)=\"/Script/UMG.%s'%s'\"" % (i, slot_cls, sn))
        lines += ["   " + p for p in self.props]
        lines.append("   bIsVariable=%s" % self.variable)
        if self.children:
            lines.append("   bExpandedInDesigner=True")
        lines.append("End Object")
        out.append("\n".join(lines))
        for child, _ in self.children:
            child.emit(out, tree_path)


def to_text(root, widget_asset):
    """Paste text for the tree under root. widget_asset: e.g. "/Game/UI/WBP_Hello" (used in the export paths)."""
    name = widget_asset.rsplit("/", 1)[1]
    out = []
    root.emit(out, "%s.%s:WidgetTree" % (widget_asset, name))
    return "\n".join(out) + "\n"


def reset_names():
    W.counters.clear()


# ---------------------------------------------------------------------------------------------------------------
# Values
# ---------------------------------------------------------------------------------------------------------------
def rgba(hex_rgb, a=1.0):
    """sRGB hex ("e8e6e1") -> the linear color text UMG stores."""
    def c(v):
        v /= 255.0
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    h = hex_rgb.lstrip("#")
    r, g, b = (c(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    return "(R=%.6f,G=%.6f,B=%.6f,A=%.6f)" % (r, g, b, a)


def pad(left=0, top=0, right=0, bottom=0):
    return "(Left=%.6f,Top=%.6f,Right=%.6f,Bottom=%.6f)" % (left, top, right, bottom)


def font(size, typeface="Regular", font_object=ROBOTO, spacing=0):
    return 'Font=(FontObject="%s",TypefaceFontName="%s",Size=%d,LetterSpacing=%d)' % (font_object, typeface, size, spacing)


# ---------------------------------------------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------------------------------------------
def text(s, size=14, typeface="Regular", color="e8e6e1", name=None, variable=False, align=None, font_object=ROBOTO):
    props = ['Text=INVTEXT("%s")' % s, font(size, typeface, font_object), "ColorAndOpacity=(SpecifiedColor=%s)" % rgba(color)]
    if align:
        props.append("Justification=" + align)  # Center, Right
    return W("TextBlock", props, name, variable)


def border(color, padding=None, name=None, variable=False, hit_test=False):
    props = ["BrushColor=" + color, "Padding=" + (padding or pad())]
    if not hit_test:
        props.append("Visibility=SelfHitTestInvisible")
    return W("Border", props, name, variable)


def vbox(name=None, variable=False):
    return W("VerticalBox", [], name, variable)


def hbox(name=None, variable=False):
    return W("HorizontalBox", [], name, variable)


def overlay(name=None, variable=False):
    return W("Overlay", [], name, variable)


def spacer(w=0, h=0):
    return W("Spacer", ["Size=(X=%.6f,Y=%.6f)" % (w, h)])


def sized(child, w=None, h=None, name=None):
    props = []
    if w is not None:
        props += ["WidthOverride=%.6f" % w, "bOverride_WidthOverride=True"]
    if h is not None:
        props += ["HeightOverride=%.6f" % h, "bOverride_HeightOverride=True"]
    sb = W("SizeBox", props, name)
    sb.add(child, ["HorizontalAlignment=HAlign_Fill", "VerticalAlignment=VAlign_Fill"])
    return sb


def button(child, color="2c2b2a", name=None, variable=True, padding=pad(16, 8, 16, 8)):
    """A button around child. Variable by default, so the graph can bind its events."""
    b = W("Button", ["BackgroundColor=" + rgba(color)], name, variable)
    b.add(child, ["Padding=" + padding, "HorizontalAlignment=HAlign_Center", "VerticalAlignment=VAlign_Center"])
    return b


# Slot properties
def vslot(top=0, fill=False, halign="HAlign_Fill"):
    s = ["Padding=" + pad(0, top, 0, 0), "HorizontalAlignment=" + halign, "VerticalAlignment=VAlign_Center"]
    if fill:
        s.append("Size=(SizeRule=Fill)")
    return s


def hslot(left=0, fill=False, valign="VAlign_Center"):
    s = ["Padding=" + pad(left, 0, 0, 0), "HorizontalAlignment=HAlign_Fill", "VerticalAlignment=" + valign]
    if fill:
        s.append("Size=(SizeRule=Fill)")
    return s


def center():
    return ["HorizontalAlignment=HAlign_Center", "VerticalAlignment=VAlign_Center"]
