#!/usr/bin/env python3
"""margin.py - How far off a UART can be before the Pico stops reading it: the chip sends bytes
at bauds a little off the Pico's, in fine steps, and counts the bytes that come back wrong.

programs/uart/uart_tx.asm drives pio 4 (Tang Nano pin 31, wired to the Pico's GP9, UART1's
receive pin: the u command of board/pico/main.py). Its bit is a number of ticks, so the baud
moves in steps of 2 ticks (0.03 % at 921600 baud on the 27 MHz Tang Nano), on average: the FPGA
puts each edge on the clock, up to 37 ns (3.4 % of a bit) from its place. Each step
sends random bytes, 0x00 and 0xFF among them (a byte of 0x00 has no edge from its start bit to
its stop bit: the receiver's longest run on its own clock).

The window where every byte arrives is the receiver's tolerance, read from the baud the Pico
really runs at: its divider makes 921600 asked 923077 on a 48 MHz UART clock (board/baud.py).
The Pico's UART counts 16 ticks a bit: it finds the start bit's edge up to a tick late and then
samples each bit at its middle, the stop bit last, 9.5 bits on. A window off centre by c says
it samples late by -9.5 c bits: a faster sender ends the stop bit before the late sample (the
gentle side: only the bytes whose start it found late fail), a slower one is still in the last
data bit.

    python3 board/margin.py                  # 921600 baud, -7 % to +7 % in 0.25 % steps
    python3 board/margin.py 115200 --step 0.1

Nothing is written.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from baud import divided
from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

PIN = 4                   # pio 4, Tang Nano pin 31, wired to GP9
BYTES = 64                # a burst, inside the TX FIFO


class Rig:
    def __init__(self, port: str, hz: int, clock_hz: float) -> None:
        board = Board(Serial(port), hz)
        self.port = board.port
        self.host = Host(board)
        self.ticks = clock_hz * 256                      # ticks a second
        src = (ROOT / "programs/uart/uart_tx.asm").read_text()
        for a, b in ((".set_pins 0 1", f".set_pins {PIN} 1"), (".out_pins 0", f".out_pins {PIN}"),
                     (".timed_out 0", f".timed_out {PIN}")):
            src = src.replace(a, b)
        self.program = assemble(src)
        self.ask("x")

    def ask(self, *words) -> str:
        line = " ".join(str(w) for w in words)
        answer = self.port.ask(line)
        if not answer.startswith("r"):
            raise IOError(f"Pico: {line[:40]!r} -> {answer[:80]!r}")
        return answer[1:].strip()

    def errors(self, baud: float, data: bytes) -> int:
        """The bytes of `data`, sent at `baud`, that the Pico did not read back right."""
        bit = self.ticks / baud
        unit = max(1, (int(bit) >> 16).bit_length())     # X fits in 16 bits; uart_tx: U >= 1
        self.host.write(0, CTRL, 0x10)
        self.host.load(0, self.program, unit=unit, x=round(bit / 2 ** unit))
        self.host.start(0b01)
        self.ask("ur")                                   # empty the Pico's buffer
        got = b""
        for k in range(0, len(data), BYTES):
            self.host.push(0, data[k:k + BYTES])
            while self.host.tx_level(0):
                pass
            got += bytes.fromhex(self.ask("ur"))
        got += bytes.fromhex(self.ask("ur"))
        return sum(a != b for a, b in zip(data, got)) + abs(len(data) - len(got))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("baud", nargs="?", type=int, default=921_600)
    ap.add_argument("--span", type=float, default=7.0, help="percent off, each way")
    ap.add_argument("--step", type=float, default=0.25, help="percent")
    ap.add_argument("--bytes", type=int, default=256, help="bytes a step")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    ap.add_argument("--peri-hz", type=float, default=48e6, help="the Pico's UART clock")
    args = ap.parse_args()
    rnd = random.Random(1)
    data = bytes([0x00, 0xFF] * 8 + [rnd.randrange(256) for _ in range(args.bytes - 16)])
    rig = Rig(args.port, args.hz, args.clock_hz)
    rig.ask("u", args.baud)
    n = round(args.span / args.step)
    good = []
    print(f"  off      baud      wrong bytes of {len(data)}")
    try:
        for k in range(-n, n + 1):
            off = k * args.step
            baud = args.baud * (1 + off / 100)
            bad = rig.errors(baud, data)
            if bad == 0:
                good.append(off)
            print(f"{off:+6.2f} %  {baud:9.0f}  {bad:4d}  {'#' * round(40 * bad / len(data))}",
                  flush=True)
    finally:
        rig.ask("x")
    if not good:
        print("\nno step got every byte through: is pin 31 wired to GP9?")
        return 1
    real = divided(args.baud, int(args.peri_hz))
    lo, hi = ((1 + x / 100) * args.baud / real - 1 for x in (min(good), max(good)))
    mid = (lo + hi) / 2
    print(f"\nEvery byte through from {min(good):+.2f} % to {max(good):+.2f} % of {args.baud}; "
          f"the Pico runs at {real:.0f} (its divider),\nso from {lo * 100:+.2f} % to "
          f"{hi * 100:+.2f} % of its own baud. The middle, {mid * 100:+.2f} %, says it samples "
          f"each bit {-9.5 * mid:.3f} bit\n({-9.5 * mid * 16:.1f} of its 16 ticks) after the "
          f"bit's middle.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
