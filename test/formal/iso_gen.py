"""iso_gen.py - writes iso.sby: the isolation proof of two SMs on one core (iso.sv, iso.vh).

The proof compares, between two copies of the core, every flip-flop of SM 0's state and of the
resources SM 0 owns. Their names come from the RTL: this script synthesizes ts_sm with NCTX=2
(yosys, in the dev container), takes each flip-flop's wires and keeps those of SM 0 (g_c[0].*)
and of its resources (the PAU: u_pau.*, pev_*; line l: el_t<l>, el_l<l>, en_n<l>), per task:

    c1   SM 0: slots 0, 2, the PAU, line 0, placer 0;  SM 1: slots 1, 3, line 1, placer 1
    c2   SM 0: slot 0, line 1, placer 1;               SM 1: slots 1..3, the PAU, line 0, placer 0

Run it after a change to src/ts_sm.v or src/pau.v (reproduce.sh does), then

    sby -f iso.sby c1      k-induction: SM 1 never changes SM 0's state or outputs
    sby -f iso.sby c2
"""
from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parents[1] / "src"
# SHARE: [3:0] slots, [4] PAU, [5] line 0, [6] line 1, [7] placer 0, [8] placer 1
TASKS = {
    "c1": dict(sh0=0x0B5, sh1=0x14A, pau=1, lines=0b01, placers=0b01),
    "c2": dict(sh0=0x141, sh1=0x0BE, pau=0, lines=0b10, placers=0b10),
}


def flops() -> tuple[dict[int, list[str]], dict[str, list]]:
    """Each flip-flop bit of ts_sm (NCTX=2) with its wires' names, and every wire's bits."""
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "ts.json"
        subprocess.run(["yosys", "-q", "-p",
                        f"read_verilog -sv {SRC / 'ts_sm.v'} {SRC / 'pau.v'}; "
                        "hierarchy -top ts_sm -chparam NCTX 2; proc; memory_map; flatten; opt_clean; "
                        f"write_json {out}"], check=True)
        m = json.loads(out.read_text())["modules"]["ts_sm"]
    wires = {n: v["bits"] for n, v in m["netnames"].items() if not v.get("hide_name")}
    q = {b for c in m["cells"].values() if "dff" in c["type"].lower()
         for b in c["connections"]["Q"] if isinstance(b, int)}
    names: dict[int, list[str]] = {b: [] for b in q}
    for n, bits in wires.items():
        for b in bits:
            if b in names:
                names[b].append(n)
    return names, wires


def owned(names: list[str], cfg: dict) -> bool:
    keys = ["g_c[0]."]
    if cfg["pau"]:
        keys += ["u_pau.", "pev_"]
    for ln in (0, 1):
        if cfg["lines"] >> ln & 1:
            keys += [f"el_t{ln}", f"el_l{ln}", f"en_n{ln}"]
    return any(n.startswith(k) for n in names for k in keys)


def parts(bits: list[int], wires: dict[str, list]) -> list[tuple[str, int]]:
    """bits as whole wires, then single bits of wider wires: (sigspec without the copy, width)."""
    want = set(bits)
    out: list[tuple[str, int]] = []
    for n in sorted(wires):
        wb = wires[n]
        if wb and all(isinstance(b, int) and b in want for b in wb):
            out.append((n, len(wb)))
            want -= set(wb)
    for b in sorted(want):              # bits of wider wires: one by one
        n = next(n for n in sorted(wires) if b in wires[n])
        out.append((f"{n}[{wires[n].index(b)}]", 1))
    return out


def connects(task: str, lhs: str, ps: list[tuple[str, int]]) -> list[str]:
    """yosys connect -set lines: lhs[...] of copy a, then of copy b (lhs's a / b in its name)."""
    lines, lo = [], 0
    for n, w in ps:
        for c in "ab":
            lines.append(f"{task}connect -set {lhs}{c}[{lo + w - 1}:{lo}] \\{c}.{n}")
        lo += w
    return lines


def main() -> None:
    names, wires = flops()
    irq = connects("", "f_p", parts(list(wires["g_c[1].irq_q"]), wires))
    tasks, defs, conns, ws = [], [], [], []
    for t, cfg in TASKS.items():
        ps = parts([b for b, ns in names.items() if owned(ns, cfg)], wires)
        w = sum(p[1] for p in ps)
        tasks.append(t)
        ws.append(w)
        defs.append(f"{t}: read -formal -DFORMAL -DISO_W={w} -DISO_SH0=9'h{cfg['sh0']:03X} "
                    f"-DISO_SH1=9'h{cfg['sh1']:03X} -DISO_PAU={cfg['pau']} -DISO_L=2'd{cfg['lines']} "
                    f"-DISO_P=2'd{cfg['placers']} ts_sm.v pau.v iso.sv")
        conns += connects(f"{t}: ", "f_", ps)
    sby = f"""# Isolation of two SMs on one core (iso.sv, iso.vh; written by iso_gen.py: run it after a change
# to ts_sm.v or pau.v). Two copies of the core with 2 SMs: SM 0 has the same inputs in both, SM 1
# its own; SHARE fixed (each task a dealing), PIN_MASKs disjoint, SM 1's IRQ flags (SM 0's peer
# flags) and SM 1's writes to SM 0's flags alike. k-induction from any state where SM 0's flip-flops and its resources' agree:
# they agree in every later clock, and so do all of SM 0's outputs and its resources'.
#   sby -f iso.sby c1      SM 0 with the PAU, line 0, placer 0, slots 0 and 2
#   sby -f iso.sby c2      SM 0 with line 1, placer 1, slot 0; SM 1 with the rest
[tasks]
{chr(10).join(tasks)}

[options]
mode prove
depth 2

[engines]
smtbmc boolector

[script]
{chr(10).join(defs)}
hierarchy -top iso
proc
memory_map
flatten
hierarchy -top iso
cd iso
{chr(10).join(conns)}
{chr(10).join(irq)}
connect -set f_wa[4] \\a.peer_tg[0]
connect -set f_wa[3:1] \\a.peer_idx
connect -set f_wa[0] \\a.peer_val
connect -set f_wb[4] \\b.peer_tg[0]
connect -set f_wb[3:1] \\b.peer_idx
connect -set f_wb[0] \\b.peer_val
cd ..
opt -fast
splitnets -driver
opt -fast

[files]
../../src/ts_sm.v
../../src/pau.v
iso.sv
ts_sm_props.vh iso.vh
ts_twq_props.vh none.vh
"""
    (HERE / "iso.sby").write_text(sby)
    print("iso.sby: " + ", ".join(f"{t} {w} bits" for t, w in zip(tasks, ws)))


if __name__ == "__main__":
    main()
