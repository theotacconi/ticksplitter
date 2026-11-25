#!/usr/bin/env python3
"""bringup.py - First checks of a Ticksplitter chip (or the 1-SM FPGA build) through the Pico
bridge, wire by wire: the SPI lines, registers, program memory, FIFOs, HOST_IRQ, then
full-duplex UART looped back through bidirectional pad 0 (PAU TX -> pad 0 -> channel A PAU RX).
No wires besides the bridge's.

    python3 board/bringup.py                  # the Pico on /dev/ttyACM0
    python3 board/bringup.py /dev/ttyACM1 --hz 2000000
    python3 board/bringup.py --model          # the same checks on the Python model
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from board import Board, Model, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import IMEM_WORDS, assemble                     # noqa: E402  (board put it on the path)
from chip import (CRC_POLY_LO, CTRL, ID, IRQ, ISA_VERSION, OP_IMEM_RD,   # noqa: E402
                  OP_IMEM_WR, PADS_BIDIR, REF_FALL, REF_RISE, STATUS, TT_PADS, header)
from host import Host                                    # noqa: E402

ECHO = """
.program echo
    pull block
    mov isr, osr
    push block
"""


def check_id(board: Board, host: Host) -> str | None:
    ident, bidir = host.read(0, ID)[0], host.read(0, PADS_BIDIR)[0]
    want = ISA_VERSION << 12 | 1 << 8 | 0x54
    if ident != want:
        return f"ID {ident:#06x}, not {want:#06x}: MISO stuck, SCLK too fast?"
    if bidir != TT_PADS[2]:
        return f"PADS_BIDIR {bidir:#06x}"
    return None


def check_ref(board: Board, host: Host) -> str | None:
    """The reference line measures half a clock both ways: the two REFs within 25 %."""
    rise, fall = host.read(0, REF_RISE)[0], host.read(0, REF_FALL)[0]
    if not 0.8 < (rise + 1) / (fall + 1) < 1.25:
        return f"REF_RISE {rise / 256:.1f} taps, REF_FALL {fall / 256:.1f}: one bank sees the new edge?"
    return None


def check_lines(board: Board, host: Host) -> str | None:
    """Each MOSI and MISO bit both ways, in a register of SM 0."""
    for v in [1 << i for i in range(16)] + [0xFFFF ^ 1 << i for i in range(16)]:
        host.write(0, CRC_POLY_LO, v)
        got = host.read(0, CRC_POLY_LO)[0]
        if got != v:
            return f"SM 0: wrote {v:#06x}, read {got:#06x} (bits {v ^ got:#06x})"
    return None


def check_imem(board: Board, host: Host) -> str | None:
    rng = random.Random(1)
    words = [rng.randrange(1 << 16) for _ in range(IMEM_WORDS)]
    board.spi(header(OP_IMEM_WR, 0), [0, *words])
    got = board.spi(header(OP_IMEM_RD, 0), [0] * (IMEM_WORDS + 1))[2:]
    bad = [a for a in range(IMEM_WORDS) if got[a] != words[a]]
    if bad:
        a = bad[0]
        return f"SM 0: {len(bad)} words differ, at {a}: {words[a]:#06x} -> {got[a]:#06x}"
    return None


def check_irq(board: Board, host: Host) -> str | None:
    if board.host_irq:
        return "HOST_IRQ high after reset"
    host.write(0, IRQ, 0x0800)                             # set flag 3 of SM 0
    if not board.host_irq:
        return "HOST_IRQ low with a flag set (wire to the Pico?)"
    host.write(0, IRQ, 0x0008)
    if board.host_irq:
        return "HOST_IRQ stays high after the flag is cleared"
    return None


def check_echo(board: Board, host: Host) -> str | None:
    """100 words through both FIFOs (and SRAM rings) of SM 0 and its program."""
    rng = random.Random(2)
    host.load(0, assemble(ECHO))
    host.start(0b01)
    words = [rng.randrange(1 << 16) for _ in range(100)]
    host.push(0, words)
    if not host.wait_rx(0, len(words), 3000):
        return f"RX FIFO holds {host.rx_level(0)} words of {len(words)}"
    got = host.pop(0, len(words))
    bad = [i for i in range(len(words)) if got[i] != words[i]]
    if bad:
        i = bad[0]
        return f"{len(bad)} words differ, word {i}: sent {words[i]:#06x}, got {got[i]:#06x}"
    return None


def check_uart(board: Board, host: Host) -> str | None:
    """SM 0 runs uart_duplex on pin 0: PAU TX drives pad 0, channel A + PAU RX reads it back."""
    uart = ROOT / "programs" / "uart" / "uart_duplex.asm"
    host.load(0, assemble(uart.read_text()), in_base=0, tick_pins=0x10, pau_half=2048)
    host.start(0b01)
    rng = random.Random(3)
    data = [rng.randrange(256) for _ in range(32)]
    host.push(0, data)
    if not host.wait_rx(0, len(data), 5000):
        return f"{host.rx_level(0)} bytes of {len(data)} back: pin 0 loaded?"
    got = [w >> 8 for w in host.pop(0, len(data))]
    if got != data:
        return f"bytes differ: sent {bytes(data[:8]).hex()}.., got {bytes(got[:8]).hex()}.."
    if host.flags(0) & 1:
        return "framing error flagged"
    st = host.read(0, STATUS)[0]
    if st & 0xC0:
        return f"STATUS flags {st:#06x} (late/overrun)"
    return None


CHECKS = [check_id, check_ref, check_lines, check_imem, check_irq, check_echo, check_uart]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("port", nargs="?", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--model", action="store_true", help="the Python model, not the Pico")
    args = ap.parse_args()
    board = Board(Model() if args.model else Serial(args.port), args.hz)
    host = Host(board)
    failed = 0
    for check in CHECKS:
        host.write(0, CTRL, 0x10)                          # stop and reset SM 0
        error = check(board, host)
        name = check.__name__[6:]
        print(f"{'FAIL' if error else 'ok':4}  {name:6} {error or ''}".rstrip())
        failed += error is not None
        if error and check is check_id:
            break                                          # nothing else can work
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
