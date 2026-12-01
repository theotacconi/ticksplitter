"""power_on.py - the chip's first power-on from the demo board's RP2350 (MicroPython), step by
step: each check prints ok or FAIL with what it read, and the first FAIL stops. Then the
self-test on every bidirectional pin (selftest_pins.py) and a last JSON line with the clock and
REF, for `board/selftest_run.py --words <output> --json m.json` and `test/silicon/compare.py
m.json` on the PC. board/POWER_ON.md says what comes before and after.

    import power_on
    power_on.main(Chip(spi, cs), 50_000_000)
"""

import json

import selftest_pins
from ticksplitter import CTRL, ID, OP_IMEM_RD, OP_IMEM_WR, PINS_OE, REF_FALL, REF_RISE, header

PADS_OUT, TICK_CFG = 0x27, 0x2A           # sim/model/chip.py
WORDS = [0xE205, 0xE303, 0x8082, 0x0003]  # set x, 5; set y, 3; mov isr, x; jmp 3


def hexed(v):
    return [hexed(w) for w in v] if isinstance(v, list) else "%#06x" % v if type(v) is int else v


def check(what, got, want):
    print("%-4s %-22s %s" % ("ok" if got == want else "FAIL", what,
                             hexed(got) if got == want else "%s, not %s" % (hexed(got), hexed(want))))
    if got != want:
        raise SystemExit(1)


def main(chip, clock_hz):
    check("ID (SPI, reset, clock)", chip.read(0, ID)[0], 0x1154)
    check("pads after reset", chip.read(0, PADS_OUT, 3), [0xFCFF, 0xF8FF, 0x00FF])
    check("outputs after reset", chip.read(0, PINS_OE)[0], 0xFC00)
    check("placers' gain", chip.read(0, TICK_CFG)[0], 0xC080)
    chip.write(0, CTRL, 0x10)
    chip.xfer([header(OP_IMEM_WR), 0] + WORDS)
    check("IMEM from 0", chip.xfer([header(OP_IMEM_RD), 0, 0, 0, 0, 0])[2:], WORDS)
    check("IMEM from 2", chip.xfer([header(OP_IMEM_RD), 2, 0, 0])[2:], WORDS[2:])
    rise, fall = chip.read(0, REF_RISE, 2)
    check("REF measured", rise > 0 and fall > 0, True)
    print("     taps a clock      %.1f (test/silicon/compare.py judges it)" % ((rise + fall + 768) / 256))
    selftest_pins.main(chip)
    print(json.dumps({"clock_hz": clock_hz, "ref_rise": rise, "ref_fall": fall}))
