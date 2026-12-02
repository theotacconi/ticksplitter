#!/usr/bin/env python3
"""placer_ps.py - a placed edge's time in picoseconds, bounded from STA's delays for every instant.

Each timed output's path (tick_out: the coarse line, its mux tree, the fine line and its tree) is
traced backward through a corner's routed SDF, for every select, from the output to the first
cell outside the line with more than one input (the pin multiplexer, common to every select). An
edge placed d ticks into its clock leaves through select(d, G) (ISA.md, Timed outputs) behind a
fixed latency per channel and polarity (what gate level and silicon fit). For each of the 256
instants, both channels and polarities, and every G within +-SKEW of the best one (REF's bias
from the clock skew, agents/KNOWLEDGE.md), eps bounds |delay - latency - d * T / 256|: exhaustive, so a
proof under the corner's delays. Twice: with STA's nominal delays, and with every arc anywhere
in STA's [min, max] (the same arc the same in every path). The rest of the chain is proved
apart: placer.sby (the select is select(d, G)), placement.sby (the edge goes out in its clock,
or `late`).

    python3 test/timing/placer_ps.py <LibreLane final/sdf directory>
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
from chip import placer_sel  # noqa: E402

T_PS = 20000.0                     # 50 MHz
SKEW = 0.011                       # REF's clock-skew bias, at most (fast corner)
TRIPLE = r"\(([\d.]+):([\d.]+):([\d.]+)\)"
IOPATH = re.compile(r"\(IOPATH (\w+) (\w+) " + TRIPLE + " " + TRIPLE + r"\)")
WIRE = re.compile(r"\(INTERCONNECT (\S+) (\S+) " + TRIPLE + " " + TRIPLE + r"\)")


def delays(m: re.Match, first: int) -> tuple:
    """((min, nominal, max) rising, (...) falling), in ps."""
    return tuple(tuple(float(m[i]) * 1e3 for i in range(j, j + 3)) for j in (first, first + 3))


def unflat(name: str) -> str:
    """A flattened line name (g_ch_0__u_out_g_fm_3__u_mux, as later layouts write it) in the
    hierarchical form (g_ch[0].u_out.g_fm[3].u_mux); other names as they are."""
    if not name.startswith("g_ch_"):
        return name
    name = re.sub(r"_(\d+)__", r"[\1].", name)
    return name.replace("u_out_", "u_out.", 1).replace("u_in_u_line_", "u_in.u_line.", 1)


def load(sdf: Path) -> tuple[dict, dict]:
    """Cell arcs {(instance, in, out): delays} (select arcs left out), wires {load: (driver, delays)}."""
    arcs, drivers, inst, cond = {}, {}, "", False
    for line in sdf.read_text().replace("\\", "").splitlines():
        words = line.split()
        if words[:1] == ["(INSTANCE"]:
            inst = unflat(words[1].rstrip(")")) if len(words) > 1 else ""
        elif words[:1] == ["(COND"]:
            cond = True                                    # a select arc, on the next line
        elif m := IOPATH.search(line):
            if not cond and m[1] != "S":
                arcs[inst, m[1], m[2]] = delays(m, 3)
            cond = False
        elif m := WIRE.search(line):
            drivers[unflat(m[2])] = (unflat(m[1]), delays(m, 3))
    for load, driver in netlist_wires(sdf).items():       # wires the SDF leaves out: no delay
        drivers.setdefault(load, (driver, ((0.0,) * 3,) * 2))
    return arcs, drivers


def netlist_wires(sdf: Path) -> dict[str, str]:
    """{load pin: driver pin} from the netlist beside the SDF (gl_sdf/) or in
    LibreLane's final/nl/, if there is one: later SDFs omit wires of no delay."""
    found = [*sdf.parent.glob("tt_um_*.v"), *sdf.parents[2].glob("nl/*.nl.v")]
    if not found:
        return {}
    nets: dict[str, list[str]] = {}
    for inst, pins in re.findall(r"^\s*\w+\s+(\S+)\s*\((.*?)\);", found[0].read_text(), re.M | re.S):
        for pin, net in re.findall(r"\.(\w+)\(\s*([^()]*?)\s*\)", pins):
            nets.setdefault(net, []).append(f"{unflat(inst)}.{pin}")
    wires = {}
    for pins in nets.values():
        out = [p for p in pins if p.rsplit(".", 1)[1] in ("X", "Y", "Q")]
        wires.update({p: out[0] for p in pins if out and p not in out})
    return wires


