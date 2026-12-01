#!/usr/bin/env python3
"""pin_skew.py - The skew between the chip's pio pins, the Pico's GP8-GP15 moving in one store
(SIO GPIO_OUT_SET, then GPIO_OUT_CLR) as the source. bench_check's skew program times pio 0 on
channel A and pio q on B, then the two swapped: half their difference is pio q's edge against
pio 0's, averaged over the two channels' routes, with the channels' own offset cancelled; half
their sum is that offset plus the difference of the routes, so it moves with the pin. Each edge
the mean of N, rise and fall apart; the stores fall at random phases of the chip's clock, so
the input's INL (reference_edges.py) averages away.

What is measured is the whole path: the Pico's pads, the wires, the FPGA's pins and routing to
the delay lines, at one threshold.

    python3 board/pin_skew.py             # the Pico on /dev/ttyACM0
"""

from __future__ import annotations

import argparse
import contextlib
import statistics
import sys

from board import Board, Serial
from bench_check import SKEW, TICK_NS, regs
from loopback import release
from peripherals import Pico
from asm import assemble                                 # noqa: E402  (board put it on the path)
from host import Host                                    # noqa: E402


def edges(host: Host, pico: Pico, r: dict, a: int, b: int, n: int) -> dict[str, list[int]]:
    """E_B - E_A in ticks for n rises and n falls of all eight pins, A on pio a, B on pio b."""
    pico.ask("g", "ff", "00")                            # outputs, low
    host.load(0, assemble(SKEW), tick_pins=0x1000 | b << 8 | 0x10 | a)
    host.start(0b01)
    got: dict[str, list[int]] = {"rise": [], "fall": []}
    for _ in range(n):
        for edge, reg in (("rise", r["set"]), ("fall", r["clr"])):
            pico.ask("m", f"{reg:x}", "ff00")
            if not host.wait_rx(0, 1, 300):
                raise RuntimeError(f"pio {a} and {b}, {edge}: no edge pair timed")
            got[edge].append(host.pop(0)[0] - 256)
    host.start(0)
    pico.ask("x")
    return got


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="the bridge's SCLK")
    ap.add_argument("-n", type=int, default=300, help="edges of each polarity a pair and way")
    args = ap.parse_args()
    board = Board(Serial(args.port), args.hz)
    host, pico = Host(board), Pico(board)
    try:
        pico.ask("x")
        release(host)
        r = regs(pico)
        print(f"the Pico: MicroPython {pico.ask('pv')}; {args.n} edges of each polarity a pair "
              f"and way; ns, mean +- standard error")
        print(f"{'pio':>4} {'rise skew':>16} {'fall skew':>16} {'A-B offset (rise, fall)':>26}")
        for q in range(1, 8):
            d1, d2 = edges(host, pico, r, 0, q, args.n), edges(host, pico, r, q, 0, args.n)
            row = []
            for e in ("rise", "fall"):
                m1, m2 = statistics.mean(d1[e]), statistics.mean(d2[e])
                se = (statistics.variance(d1[e]) / len(d1[e]) + statistics.variance(d2[e]) / len(d2[e])) ** .5 / 2
                row.append(((m1 - m2) / 2 * TICK_NS, se * TICK_NS, (m1 + m2) / 2 * TICK_NS))
            print(f"{q:4d} " + " ".join(f"{s:+8.3f} +- {e:.3f}" for s, e, _ in row)
                  + f"   {row[0][2]:+7.3f} {row[1][2]:+7.3f}", flush=True)
    finally:
        pico.ask("x")
        with contextlib.suppress(IOError, OSError):
            release(host)
    return 0


if __name__ == "__main__":
    sys.exit(main())
