#!/usr/bin/env python3
"""reference_edges.py - The chip's timed input against an independent clock: the Pico's PIO
makes pulses on GP10 (pio 0) at whole cycles of its system clock (main.py's p and pn: 1 + a
cycles high, b + 2 low), and the chip times every edge on channel A. Bursts of N pulses, each
recorded alone (the RX FIFO holds a burst).

- Gain: per burst, the rising edges' times against their cycle counts are a line; its slope is
  ticks per Pico cycle (46.08 nominal: 27 MHz x 256 / 150 MHz), the two crystals' ratio.
- Linearity: each edge's residual from its line, by where in the chip's clock the line puts it
  (its true phase, mod 256: the delay line's taps); the mean by phase bin is the input's INL.
- Jitter: the residuals' spread, and what is left after the INL: the Pico and the chip together
  (the PIO's edges are its system clock's, from a PLL; one cannot be told from the other here).
- Over spans: the same at a divided PIO clock, edges further apart.

    python3 board/reference_edges.py               # the Pico on /dev/ttyACM0
"""

from __future__ import annotations

import argparse
import contextlib
import statistics
import sys

from board import Board, Serial
from loopback import release
from peripherals import Pico
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

TICKS_PER_CYCLE = 27e6 * 256 / 150e6                     # 46.08 at the nominal clocks
TICK_PS = 1e12 / 27e6 / 256
BINS = 16                                                # phase bins of 16 ticks

# Channel A on pio 0, its times relative to the first edge; the first word is now - E0 (now's low
# 8 bits are 0, so E0's phase in the clock is -word mod 256), then each interval, as edges.asm.
PHASED = """
.program phased_edges
.unit 0
.in_pins 0
.tick_a 0
    wait event a
    time event + 0
    time x, now
    in x, 16 auto
.wrap_target
    wait event a
    time x
    in x, 16 auto
    time + x
.wrap
"""


def burst(host: Host, pico: Pico, n: int) -> tuple[int, list[int]]:
    """(the first edge's phase, every edge's time in ticks from the first) for n pulses."""
    host.write(0, CTRL, 0x10)
    host.load(0, assemble(PHASED), tick_pins=0x10, fifo_split=1)
    host.start(0b01)
    pico.ask("pn", n)
    if not host.wait_rx(0, 2 * n, 2000):
        raise RuntimeError(f"{host.rx_level(0)} of {2 * n} edges")
    first, *gaps = host.drain(0)
    host.start(0)
    t, times = 0, [0]
    for g in gaps:
        t += g
        times.append(t)
    return -first % 256, times


def fit(cycles: list[float], times: list[float]) -> tuple[float, float, list[float]]:
    slope, icept = statistics.linear_regression(cycles, times)
    return slope, icept, [t - icept - slope * c for c, t in zip(cycles, times)]


def run(host: Host, pico: Pico, div: int, a: int, b: int, n: int, bursts: int) -> dict:
    pico.ask("p", div, a, b)
    period, high = (a + b + 3) * div, (a + 1) * div
    gains, by = [], {e: [[] for _ in range(BINS)] for e in ("rise", "fall")}
    for _ in range(bursts):
        phase, times = burst(host, pico, n)
        for edge, k0, c0 in (("rise", 0, 0), ("fall", 1, high)):
            ts = times[k0::2]
            cycles = [c0 + j * period for j in range(len(ts))]
            slope, icept, res = fit(cycles, ts)
            if edge == "rise":
                gains.append(slope)
            for c, r in zip(cycles, res):               # binned by the line's phase: the true one
                by[edge][int(phase + icept + slope * c) % 256 * BINS // 256].append(r)
    return dict(gains=gains, by=by)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="the bridge's SCLK")
    ap.add_argument("--bursts", type=int, default=60)
    args = ap.parse_args()
    board = Board(Serial(args.port), args.hz)
    host, pico = Host(board), Pico(board)
    try:
        pico.ask("x")
        release(host)
        print(f"the Pico: MicroPython {pico.ask('pv')}; {args.bursts} bursts a setting; "
              f"a tick {TICK_PS:.1f} ps; nominal {TICKS_PER_CYCLE} ticks a Pico cycle")
        for div, a, b, n in ((1, 24, 22, 120), (5, 24, 22, 120), (24, 24, 22, 100)):
            got = run(host, pico, div, a, b, n, args.bursts)
            g = got["gains"]
            span = (a + b + 3) * div * (n - 1) / 150
            print(f"\nPIO clock / {div}: {(a + 1) * div} cycles high, {(b + 2) * div} low, "
                  f"{n} pulses ({span:.0f} us a burst), {sum(len(v) for e in got['by'].values() for v in e)} edges")
            ppm = (statistics.mean(g) / TICKS_PER_CYCLE - 1) * 1e6
            print(f"  gain {statistics.mean(g):.5f} ticks a cycle ({ppm:+.0f} ppm against nominal), "
                  f"sd {statistics.stdev(g) / TICKS_PER_CYCLE * 1e6:.0f} ppm between bursts")
            for edge, bins in got["by"].items():       # every bin filled: steps of the phase not
                if not all(bins):                        # a simple fraction of the clock
                    raise RuntimeError(f"{edge}: empty phase bins {[i for i, v in enumerate(bins) if not v]}")
                inl = [statistics.mean(v) for v in bins]
                allr = [r for v in bins for r in v]
                left = [r - m for v, m in zip(bins, inl) for r in v]
                print(f"  {edge}: INL by phase (ticks, {BINS} bins of {256 // BINS}): "
                      + " ".join(f"{x:+.1f}" for x in inl))
                print(f"        peak to peak {max(inl) - min(inl):.1f} ticks "
                      f"({(max(inl) - min(inl)) * TICK_PS:.0f} ps); residual sd {statistics.pstdev(allr):.2f} "
                      f"ticks ({statistics.pstdev(allr) * TICK_PS:.0f} ps), {statistics.pstdev(left):.2f} "
                      f"({statistics.pstdev(left) * TICK_PS:.0f} ps) less the INL; edges a bin "
                      f"{min(map(len, bins))}..{max(map(len, bins))}")
    finally:
        pico.ask("x")
        with contextlib.suppress(IOError, OSError):
            release(host)
    return 0


if __name__ == "__main__":
    sys.exit(main())
