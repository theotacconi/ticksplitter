#!/usr/bin/env python3
"""loopback.py - Single-SM protocol checks on a board, each looped back through the chip's own
bidirectional pads: SM 0 drives a pad and reads it back via its PAU, timed sampling, or timed
input channel A. Only the bridge's wires are needed; a logic analyzer on the pio pins sees every
line (pins in each check's docstring).

    python3 board/loopback.py                 # the Pico on /dev/ttyACM0
    python3 board/loopback.py duplex spi      # some checks only
    python3 board/loopback.py --model         # the same checks on the Python model

The rates are those of the board's 27 MHz clock (the chip's 50 MHz runs them faster).
Two-SM checks (separate uart_tx/rx, autobaud, hdlc, usb, fourb5b, sd, i2s, ethernet) have no
single-SM loopback; UART, autobaud, SPI target, I2C and edges learning run against the Pico in
board/peripherals.py.
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

from board import Board, Model, Serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test" / "shared"))
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL, GPIO, PIN_INV, STATUS             # noqa: E402
from devices import can_bits                             # noqa: E402
from host import Host                                    # noqa: E402

RELEASE = """
.program release
.pin_mask 0, 1, 2, 3, 4, 5, 6, 7
    mov pindirs, null
stop:
    jmp stop
"""

PULSE_MEASURE = """
.program pulse_measure
.unit 2                     ; 4 ticks/unit
.set_pins 0 1
.out_pins 0
.timed_out 0
.tick_a 0
.pin_mask 0

    set pins, 1             ; idle high
    set pindirs, 1
.wrap_target
    pull block              ; pulse width in 4-tick units (whole clocks: multiple of 64)
    mov x, osr
    flush a
    time now + 256          ; 4 clocks ahead (1024 ticks)
    set pins, 0 @t          ; falling edge at T_0
    time + x
    set pins, 1 @t          ; rising edge at T_0 + (X << 2)
    wait event a            ; capture falling edge -> E_0
    time event + 0          ; T = E_0
    wait event a            ; capture rising edge -> E_1
    time y                  ; Y = (E_1 - E_0) >> 2
    mov isr, y
    push block
