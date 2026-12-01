#!/usr/bin/env python3
"""monte_carlo.py - the delay lines of many simulated chips: a corner's routed SDF (nominal delays)
with local mismatch, every cell arc of the lines scaled by its own 1 + N(0, sigma) per edge.

Per chip, both timed outputs and both polarities (placer_ps.py's paths; a select's delay is its
coarse group's plus its fine tap's, checked on the nominal chip): the transfer D(n) for placer
taps n = 0..511 fitted by a line (gain: its slope against the nominal chip's; INL: the residual;
DNL: a step's error against the slope), and the per-edge error once the chip is calibrated (one
G from its mean slope, a latency per output and polarity fitted): |D(select(d, G)) - latency -
d T / 256| over every instant.
Per timed input: the arrival at each of the line's 226 latches, fitted the same way.
Printed: the median, 90th and 99th percentile and the worst over the chips, for each sigma.

    python3 test/timing/monte_carlo.py <corner's SDF> [chips] [sigma ...]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

from placer_ps import T_PS, load, path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
from chip import placer_sel  # noqa: E402


def fit(ys: list[float]) -> tuple[float, float, list[float]]:
    """Least squares y = a + b x over x = 0.., and the residuals."""
    n = len(ys)
    mx, my = (n - 1) / 2, sum(ys) / n
    b = sum((x - mx) * (y - my) for x, y in enumerate(ys)) / sum((x - mx) ** 2 for x in range(n))
    a = my - b * mx
    return a, b, [y - a - b * x for x, y in enumerate(ys)]


def line_paths(arcs: dict, drivers: dict, inputs: dict, c: int) -> list[dict]:
    """{arc: delays} from timed input c's pin multiplexer to each of its 226 latches."""
    out = []
    for k in range(226):
        pin, wire = drivers[f"g_ch[{c}].u_in.u_line.g_tap[{k}].u_h.D"]
        arcs_k = {(pin, "D"): wire}
        while len(inputs.get(tuple(pin.rsplit(".", 1)), [])) == 1:
            inst, p = pin.rsplit(".", 1)
            a = inputs[inst, p][0]
            arcs_k[inst, a, p] = arcs[inst, a, p]
            pin, arcs_k[pin, f"{inst}.{a}"] = drivers[f"{inst}.{a}"]
        out.append(arcs_k)
    return out


def delay(p: dict, pol: int, k: dict) -> float:
    """A path's delay on a chip: each cell arc (instance, in, out) scaled by its factor."""
    return sum(d[pol][1] * (k.get((key, pol), 1.0) if len(key) == 3 else 1.0) for key, d in p.items())


def pct(xs: list[float]) -> str:
    xs = sorted(xs)
    return " ".join(f"{xs[min(len(xs) - 1, int(q * len(xs)))]:7.1f}" for q in (0.5, 0.9, 0.99, 1.0))


class Lines:
    """A corner's lines: each timed output's path for every select, each timed input's paths."""

    def __init__(self, sdf: Path) -> None:
        arcs, drivers = load(sdf)
        inputs = {}
        for inst, a, b in arcs:
            inputs.setdefault((inst, b), []).append(a)
        self.outs = {c: {s: path(arcs, drivers, inputs, c, s) for s in range(512)} for c in (0, 1)}
        self.ins = {c: line_paths(arcs, drivers, inputs, c) for c in (0, 1)}
        every = [p for c in (0, 1) for p in (*self.outs[c].values(), *self.ins[c])]
        self.cells = {key for p in every for key in p if len(key) == 3}
        self.sel_of = [placer_sel(n, 2048) for n in range(512)]   # the select of n placer taps
        for c in (0, 1):                                         # the split the speed relies on
            for s in (self.sel_of[n] for n in range(0, 512, 37)):
                whole = delay(self.outs[c][s], 0, {})
                split = (delay(self.outs[c][s & ~15], 0, {}) + delay(self.outs[c][s & 15], 0, {})
                         - delay(self.outs[c][0], 0, {}))
                assert abs(whole - split) < 1e-6, (c, s, whole, split)
        self.nominal = {(c, pol): fit(self.out_delays(c, pol, {}))[1] for c in (0, 1) for pol in (0, 1)}
        self.nominal_in = {(c, pol): fit(self.in_delays(c, pol, {}))[1] for c in (0, 1) for pol in (0, 1)}

    def mismatch(self, rng: random.Random, sigma: float) -> dict:
        return {(key, pol): max(0.5, 1 + rng.gauss(0, sigma)) for key in self.cells for pol in (0, 1)}

    def select_delay(self, c: int, pol: int, k: dict):
        """A select's delay on a chip: its coarse group's plus its fine tap's."""
        coarse = [delay(self.outs[c][16 * j], pol, k) for j in range(32)]
        fine = [delay(self.outs[c][i], pol, k) - coarse[0] for i in range(16)]
        return lambda s: coarse[s >> 4] + fine[s & 15]

    def out_delays(self, c: int, pol: int, k: dict) -> list[float]:
        """D(n), placer taps n = 0..511."""
        return list(map(self.select_delay(c, pol, k), self.sel_of))

    def in_delays(self, c: int, pol: int, k: dict) -> list[float]:
        """The arrival at each of the input's 226 latches."""
        return [delay(p, pol, k) for p in self.ins[c]]

    def chip(self, k: dict) -> dict[str, list[float]]:
        """One chip's figures, one per output or input and polarity."""
        stats: dict[str, list[float]] = {}
        by_sel, slopes = {}, []
        for c in (0, 1):
            for pol in (0, 1):
                by_sel[c, pol] = self.select_delay(c, pol, k)
                d_n = list(map(by_sel[c, pol], self.sel_of))
                a, b, res = fit(d_n)
                slopes.append(b)
                stats.setdefault("out gain (%)", []).append(abs(b / self.nominal[c, pol] - 1) * 100)
                stats.setdefault("out INL (ps)", []).append(max(map(abs, res)))
                stats.setdefault("out DNL (ps)", []).append(max(abs(y - x - b) for x, y in zip(d_n, d_n[1:])))
                lat = self.in_delays(c, pol, k)
                a, b, res = fit(lat)
                stats.setdefault("in gain (%)", []).append(abs(b / self.nominal_in[c, pol] - 1) * 100)
                stats.setdefault("in INL (ps)", []).append(max(map(abs, res)))
                stats.setdefault("in DNL (ps)", []).append(max(abs(y - x - b) for x, y in zip(lat, lat[1:])))
        g = round(2048 * T_PS / 256 / (sum(slopes) / len(slopes)))     # one G for the chip
        sels = [placer_sel(d, g) for d in range(256)]
        for f in by_sel.values():
            err = [f(s) - d * T_PS / 256 for d, s in enumerate(sels)]
            stats.setdefault("out edge error (ps)", []).append((max(err) - min(err)) / 2)
        return stats


def main() -> None:
    sdf, chips = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 200
    sigmas = [float(s) for s in sys.argv[3:]] or [0.05]
    lines = Lines(sdf)
    print(f"{sdf.name}: {chips} chips; a placer tap {lines.nominal[0, 0]:.1f} ps nominal")
    print("  percentiles over the chips:          50%     90%     99%   worst")
    for sigma in sigmas:
        rng = random.Random(1)
        stats: dict[str, list[float]] = {}
        for _ in range(chips):
            for name, xs in lines.chip(lines.mismatch(rng, sigma)).items():
                stats.setdefault(name, []).extend(xs)
        print(f"  sigma {sigma:.0%}")
        for name, xs in stats.items():
            print(f"    {name:28s} {pct(xs)}")


if __name__ == "__main__":
    main()
