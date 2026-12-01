"""Cut a netlist at its state for a combinational equivalence (lec.sh).

Every flop, line latch and SRAM macro (CUT) becomes top-level ports named after its instance,
which placement and routing keep: an input `cut$<instance>$<pin>` for each output pin, an output
`pins$<instance>$<pin>` for each input pin. Two netlists of one design, cut this way, have the same
ports, and what is left between them is combinational.

    python3 cut.py <netlist> > <cut netlist>
"""
import re
import sys

CUT = ("sg13cmos5l_dfrbpq_1", "sg13cmos5l_dlhrq_1", "sg13cmos5l_dllrq_1",
       "RM_IHPSG13_1P_256x16_c2_bm_bist")
OUT = {"Q", "A_DOUT"}
CELL = re.compile(r"^\s*(" + "|".join(CUT) + r")\s+(\\\S+|\w+)\s*\((.*?)\);\s*$", re.S | re.M)
PIN = re.compile(r"\.(\w+)\s*\(\s*((?:\{[^}]*\})|[^()]*?)\s*\)", re.S)
WIDTH = {"A_ADDR": 8, "A_BIST_ADDR": 8, "A_DIN": 16, "A_DOUT": 16, "A_BM": 16,
         "A_BIST_DIN": 16, "A_BIST_BM": 16}


def main() -> None:
    text = open(sys.argv[1]).read()
    ports, decls = [], []

    def cut(m: re.Match) -> str:
        inst = m.group(2).lstrip("\\")
        body = []
        for pin, net in PIN.findall(m.group(3)):
            net += " "                          # an escaped name ends at a space
            w = WIDTH.get(pin, 1)
            rng = f"[{w - 1}:0] " if w > 1 else ""
            name = ("\\cut$" if pin in OUT else "\\pins$") + f"{inst}${pin} "
            ports.append(name)
            decls.append(f" {'input' if pin in OUT else 'output'} {rng}{name};")
            body.append(f" assign {net} = {name};" if pin in OUT else f" assign {name} = {net};")
        return "\n".join(body) + "\n"

    text, n = CELL.subn(cut, text)
    head = re.search(r"module\s+\S+\s*\(", text)
    text = text[:head.end()] + "".join(p + ",\n    " for p in ports) + text[head.end():]
    text = text.replace("endmodule", "\n".join(decls) + "\nendmodule", 1)
    sys.stdout.write(text)
    print(f"{n} cells cut, {len(ports)} ports", file=sys.stderr)


if __name__ == "__main__":
    main()
