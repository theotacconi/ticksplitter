"""Netlists cut at their state, for a combinational equivalence (lec.sh).

    python3 cut.py [--by-net [--names <netlist>] [--pairs <file>]] <netlist> > <cut netlist>

Every flop, line latch and SRAM macro (CUT) becomes top-level ports named after its instance,
which placement and routing keep: an input `cut$<instance>$<pin>` for each output pin, an output
`pins$<instance>$<pin>` for each input pin. Two netlists of one design, cut this way, have the same
ports, and what is left between them is combinational.

--by-net names a flop after the net its Q drives instead: to cut the RTL, whose flops have no
instance names, against the synthesis netlist, which keeps the RTL's register names. With
--names <netlist>, of the net's aliases (`assign` of plain names) it takes the one that names a
flop of that netlist; --pairs <file> adds pairs no rule finds (`rtl synth` a line).

    python3 cut.py --align <cut netlist> <cut netlist>

makes two cut netlists' ports the same: a cut input on one side only is added, unused, to the
other (if the outputs depend on it the proof fails), a cut's input pins on one side only are
dropped (that flop exists on one side only, and is judged by its effect).

    python3 cut.py --miter <cut netlist> > <miter>
    python3 cut.py --unproven <cut netlist> <aiger>

The miter of modules gold and gate with the cut netlist's ports: output bit k of `diff` is 1 when
the two differ on output port k. --unproven names the ports whose bit is not the constant 0 in a
swept miter (ABC's fraig, written as AIGER), and counts them on stderr.
"""
import re
import sys

CUT = ("sg13cmos5l_dfrbpq_1", "sg13cmos5l_dlhrq_1", "sg13cmos5l_dllrq_1",
       "RM_IHPSG13_1P_256x16_c2_bm_bist")
OUT = {"Q", "A_DOUT"}
WIDTH = {"A_ADDR": 8, "A_BIST_ADDR": 8, "A_DIN": 16, "A_DOUT": 16, "A_BM": 16,
         "A_BIST_DIN": 16, "A_BIST_BM": 16}
NAME = r"(?:\\\S+|[A-Za-z_][\w$]*)"
CELL = re.compile(r"^\s*(" + "|".join(CUT) + r")\s+(" + NAME + r")\s*\((.*?)\);\s*$", re.S | re.M)
FLOP = re.compile(r"^\s*sg13cmos5l_dfrbpq_1\s+\S+\s*\((.*?)\);", re.S | re.M)
PIN = re.compile(r"\.(\w+)\s*\(\s*((?:\{[^}]*\})|[^()]*?)\s*\)", re.S)
PIN_Q = re.compile(r"\.Q\(\s*(" + NAME + r")\s*\)")
ASSIGN = re.compile(r"^\s*assign\s+(\{[^}]*\}|" + NAME + r")\s*=\s*(\{[^}]*\}|" + NAME + r")\s*;", re.M)
PORT = re.compile(r"^\s*(input|output)\s+(?:\[(\d+):0\]\s*)?(" + NAME + r")\s*;", re.M)


def bits(x: str) -> list:
    """The bits of a concatenation of single-bit names and constants (None for a constant bit)."""
    out = []
    for t in re.findall(r"\d+'[bdh][0-9a-fA-FxXzZ]+|" + NAME, x.strip("{}")):
        out += [None] * int(t.split("'")[0]) if "'" in t else [t.lstrip("\\")]
    return out


def aliases(text: str) -> dict:
    """Each net name to a representative of the names `assign` makes equal to it."""
    parent = {}

    def find(a: str) -> str:
        while parent.get(a, a) != a:
            a = parent[a]
        return a

    for lhs, rhs in ASSIGN.findall(text):
        left, right = bits(lhs), bits(rhs)
        if len(left) == len(right):
            for a, b in zip(left, right):
                if a and b:
                    parent[find(a)] = find(b)
    return {a: find(a) for a in set(parent) | set(parent.values())}


def ports(text: str) -> list:
    """(direction, width, name) of each port, in order."""
    return [(m.group(1), int(m.group(2) or 0) + 1, m.group(3)) for m in PORT.finditer(text)]


def esc(name: str) -> str:
    return name + " " if name.startswith("\\") else name


