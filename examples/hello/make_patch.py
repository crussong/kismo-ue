"""Generate new_print.txt: one Print String node named NewPrint, for the patch job insert_print.

The patch pastes it into BP_KismoHello's event graph and wires it in between the first Print String and the Set:

    python make_patch.py
    python ../../python/kismo_apply.py --config kismo.json insert_print

Run it on a fresh BP_KismoHello (job hello first): a second run would paste a second NewPrint (as NewPrint_k1).
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "python"))
from kismo_nodes import print_string, to_text  # noqa: E402

node = print_string("Inserted by a patch", 0, 0)
node.name = "NewPrint"  # the name the patch's ops use

out = os.path.join(HERE, "new_print.txt")
with open(out, "w", encoding="utf-8", newline="\n") as f:
    f.write(to_text([node]))
print(out)
