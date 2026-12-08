"""Generate hello_graph.txt: the event graph of BP_KismoHello.

    BeginPlay -> Print "Hello from Kismo" -> set bSaidHello = true
    SayAgain (custom event) -> Branch on bSaidHello -> Print "Hello again"

Then apply it:  python ../../python/kismo_apply.py --config kismo.json
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "python"))
from kismo_nodes import begin_play, branch, chain, custom_event, link, print_string, to_text, var_get, var_set  # noqa: E402

start = begin_play(0, 0)
hello = print_string("Hello from Kismo", 300, 0)
said = var_set("bSaidHello", "bool", 700, 0, value="true")
chain(start, hello, said)

again = custom_event("SayAgain", 0, 400)
check = branch(300, 400)
get_said = var_get("bSaidHello", "bool", 80, 520)
hello_again = print_string("Hello again", 600, 400)
link(again, "then", check, "execute")
link(get_said, "bSaidHello", check, "Condition")
link(check, "then", hello_again, "execute")

out = os.path.join(HERE, "hello_graph.txt")
with open(out, "w", encoding="utf-8", newline="\n") as f:
    f.write(to_text([start, hello, said, again, check, get_said, hello_again]))
print(out)