def cut(text: str, rename: dict, by_net: bool) -> str:
    names, decls = [], []

    def one(m: re.Match) -> str:
        inst = m.group(2).lstrip("\\")
        if by_net and m.group(1) == CUT[0]:
            inst = PIN_Q.search(m.group(3)).group(1).lstrip("\\")
            inst = rename.get(inst, inst)
        body = []
        for pin, net in PIN.findall(m.group(3)):
            w = WIDTH.get(pin, 1)
            name = ("\\cut$" if pin in OUT else "\\pins$") + f"{inst}${pin} "
            names.append(name)
            decls.append(f" {'input' if pin in OUT else 'output'} {f'[{w - 1}:0] ' if w > 1 else ''}{name};")
            body.append(f" assign {net} = {name};" if pin in OUT else f" assign {name} = {net} ;")
        return "\n".join(body) + "\n"

    text, n = CELL.subn(one, text)
    head = re.search(r"module\s+\S+\s*\(", text)
    text = text[:head.end()] + "".join(p + ",\n    " for p in names) + text[head.end():]
    print(f"{n} cells cut, {len(names)} ports", file=sys.stderr)
    return text.replace("endmodule", "\n".join(decls) + "\nendmodule", 1)


def align(a: str, b: str) -> None:
    texts = [open(p).read() for p in (a, b)]
    sides = [{n: (d, w) for d, w, n in ports(t)} for t in texts]
    for i, (mine, theirs) in enumerate(zip(sides, sides[::-1])):
        t = texts[i]
        for name in mine.keys() - theirs.keys():
            if mine[name][0] == "output":              # this side's pins only: drop them
                e = re.escape(name)
                t = re.sub(r"^\s*output\s+(\[\d+:0\]\s*)?" + e + r"\s*;\n", "", t, flags=re.M)
                t = re.sub(r"^\s*assign\s+" + e + r"\s*=.*\n", "", t, flags=re.M)
                t = re.sub(r"^\s*" + e + r"\s*,\n", "", t, count=1, flags=re.M)
        for name in theirs.keys() - mine.keys():
            d, w = theirs[name]
            if d == "input":                           # the other side's cut: an unused input
                head = re.search(r"module\s+\S+\s*\(", t)
                t = t[:head.end()] + esc(name) + ",\n    " + t[head.end():]
                rng = f"[{w - 1}:0] " if w > 1 else ""
                t = t.replace("endmodule", f" input {rng}{esc(name)};\nendmodule", 1)
        texts[i] = t
    for p, t in zip((a, b), texts):
        open(p, "w").write(t)


def miter(text: str) -> str:
    ps = ports(text)
    ins = [(w, n) for d, w, n in ps if d == "input"]
    outs = [(w, n) for d, w, n in ps if d == "output"]
    rng = lambda w: f"[{w - 1}:0] " if w > 1 else ""
    lines = [f"module lec({', '.join(esc(n) for _, n in ins)}, diff);"]
    lines += [f" input {rng(w)}{esc(n)};" for w, n in ins]
    lines.append(f" output [{len(outs) - 1}:0] diff;")
    lines += [f" wire {rng(w)}g{k}, h{k};" for k, (w, _) in enumerate(outs)]
    conn = ", ".join(f".{esc(n)}({esc(n)})" for _, n in ins)
    for mod, x in (("gold", "g"), ("gate", "h")):
        lines.append(f" {mod} u_{x} ({conn}, " + ", ".join(f".{esc(n)}({x}{k})" for k, (_, n) in enumerate(outs)) + ");")
    lines += [f" assign diff[{k}] = g{k} != h{k};" for k in range(len(outs))]
    return "\n".join(lines) + "\nendmodule\n"


def unproven(text: str, aiger: str) -> list:
    outs = [n for d, _, n in ports(text) if d == "output"]
    with open(aiger, "rb") as f:
        n_out = int(f.readline().split()[4])
        lits = [int(f.readline()) for _ in range(n_out)]
    assert n_out == len(outs), (n_out, len(outs))
    left = [n for n, lit in zip(outs, lits) if lit != 0]
    print(f"{n_out - len(left)} of {n_out} ports proved, {len(left)} undecided", file=sys.stderr)
    return left


def main() -> None:
    a = sys.argv[1:]
    if a[0] == "--align":
        align(a[1], a[2])
    elif a[0] == "--miter":
        sys.stdout.write(miter(open(a[1]).read()))
    elif a[0] == "--unproven":
        sys.stdout.write("".join(n + "\n" for n in unproven(open(a[1]).read(), a[2])))
    else:
        sys.stdout.write(cut_netlist(a))


def cut_netlist(a: list) -> str:
    text = open(a[-1]).read()
    rename = {}
    if "--names" in a:
        other = {q.lstrip("\\") for pins in FLOP.findall(open(a[a.index("--names") + 1]).read())
                 for q in PIN_Q.findall(pins)}
        rep = aliases(text)
        flop_of = {r: n for n, r in rep.items() if n in other}
        rename = {n: flop_of[r] for n, r in rep.items() if r in flop_of and n not in other}
    if "--pairs" in a:
        for line in open(a[a.index("--pairs") + 1]):
            if line.strip() and not line.startswith("#"):
                rtl, synth = line.split()
                rename[rtl] = synth
    return cut(text, rename, "--by-net" in a)


if __name__ == "__main__":
    main()
