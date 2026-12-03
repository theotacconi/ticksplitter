#!/usr/bin/env python3
"""density.py - The timed input's linearity corrected from the host, by code density.

The chip reads an edge as the taps it travelled along a delay line; silicon's taps are uneven,
and the chip's conversion assumes they are equal (ISA.md, Timed inputs). Here the chip runs in
raw mode and hands over each edge's code {bank, k}; the Pico's PIO makes the edges, at a phase
that walks through the whole clock (as board/reference_edges.py). With phases spread evenly,
how often each code comes up is how wide its tap is: the running sum of the histogram, per level
and bank, is a table from code to time (the code density test, as for any TDC).

Half the bursts build the table, the other half are judged, both ways: with the chip's own
conversion (raw_offset with REF_RISE, REF_FALL: what the chip reports outside raw mode) and with
the table. Per burst the edges' times against their Pico cycles are a line; the INL is the mean
residual by phase, the single-shot error the residuals' spread. Nothing on the chip changes: the
table lives on the host, a few hundred numbers.

    python3 board/density.py                 # the Pico on /dev/ttyACM0; prints, writes nothing
    python3 board/density.py --svg docs/figures/density_inl.svg   # and the figure, 4-tick bins
"""

from __future__ import annotations

import argparse
import contextlib
import statistics
import sys
from pathlib import Path

from board import Board, Serial
from loopback import release
from peripherals import Pico
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import REF_FALL, REF_RISE, TICK_CFG            # noqa: E402
from host import Host, raw_offset                        # noqa: E402

TICKS_PER_CYCLE = 27e6 * 256 / 150e6                     # 46.08 at the nominal clocks
TICK_PS = 1e12 / 27e6 / 256
BINS = 16
DIV, HIGH, LOW, PULSES = 5, 24, 22, 120                  # the Pico's train: 125 cycles high, 120 low

RAW_A = """
.program raw_a
; Each edge on channel A (pio 0) as its raw code: bit 15 the level, bits 8:0 {bank, k}.
.unit 0
.tick_a 0
.shift_in left
.push_thresh 16
.fifo_split 1
    set x, 31
settle:
    jmp x--, settle
    flush a
.wrap_target
    wait event a
    time x
    set y, 0
    jmp !event_level, low
    set y, 1
low:
    in y, 1
    in null, 6
    in x, 9 auto
.wrap
"""


def burst(host: Host, pico: Pico, prog) -> list[tuple[int, int]]:
    """(level, code) for each edge of one train of PULSES pulses."""
    release(host)
    host.write(0, TICK_CFG, host.read(0, TICK_CFG)[0] | 1)
    host.load(0, prog)
    host.start(0b01)
    pico.ask("pn", PULSES)
    if not host.wait_rx(0, 2 * PULSES, 2000):
        raise RuntimeError(f"{host.rx_level(0)} of {2 * PULSES} edges")
    words = host.drain(0)
    host.start(0)
    return [(w >> 15, w & 0x1FF) for w in words]


