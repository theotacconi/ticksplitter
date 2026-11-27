#!/usr/bin/env python3
"""cable.py - The delay of a cable, measured by the chip's two timed inputs (programs/skew).

The Pico's UART1 TX (GP8) sends bursts of 0x55, ten edges a byte. Its wire splits on a
breadboard: a short wire to channel A (pio 5), the path to measure to channel B (pio 4). For
each edge skew.asm pushes E_B - E_A in ticks; the mean, less the mean with B wired like A (the
zero: the two pins' own paths differ), is the path's delay.

A cable is driven through a series resistor of its impedance (50 ohm for a coaxial cable, two
100 ohm in parallel; 100 ohm for a twisted pair), its far end open on pin 31, its shield or
second wire on ground at both ends; the zero is a short wire in its place. 3.89 m of RG58
measured 21.06 ns, within 0.1 ns over three runs and with the cable turned round: 0.62 c.

    python3 board/cable.py zero             # B wired like A: the offset, kept in .scratch/
    python3 board/cable.py measure          # the path in B's place: its delay (and, once
                                            # lengths are fitted, the length it means)
    python3 board/cable.py measure --length 0.61   # a path of known extra length, in metres:
                                            # kept in .scratch/cable_lengths.csv
    python3 board/cable.py fit              # the line through the kept lengths: ns per metre,
                                            # the offset, each point's residual, a plot
    python3 board/cable.py watch [seconds]  # every second: the reference line and the delay
    python3 board/cable.py trace            # the watch log as a plot

`watch` is for heating the board: the reference line's taps per half clock fall as the delay
lines slow down (a thermometer), while the cable's delay holds. Its edges fall at every phase of
the clock, where even a wrong scale for the taps averages out: this shows the measurement steady,
not the correction at work. It writes .scratch/cable_watch.csv, `trace` draws it in
.scratch/cable_watch.svg. Nothing outside .scratch/.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL, REF_FALL, REF_RISE, STATUS        # noqa: E402
from host import Host                                    # noqa: E402

SCRATCH = ROOT / ".scratch"
ZERO = SCRATCH / "cable_zero.json"
LENGTHS = SCRATCH / "cable_lengths.csv"     # delete it to start a new series
PLOT = SCRATCH / "cable_fit.svg"
WATCH = SCRATCH / "cable_watch.csv"
TRACE = SCRATCH / "cable_watch.svg"
# Bauds whose bit is not a whole number of the FPGA's clocks (27 MHz: 31.0, 29.7, 28.4, 27.6),
# changed every burst, so that the edges fall at every phase of the clock and the errors of
# single taps average out (at 1 Mbaud, 27 clocks a bit, they all fell at one phase)
BAUDS = (870_000, 910_000, 950_000, 980_000)
BYTES = 12                # a burst: 120 edges, 120 words, inside the 133-word RX FIFO
BIAS = 255                # skew.asm's lead allowance, in ticks


class Rig:
    def __init__(self, port: str, hz: int, clock_hz: float) -> None:
        board = Board(Serial(port), hz)
        self.port = board.port
        self.host = Host(board)
        self.tick_ps = 1e12 / (clock_hz * 256)
        self.ask("x")
        self.host.write(0, CTRL, 0x10)
        self.host.load(0, assemble((ROOT / "programs/skew/skew.asm").read_text()))
        self.host.start(0b01)
        self.bursts = 0

    def ask(self, *words) -> str:
        line = " ".join(str(w) for w in words)
        answer = self.port.ask(line)
        if not answer.startswith("r"):
            raise IOError(f"Pico: {line[:40]!r} -> {answer[:80]!r}")
        return answer[1:].strip()

    def burst(self) -> dict[int, list[int]]:
        """One burst of 0x55: the skews (E_B - E_A, ticks) of its edges, by the level B went to."""
        self.ask("u", BAUDS[self.bursts % len(BAUDS)], "n", "f")   # sharp edges
        self.bursts += 1
        time.sleep(0.002)
        self.host.drain(0)                               # edges of the UART's setup, if any
        self.ask("ut", "55" * BYTES)
        edges = 10 * BYTES
        self.host.wait_rx(0, edges, 2000)
        time.sleep(0.002)
        words = self.host.drain(0)
        st = self.host.read(0, STATUS)[0]
        if len(words) != edges or st & 0xC0:
            raise IOError(f"{len(words)} words for {edges} edges, STATUS {st:#06x}: a pin not "
                          "wired, or the cable rings (extra edges): add the series resistor")
        out: dict[int, list[int]] = {0: [], 1: []}
        for w in words:
            out[w >> 15].append((w & 0x7FFF) - BIAS)
        return out

    def sample(self, bursts: int) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {0: [], 1: []}
        for _ in range(bursts):
            for level, skews in self.burst().items():
                out[level] += skews
        return out

    def refs(self) -> dict[int, float]:
        """Taps per half clock of the reference line: rising edges (1), falling edges (0)."""
        return {1: self.host.read(0, REF_RISE)[0] / 256, 0: self.host.read(0, REF_FALL)[0] / 256}


def report(rig: Rig, skews: dict[int, list[int]], zero: dict[str, float] | None) -> float | None:
    """Print each polarity's skew (and delay, past the zero); return the mean delay in ns."""
    delays = []
    for level, name in ((1, "rise"), (0, "fall")):
        v = skews[level]
        mean, sd = statistics.mean(v), statistics.pstdev(v)
        line = f"{name}: {len(v)} edges, skew {mean:8.2f} ticks (sd {sd:.2f})"
        if zero is not None:
            delays.append((mean - zero[name]) * rig.tick_ps / 1000)
            line += f"  ->  delay {delays[-1]:6.3f} ns"
        print(line)
    return statistics.mean(delays) if delays else None