.wrap
"""


def program(path: str):
    return assemble((ROOT / "programs" / path).read_text())


def wait(done, polls: int = 5000) -> bool:
    """Poll until done() is true; every poll is a few SPI words of chip time."""
    return any(done() for _ in range(polls))


def release(host: Host) -> None:
    """Every pio pin back to an input, open drain and inversion off: latches outlive SM reset."""
    host.write(0, CTRL, 0x10)
    host.load(0, assemble(RELEASE))
    host.start(0b01)
    host.write(0, CTRL, 0x10)
    host.write(0, GPIO, 0)
    host.write(0, PIN_INV, 0)


def differ(what: str, sent: list, got: list) -> str | None:
    if got == sent:
        return None
    k = next((i for i in range(min(len(sent), len(got))) if sent[i] != got[i]), min(len(sent), len(got)))
    return f"{what}: {len(got)} of {len(sent)} back, first difference at {k}"


def check_duplex(host: Host) -> str | None:
    """uart_duplex on pin 0 (PAU TX into pad 0, channel A + PAU RX back): 1.69 Mbaud (H = 2048
    ticks = 16 clocks/bit) and 115200 baud (H = 30000 ticks at 27 MHz)."""
    prog = program("uart/uart_duplex.asm")
    for half in (2048, 30000):
        host.write(0, CTRL, 0x10)
        host.load(0, prog, in_base=0, tick_pins=0x10, pau_half=half)
        host.start(0b01)
        data = random.Random(half).choices(range(256), k=64)
        host.push(0, data)
        host.wait_rx(0, len(data), 20000)
        error = differ(f"H={half}", data, [w >> 8 for w in host.drain(0)])
        st = host.read(0, STATUS)[0]
        if error or host.flags(0) & 1 or st & 0xC0:
            return error or f"H={half}: flags {host.flags(0):#x}, STATUS {st:#06x}"
    return None


def check_spi(host: Host) -> str | None:
    """spi_master in all 4 modes (SCK 1.69 MHz at 27 MHz, H = 8 clocks): MOSI pin 0, SCK 1,
    CS_N 2, with MISO (in_base) reading back MOSI on bidirectional pad 0."""
    prog = program("spi/spi_master.asm")
    rnd = random.Random(10)
    for mode in range(4):
        host.write(0, CTRL, 0x10)
        host.load(0, prog, in_base=0, x=mode, y=2048)
        host.start(0b01)
        data = [rnd.randrange(256) for _ in range(32)]
        host.push(0, [b << 8 for b in data])
        host.wait_rx(0, len(data), 10000)
        error = differ(f"mode {mode}", data, [w & 0xFF for w in host.drain(0)])
        st = host.read(0, STATUS)[0]
        if error or st & 0x40:
            return error or f"mode {mode}: late write/sample (STATUS {st:#06x})"
    return None


def frame_words(ident: int, data: list[int]) -> list[int]:
    bits = can_bits(ident, data)
    bits += [0] * (-len(bits) % 16)
    return [len(can_bits(ident, data))] + [sum(b << (15 - i) for i, b in enumerate(bits[k:k + 16]))
                                          for k in range(0, len(bits), 16)]


def check_can(host: Host) -> str | None:
    """can_tx on open-drain pin 2 (125 kbit/s at 27 MHz, H = 6912 * 4 ticks): PAU sends stuffed
    frames with CRC-15 and monitors every bit back on channel A. With one node, every frame must
    monitor clean (no bit error, IRQ 2 clear) and report no ACK (IRQ 1)."""
    host.load(0, program("can/can_tx.asm"), out_base=2, set_base=2, in_base=2,
              tick_pins=0x12, out_timed=0x12, open_drain_mask=1 << 2, y=6912)
    host.start(0b01)
    rnd = random.Random(8)
    frames = [(rnd.randrange(0x7F0), [rnd.randrange(256) for _ in range(rnd.randrange(9))])
              for _ in range(12)]
    frames[1] = (0x7EF, [0xFF, 0xFF])                     # long recessive runs
    for k, (ident, data) in enumerate(frames):
        host.push(0, frame_words(ident, data))
        if not wait(lambda: host.flags(0), 20000):
            return f"frame {k}: no IRQ"
        f = host.flags(0)
        if f != 0b010:
            return f"frame {k}: can_tx IRQ {f:#x} (expect 0x2: monitored ok, no ACK)"
        host.clear_flags(0)
    return None


def check_edges(host: Host) -> str | None:
    """SM 0 places timed pulses on pin 0 (20..200 whole clocks) and measures each width back on
    timed input channel A (calibrated by REF_RISE / REF_FALL)."""
    host.load(0, assemble(PULSE_MEASURE))
    host.start(0b01)
    rnd = random.Random(12)
    widths = [rnd.randrange(20, 200) * 64 for _ in range(32)]   # whole clocks in 4-tick units
    host.push(0, widths)
    if not host.wait_rx(0, len(widths), 10000):
        return f"{host.rx_level(0)} of {len(widths)} pulses measured"
    got = host.drain(0)
    bad = [(k, w, g) for k, (w, g) in enumerate(zip(widths, got)) if abs(g - w) > 64]
    if bad:
        k, w, g = bad[0]
        return f"pulse {k}: sent {w} units, measured {g} (diff {g - w})"
    st = host.read(0, STATUS)[0]
    if st & 0xC0:
        return f"STATUS flags {st:#06x} (late/overrun)"
    return None


CHECKS = [check_duplex, check_spi, check_can, check_edges]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("checks", nargs="*", help="names of checks to run (default: all)")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--model", action="store_true", help="the Python model, not the Pico")
    args = ap.parse_args()
    names = {c.__name__[6:]: c for c in CHECKS}
    unknown = set(args.checks) - set(names)
    if unknown:
        ap.error(f"unknown checks {sorted(unknown)}: {', '.join(names)}")
    host = Host(Board(Model() if args.model else Serial(args.port), args.hz))
    failed = 0
    for name, check in names.items():
        if args.checks and name not in args.checks:
            continue
        release(host)
        error = check(host)
        print(f"{'FAIL' if error else 'ok':4}  {name:9} {error or ''}".rstrip(), flush=True)
        failed += error is not None
    release(host)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
