#!/usr/bin/env python3
"""latency.py - How long the Pico takes to answer an edge, timed by the chip (skew/echo.asm).

The chip drives pio 4 (Tang Nano pin 31, wired to the Pico's GP9); a PIO state machine on the
Pico copies GP9 to GP8 every cycle (mov pins, pins: the e command of board/pico/main.py), and
GP8 comes back on pio 5 (pin 41, channel A). echo.asm times each answer from the edge on its own
pad, so the chip's output delay is not in it: what is left is the wire and the Pico.

The Pico's input passes a synchronizer of two flip-flops on its system clock (150 MHz), and the
state machine copies on its own clock: an edge waits up to a cycle to be seen, so the answers
spread over one cycle of the state machine's clock (6.7 ns at 150 MHz, 33 ns at 30 MHz), and
with the synchronizer bypassed they come two system clocks (13.3 ns) sooner. The chip and the
Pico do not share a clock, so the edges fall at every phase of it. The spread is between the
2nd and the 98th percentile: the FPGA's delay lines read some instants coarser than others.

    python3 board/latency.py              # PIO clocks of 150, 75 and 30 MHz
    python3 board/latency.py 150 50 10    # those, in MHz

Nothing is written.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

WORDS = 128               # a burst: 64 rising and 64 falling edges, inside the 133-word RX FIFO


class Rig:
    def __init__(self, port: str, hz: int) -> None:
        board = Board(Serial(port), hz)
        self.port = board.port
        self.host = Host(board)
        self.program = assemble((ROOT / "programs/skew/echo.asm").read_text())
        self.pins = dict(set_base=4, pin_mask=1 << 4, tick_pins=0x1000 | 4 << 8 | 0x10 | 5)
        self.ask("x")

    def ask(self, *words) -> str:
        line = " ".join(str(w) for w in words)
        answer = self.port.ask(line)
        if not answer.startswith("r"):
            raise IOError(f"Pico: {line[:40]!r} -> {answer[:80]!r}")
        return answer[1:].strip()

    def answers(self, pio_hz: int, bypass: bool, bursts: int) -> tuple[list[int], int]:
        """The answer times in ticks, the Pico's system clock."""
        sys_hz = int(self.ask("e", pio_hz, *(["b"] if bypass else [])))
        got = []
        for _ in range(bursts):
            self.host.write(0, CTRL, 0x10)
            self.host.load(0, self.program, **self.pins)          # out on pio 4, not echo.asm's 2
            self.host.start(0b01)
            self.host.wait_rx(0, WORDS, 2000)
            words = self.host.drain(0)
            if len(words) < WORDS:
                raise IOError(f"{len(words)} answers for {WORDS}: pin 31 to GP9, GP8 to pin 41?")
            got += words
        return got, sys_hz


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mhz", nargs="*", type=float, default=(150, 75, 30), help="PIO clocks")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    ap.add_argument("--bursts", type=int, default=10, help="bursts of 128 answers per row")
    args = ap.parse_args()
    ns = 1e9 / (args.clock_hz * 256)                     # a tick
    rig = Rig(args.port, args.hz)
    rows = [(args.mhz[0], True)] + [(m, False) for m in args.mhz]
    print("  PIO clock  synchronizer   mean      spread    one PIO cycle")
    means = {}
    try:
        for mhz, bypass in rows:
            got, sys_hz = rig.answers(int(mhz * 1e6), bypass, args.bursts)
            got.sort()
            mean = sum(got) / len(got) * ns
            spread = (got[len(got) * 98 // 100] - got[len(got) * 2 // 100]) * ns
            means[bypass] = means.get(bypass, mean)
            print(f"  {mhz:5.0f} MHz  {'bypassed' if bypass else 'on':>10}  {mean:6.1f} ns  "
                  f"{spread:6.1f} ns  {1e3 / mhz:7.1f} ns", flush=True)
    finally:
        rig.ask("x")
    saved = means[False] - means[True]
    print(f"\nThe synchronizer costs {saved:.1f} ns: {saved * sys_hz / 1e9:.1f} cycles of the "
          f"Pico's {sys_hz / 1e6:.0f} MHz system clock (2 expected).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
