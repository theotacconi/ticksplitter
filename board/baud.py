#!/usr/bin/env python3
"""baud.py - The Pico's real UART baud, from the edges the chip times (programs/logic/edges.asm).

The Pico's UART1 TX (GP8) sends bursts of 0x55 at each baud asked: a square wave, an edge every
bit. edges.asm on channel A (pio 5, the wire of board/cable.py) pushes the interval between
consecutive edges in ticks and carries the remainder, so a burst's intervals add up to its span
within a tick. Their mean is the bit, against the FPGA's clock.

The Pico divides its UART clock (clk_peri) by 16 * (IBRD + FBRD / 64), as pico-sdk's
uart_set_baudrate rounds it: most bauds come out a little off, and MicroPython reports the baud
asked. The table shows each baud as the chip measured it, as the divider makes it, and their
difference: a few ppm for every baud (the two boards' crystals) when the guess at clk_peri is
right, hundreds when it is not (try --peri-hz 150e6, the RP2350's system clock). Its last column
is the bits' lengths in clk_peri periods: a fractional divider makes them uneven, 55 and 56
periods three to one at 870000 baud, and every bit falls on that grid.

    python3 board/baud.py                    # the default bauds
    python3 board/baud.py 870000 950000      # those
    python3 board/baud.py --peri-hz 150e6    # another guess at the Pico's UART clock

Nothing is written.
"""

from __future__ import annotations

import argparse
import collections
import sys
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

PIN = 5                   # channel A: pio 5, FPGA pin 41, wired to GP8
BYTES = 12                # a burst: 120 edges, 119 intervals, inside the 133-word RX FIFO
BAUDS = (115_200, 460_800, 870_000, 921_600, 950_000, 1_000_000, 2_500_000)


def divided(baud: int, peri_hz: int) -> float:
    """The baud the Pico's UART runs at when asked for `baud` (pico-sdk uart_set_baudrate)."""
    div = 8 * peri_hz // baud + 1
    ibrd, fbrd = div >> 7, (div & 0x7F) >> 1
    return 4 * peri_hz / (64 * ibrd + fbrd)


class Rig:
    def __init__(self, port: str, hz: int) -> None:
        board = Board(Serial(port), hz)
        self.port = board.port
        self.host = Host(board)
        src = (ROOT / "programs/logic/edges.asm").read_text().replace(".tick_a 0", f".tick_a {PIN}")
        self.program = assemble(src)
        self.ask("x")

    def ask(self, *words) -> str:
        line = " ".join(str(w) for w in words)
        answer = self.port.ask(line)
        if not answer.startswith("r"):
            raise IOError(f"Pico: {line[:40]!r} -> {answer[:80]!r}")
        return answer[1:].strip()

    def burst(self, baud: int) -> list[int]:
        """One burst of 0x55 at `baud`: its 119 intervals in ticks, the first a low pulse."""
        self.ask("u", baud)
        time.sleep(0.002)
        self.host.write(0, CTRL, 0x10)
        self.host.load(0, self.program)                  # anew: the first edge anchors T
        self.host.start(0b01)
        self.ask("ut", "55" * BYTES)
        words = 10 * BYTES                               # the pin levels, then 119 intervals
        self.host.wait_rx(0, words, 2000)
        time.sleep(0.002)
        got = self.host.drain(0)
        if len(got) != words or not got[0] >> PIN & 1:
            raise IOError(f"{len(got)} words for {words}, first {got[:1]}: GP8 not on pin 41?")
        return got[1:]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("bauds", nargs="*", type=int, default=BAUDS)
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    ap.add_argument("--peri-hz", type=float, default=48e6, help="the Pico's UART clock")
    ap.add_argument("--bursts", type=int, default=20, help="bursts per baud")
    args = ap.parse_args()
    tick_s = 1 / (args.clock_hz * 256)
    rig = Rig(args.port, args.hz)
    print("   asked     measured   vs asked   divider gives   vs divider   bits, in clk_peri periods")
    try:
        for baud in args.bauds:
            nominal = 1 / (baud * tick_s)                # ticks a bit
            spans, dropped = [], 0
            for _ in range(args.bursts):
                for t in rig.burst(baud):
                    if abs(t - nominal) > nominal / 4:   # a gap between bytes: not a bit
                        dropped += 1
                    else:
                        spans.append(t)
            bit = sum(spans) / len(spans)
            got = 1 / (bit * tick_s)
            want = divided(baud, int(args.peri_hz))
            periods = collections.Counter(round(t * tick_s * args.peri_hz) for t in spans)
            mix = " ".join(f"{k} ({n / len(spans):.0%})" for k, n in sorted(periods.items()))
            print(f"{baud:8d}  {got:11.1f}  {(got / baud - 1) * 1e6:+7.0f} ppm  {want:12.1f}  "
                  f"{(got / want - 1) * 1e6:+7.0f} ppm   {mix}"
                  + (f"  ({dropped} gaps)" if dropped else ""), flush=True)
    finally:
        rig.ask("x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