def kept() -> list[tuple[float, float]]:
    """The (metres, ns) pairs measured with --length."""
    if not LENGTHS.exists():
        return []
    rows = [line.split(",") for line in LENGTHS.read_text().split()[1:]]
    return [(float(m), float(ns)) for m, ns in rows]


def fit(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Least squares ns = slope * metres + offset."""
    n = len(points)
    mx = sum(m for m, _ in points) / n
    my = sum(d for _, d in points) / n
    sxx = sum((m - mx) ** 2 for m, _ in points)
    slope = sum((m - mx) * (d - my) for m, d in points) / sxx
    return slope, my - slope * mx


def plot(points: list[tuple[float, float]], slope: float, offset: float) -> None:
    """An SVG of the points and the line, in .scratch/."""
    w, h, pad = 520, 340, 56
    xmax = max(m for m, _ in points) * 1.1
    ymax = max(max(d for _, d in points), slope * xmax + offset) * 1.1
    x = lambda m: pad + m / xmax * (w - 1.5 * pad)
    y = lambda d: h - pad - d / ymax * (h - 1.5 * pad)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" font-family="monospace" '
           f'font-size="11"><rect width="{w}" height="{h}" fill="white"/>',
           f'<line x1="{pad}" y1="{h - pad}" x2="{w - pad / 2}" y2="{h - pad}" stroke="black"/>',
           f'<line x1="{pad}" y1="{h - pad}" x2="{pad}" y2="{pad / 2}" stroke="black"/>',
           f'<text x="{w / 2}" y="{h - 16}" text-anchor="middle">extra length (m)</text>',
           f'<text x="16" y="{h / 2}" transform="rotate(-90 16 {h / 2})" text-anchor="middle">'
           f'delay (ns)</text>',
           f'<line x1="{x(0):.1f}" y1="{y(offset):.1f}" x2="{x(xmax):.1f}" '
           f'y2="{y(slope * xmax + offset):.1f}" stroke="#2563eb" stroke-width="1.5"/>',
           f'<text x="{w - pad}" y="{pad / 2 + 12}" text-anchor="end" fill="#2563eb">'
           f'{slope:.2f} ns/m, offset {offset * 1000:+.0f} ps</text>']
    for m, d in points:
        out.append(f'<circle cx="{x(m):.1f}" cy="{y(d):.1f}" r="4" fill="#dc2626"/>')
    for k in range(6):
        m, d = xmax * k / 5, ymax * k / 5
        out.append(f'<text x="{x(m):.1f}" y="{h - pad + 16}" text-anchor="middle">{m:.2f}</text>')
        out.append(f'<text x="{pad - 6}" y="{y(d) + 4:.1f}" text-anchor="end">{d:.1f}</text>')
    PLOT.write_text("\n".join(out) + "</svg>\n")


def trace() -> None:
    """The watch log in .scratch/: the reference line above, the delay below, against time."""
    rows = [[float(v) for v in line.split(",")] for line in WATCH.read_text().split()[1:]]
    w, h, pad, gap = 640, 420, 56, 40
    t_max = rows[-1][0]
    ph = (h - 2 * pad - gap) / 2
    x = lambda t: pad + t / t_max * (w - 1.5 * pad)
    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" font-family="monospace" '
           f'font-size="11"><rect width="{w}" height="{h}" fill="white"/>',
           f'<text x="{w / 2}" y="{h - 14}" text-anchor="middle">time (s)</text>']
    panels = (("reference line (taps per half clock)", ((1, "#dc2626", "rise"), (2, "#2563eb", "fall")),
               pad / 2), ("cable delay (ns)", ((3, "#111827", ""),), pad / 2 + ph + gap))
    for title, series, top in panels:
        vals = [r[c] for r in rows for c, _, _ in series]
        lo, hi = min(vals), max(vals)
        lo, hi = (lo - 0.5, hi + 0.5) if title.startswith("cable") else (lo - 1, hi + 1)
        y = lambda v: top + ph - (v - lo) / (hi - lo) * ph
        out.append(f'<text x="{pad}" y="{top - 6}">{title}</text>')
        out.append(f'<rect x="{pad}" y="{top}" width="{w - 1.5 * pad}" height="{ph}" fill="none" '
                   f'stroke="black"/>')
        for k in range(3):
            v = lo + (hi - lo) * k / 2
            out.append(f'<text x="{pad - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:.1f}</text>')
        for c, color, name in series:
            pts = " ".join(f"{x(r[0]):.1f},{y(r[c]):.1f}" for r in rows)
            out.append(f'<polyline points="{pts}" fill="none" stroke="{color}" stroke-width="1"/>')
            if name:
                out.append(f'<text x="{pad + 4}" y="{y(rows[0][c]) - 8:.1f}" fill="{color}">{name}</text>')
    for k in range(6):
        t = t_max * k / 5
        out.append(f'<text x="{x(t):.1f}" y="{h - pad + 20}" text-anchor="middle">{t:.0f}</text>')
    TRACE.write_text("\n".join(out) + "</svg>\n")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=["zero", "measure", "fit", "watch", "trace"])
    ap.add_argument("seconds", nargs="?", type=float, default=300, help="watch: how long")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    ap.add_argument("--bursts", type=int, default=20, help="bursts of 120 edges per measure")
    ap.add_argument("--length", type=float, help="measure: the path's extra length, metres")
    args = ap.parse_args()
    if args.mode == "fit":
        points = kept()
        if len(points) < 2:
            print(f"{len(points)} lengths kept: measure two or more with --length", file=sys.stderr)
            return 1
        slope, offset = fit(points)
        print(f"{slope:.3f} ns per metre ({1 / slope / 0.299792458:.0%} of the speed of light in "
              f"vacuum), offset {offset * 1000:+.0f} ps")
        for m, d in points:
            print(f"  {m:6.3f} m  {d:6.3f} ns  residual {(d - slope * m - offset) * 1000:+5.0f} ps")
        plot(points, slope, offset)
        print(f"plot in {PLOT.relative_to(ROOT)}")
        return 0
    if args.mode == "trace":
        trace()
        print(f"plot in {TRACE.relative_to(ROOT)}")
        return 0
    rig = Rig(args.port, args.hz, args.clock_hz)
    SCRATCH.mkdir(exist_ok=True)

    if args.mode == "zero":
        skews = rig.sample(args.bursts)
        zero = {"rise": statistics.mean(skews[1]), "fall": statistics.mean(skews[0])}
        ZERO.write_text(json.dumps(zero))
        report(rig, skews, None)
        print(f"zero kept in {ZERO.relative_to(ROOT)}")
        return 0

    zero = json.loads(ZERO.read_text()) if ZERO.exists() else None
    if zero is None:
        print("no zero yet: run `cable.py zero` with B wired like A first", file=sys.stderr)
    if args.mode == "measure":
        ns = report(rig, rig.sample(args.bursts), zero)
        if ns is None:
            return 1
        if args.length is not None:
            new = not LENGTHS.exists()
            with LENGTHS.open("a") as f:
                f.write("metres,ns\n" * new + f"{args.length},{ns:.4f}\n")
            print(f"{args.length} m: {ns:.3f} ns, kept ({len(kept())} lengths)")
        elif len(kept()) >= 2:
            slope, offset = fit(kept())
            print(f"delay {ns:.3f} ns: {(ns - offset) / slope:.2f} m longer than the zero's path")
        return 0

    z = zero or {"rise": 0.0, "fall": 0.0}
    log = WATCH.open("w")
    log.write("seconds,ref_rise,ref_fall,delay_ns\n")
    print("  time   REF rise  REF fall   delay")
    t0 = time.time()
    while time.time() - t0 < args.seconds:
        skews, ref = rig.sample(2), rig.refs()
        cal = [statistics.mean(skews[lv]) - z[name] for lv, name in ((1, "rise"), (0, "fall"))]
        ns = statistics.mean(cal) * rig.tick_ps / 1000
        t = time.time() - t0
        print(f"{t:6.1f} s  {ref[1]:8.2f}  {ref[0]:8.2f}  {ns:6.3f} ns", flush=True)
        log.write(f"{t:.1f},{ref[1]:.3f},{ref[0]:.3f},{ns:.4f}\n")
        log.flush()
        time.sleep(max(0.0, 1 - (time.time() - t0 - t)))
    print(f"log in {WATCH.relative_to(ROOT)}: `cable.py trace` draws it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
