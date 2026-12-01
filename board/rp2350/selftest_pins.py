"""selftest_pins.py - programs/selftest from the demo board's RP2350 (MicroPython): on each
bidirectional pin, the four runs board/selftest_run.py makes (X = 0, 64, 128, 192: every
fraction, both polarities), then every pin an input again. Prints a JSON line per pin,
{"pin": p, "runs": {"0": [128 words], ...}}; on the PC, `python3 board/selftest_run.py --words
<that output>` fits them. Nothing must drive the pins meanwhile.

    from ticksplitter import Chip
    import selftest_pins
    selftest_pins.main(Chip(spi, cs))
"""

import json

from ticksplitter import STATUS, load_image

X = 0x12                                  # SM register X (sim/model/chip.py)
RUNS = (0, 64, 128, 192)


def run(chip, pin):
    """The words of a pin's four runs."""
    image = load_image("images/selftest_%d.json" % pin)
    runs = {}
    for x in RUNS:
        chip.load(image)
        chip.write(0, X, x)
        chip.start(1)
        if not chip.wait_rx(0, 128, 20000):
            raise RuntimeError("pin %d: %d of 128 words" % (pin, chip.rx_level(0)))
        runs[str(x)] = chip.drain(0)
        if chip.read(0, STATUS)[0] & 0xC0:
            raise RuntimeError("pin %d: late or overrun" % pin)
    return runs


def main(chip, pins=range(8)):
    try:
        for pin in pins:
            print(json.dumps({"pin": pin, "runs": run(chip, pin)}))
    finally:
        chip.load(load_image("images/release.json"))