def path(arcs: dict, drivers: dict, inputs: dict, c: int, sel: int) -> dict:
    """{arc: delays} from channel c's output back to the pin multiplexer, for select sel."""
    out = {}
    pin = f"g_ch[{c}].u_out.g_fm[0].u_mux.X"
    while True:
        inst, p = pin.rsplit(".", 1)
        tree = re.fullmatch(rf"g_ch\[{c}\]\.u_out\.g_(cm|fm)\[(\d+)\]\.u_mux", inst)
        if tree:                                           # node k: select bit 8 (3) - clog2(k + 2) + 1
            k = int(tree[2])
            a = "A1" if sel >> ((8 if tree[1] == "cm" else 3) - (k + 1).bit_length() + 1) & 1 else "A0"
        elif len(inputs.get((inst, p), [])) == 1:
            a = inputs[inst, p][0]
        else:
            return out                                     # the pin multiplexer
        out[inst, a, p] = arcs[inst, a, p]
        pin, out[pin, f"{inst}.{a}"] = drivers[f"{inst}.{a}"]


def spread(base: dict, other: dict, pol: int, worst: bool) -> tuple[float, float]:
    """[min, max] of other's delay minus base's; the arcs both share cancel."""
    only_o, only_b = other.keys() - base.keys(), base.keys() - other.keys()
    lo_o, hi_o = (0, 2) if worst else (1, 1)
    lo = sum(other[k][pol][lo_o] for k in only_o) - sum(base[k][pol][hi_o] for k in only_b)
    hi = sum(other[k][pol][hi_o] for k in only_o) - sum(base[k][pol][lo_o] for k in only_b)
    return lo, hi


def eps(rel: dict, g: int) -> tuple[float, int]:
    """The worst half-band of delay - d T / 256 over the instants, per channel and polarity (each
    with its own latency), at G = g; and the channel."""
    worst = (0.0, 0)
    for (c, _), table in rel.items():
        errs = [table[placer_sel(d, g)] for d in range(256)]
        lo = min(lo - d * T_PS / 256 for d, (lo, _) in enumerate(errs))
        hi = max(hi - d * T_PS / 256 for d, (_, hi) in enumerate(errs))
        worst = max(worst, ((hi - lo) / 2, c))
    return worst


def main() -> None:
    sdfs = sorted(Path(sys.argv[1]).glob("*/*.sdf"))
    if not sdfs:
        raise SystemExit(f"no <corner>/*.sdf under {sys.argv[1]}")
    for sdf in sdfs:
        arcs, drivers = load(sdf)
        inputs = {}
        for inst, a, b in arcs:
            inputs.setdefault((inst, b), []).append(a)
        paths = {(c, s): path(arcs, drivers, inputs, c, s) for c in (0, 1) for s in range(512)}
        assert len({next(reversed(p)) for p in paths.values()}) <= 2, "the selects' paths do not meet"
        line = max(spread(paths[c, 0], paths[c, 511], 0, False)[0] for c in (0, 1))
        print(f"{sdf.parent.name}: the line {line / 1000:.2f} ns")
        for worst in (False, True):
            rel = {(c, pol): {s: spread(paths[c, 0], paths[c, s], pol, worst) for s in range(512)}
                   for c in (0, 1) for pol in (0, 1)}
            best = min(range(1000, 6000, 4), key=lambda g: eps(rel, g)[0])
            best = min(range(best - 4, best + 5), key=lambda g: eps(rel, g)[0])
            span = range(round(best * (1 - SKEW)), round(best * (1 + SKEW)) + 1)
            e, c = max(eps(rel, g) for g in span)
            print(f"  {'[min, max]' if worst else 'nominal':10s} best G {best}: +-{eps(rel, best)[0]:4.0f} ps;"
                  f"  G {span.start}..{span.stop - 1}: +-{e:4.0f} ps (channel {c})")


if __name__ == "__main__":
    main()