def times(edges, offset) -> list[float]:
    """Each edge's instant in ticks from the first, the whole clocks taken from the Pico's cycles
    (the codes keep only the instant within a clock): close of its bank less its offset."""
    period, high = (HIGH + LOW + 3) * DIV, (HIGH + 1) * DIV
    cycles = [j // 2 * period + (j & 1) * high for j in range(len(edges))]
    fine = [(128 * (c >> 8) - offset(lv, c)) % 256 for lv, c in edges]
    out = []
    for c, f in zip(cycles, fine):
        guess = fine[0] + TICKS_PER_CYCLE * c
        out.append(f + 256 * round((guess - f) / 256))
    return out


def judge(bursts, offset) -> dict:
    """Per level: the INL by phase bin and the residuals, from each burst's line."""
    period, high = (HIGH + LOW + 3) * DIV, (HIGH + 1) * DIV
    by = {lv: [[] for _ in range(BINS)] for lv in (1, 0)}
    for edges in bursts:
        ts = times(edges, offset)
        for lv, k0, c0 in ((1, 0, 0), (0, 1, high)):
            t = ts[k0::2]
            cyc = [c0 + j * period for j in range(len(t))]
            slope, icept = statistics.linear_regression(cyc, t)
            for c, x in zip(cyc, t):
                by[lv][int(icept + slope * c) % 256 * BINS // 256].append(x - icept - slope * c)
    return by


def table(bursts) -> dict:
    """Code density: per level, each code's offset before its bank closed, in ticks. The two
    banks share the clock by how often each comes up (bank 1 closes 128 ticks after bank 0, and
    what one misses the other sees); within a bank, each code takes the middle of its share. One
    constant is left out (bank 1's first tap): it moves every edge alike."""
    counts = {(lv, b): [0] * 256 for lv in (0, 1) for b in (0, 1)}
    for edges in bursts:
        for lv, c in edges:
            counts[(lv, c >> 8)][c & 0xFF] += 1
    out = {}
    for lv in (0, 1):
        n = {b: sum(counts[(lv, b)]) for b in (0, 1)}
        w1 = 256 * n[1] / (n[0] + n[1])
        for b, first, width in ((1, 0.0, w1), (0, w1 - 128, 256 - w1)):
            h, below, out[(lv, b)] = counts[(lv, b)], 0, []
            for k in range(256):
                out[(lv, b)].append(first + width * (below + h[k] / 2) / n[b])
                below += h[k]
    return out


def report(name: str, by: dict) -> None:
    for lv, bins in by.items():
        if not all(bins):
            raise RuntimeError(f"empty phase bins {[i for i, v in enumerate(bins) if not v]}")
        inl = [statistics.mean(v) for v in bins]
        allr = [r for v in bins for r in v]
        pp = max(inl) - min(inl)
        print(f"  {name:6} {'rise' if lv else 'fall'}: INL {' '.join(f'{x:+.1f}' for x in inl)}")
        print(f"               peak to peak {pp:.1f} ticks ({pp * TICK_PS:.0f} ps), single shot sd "
              f"{statistics.pstdev(allr):.2f} ticks ({statistics.pstdev(allr) * TICK_PS:.0f} ps), "
              f"{len(allr)} edges")


def widest(tab: dict) -> str:
    """The widest code of each line: a code no table can split."""
    out = []
    for (lv, b), t in sorted(tab.items(), reverse=True):
        mids = [t[0]] + [(x + y) / 2 for x, y in zip(t, t[1:])] + [t[-1]]
        w, k = max((mids[k + 1] - mids[k], k) for k in range(256))
        out.append(f"{'rise' if lv else 'fall'} bank {b}: code {k}, {w:.1f} ticks")
    return "; ".join(out)


def figure(path: Path, chip: dict, tab: dict) -> None:
    """INL by phase, the chip's conversion and the table's, rising and falling edges."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test" / "timing"))
    from line_plots import BLUE, TEXT, YELLOW, line, panel, svg, text
    parts = []
    for i, lv in enumerate((1, 0)):
        series = [(color, [(256 * (j + 0.5) / len(by[lv]), statistics.mean(v)) for j, v in enumerate(by[lv])])
                  for color, by in ((YELLOW, chip), (BLUE, tab))]
        parts += panel(70 + i * 430, 60, 360, 200, (0, 256), range(0, 257, 64), (-20, 20),
                       range(-20, 21, 10), "phase in the clock (ticks)",
                       f"{'rising' if lv else 'falling'} edges: INL (ticks)", series)
    x = 70
    for name, color in (("the chip's conversion", YELLOW), ("code density table", BLUE)):
        parts += [line(x, 20, x + 18, 20, color, 2.5), text(x + 24, 24, name, TEXT, 11)]
        x += 240
    path.write_text(svg(900, 320, "INL of the Tang Nano's timed input by phase in the clock, the "
                        "chip's conversion and the host's code density table", parts))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--bursts", type=int, default=240)
    ap.add_argument("--svg", type=Path, help="write the INL figure here")
    args = ap.parse_args()
    board = Board(Serial(args.port))
    host, pico = Host(board), Pico(board)
    prog = assemble(RAW_A)
    try:
        pico.ask("x")
        pico.ask("p", DIV, HIGH, LOW)
        got = [burst(host, pico, prog) for _ in range(args.bursts)]
        refs = {1: host.read(0, REF_RISE)[0], 0: host.read(0, REF_FALL)[0]}
    finally:
        pico.ask("x")
        with contextlib.suppress(IOError, OSError):
            host.write(0, TICK_CFG, host.read(0, TICK_CFG)[0] & ~1)
            release(host)
    for edges in got:
        if [lv for lv, _ in edges] != [1, 0] * PULSES:
            raise RuntimeError("edges out of order")
    train, test = got[0::2], got[1::2]
    tab = table(train)
    print(f"{args.bursts} bursts of {PULSES} pulses from the Pico's PIO; the table from {len(train)}, "
          f"judged on the other {len(test)}; REF_RISE {refs[1] / 256:.1f}, REF_FALL {refs[0] / 256:.1f} "
          f"taps a half clock; a tick {TICK_PS:.1f} ps")
    print("by phase: 16 bins of 16 ticks, mean residual in ticks")
    report("chip", judge(test, lambda lv, c: raw_offset(c, refs[lv])))
    report("table", judge(test, lambda lv, c: tab[(lv, c >> 8)][c & 0xFF]))
    print(f"widest codes: {widest(tab)}")
    if args.svg:
        global BINS
        BINS = 64
        figure(args.svg, judge(test, lambda lv, c: raw_offset(c, refs[lv])),
               judge(test, lambda lv, c: tab[(lv, c >> 8)][c & 0xFF]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
