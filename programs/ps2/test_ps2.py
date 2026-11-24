#!/usr/bin/env python3
"""PS/2 host against a reference PS/2 keyboard: scan codes received with their parity checked
on the chip (a 1-bit CRC), a command sent with tick-exact inhibit, request to send, parity and
the device's ACK, and the keyboard's 0xFA answer; sub-clock edges and 50 MHz default inhibit
verified with bench.ticks() (zero late writes or event overruns)."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, EdgeScript                      # noqa: E402
from devices import Ps2Device, ps2_bits                  # noqa: E402

DATA, CLK = 2, 3                                         # pins as in the program
Y_1MHZ = 105 * 256 >> 6                                  # 105 us at 1 MHz (U = 6 -> 64 ticks/unit)


def setup(device=None, y=Y_1MHZ):
    bench = Bench(pullups=1 << DATA | 1 << CLK)
    cfg = {} if y is None else {"y": y}
    bench.load(0, (HERE / "ps2_host.asm").read_text(), **cfg)
    if device:
        bench.add(device)
    bench.start(1)
    return bench


def frame(word):
    return word >> 6 & 0xFF, word & 1                    # data, parity error


class Ps2Host(unittest.TestCase):

    def test_scan_codes(self):
        keys = [0x1C, 0xF0, 0x1C, 0x5A, 0x00, 0xFF]      # 'A' pressed and released, Enter, ...
        bench = setup(Ps2Device(CLK, DATA, keys))
        bench.run(len(keys) * 1200)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([frame(w) for w in bench.received[0]], [(k, 0) for k in keys])

    def test_parity_error(self):
        bench = setup(Ps2Device(CLK, DATA, [0x1C, 0x32], bad_parity={1}))
        bench.run(2500)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([frame(w) for w in bench.received[0]], [(0x1C, 0), (0x32, 1)])

    def test_command_and_answer(self):
        dev = Ps2Device(CLK, DATA)
        bench = setup(dev)
        bench.send(0, [0xED])                            # set LEDs
        bench.run(3000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual(dev.received, [0xED])
        ack, answer = bench.received[0]
        self.assertEqual(ack >> 15, 0, "device ACK")
        self.assertEqual(frame(answer), (0xFA, 0), "keyboard answers 0xFA")
        # Inhibit timing exact to the tick: CLK low for Y + 16 units (105 + 4 = 109 us), DATA falls at +105 us
        clk_ticks = bench.ticks(CLK)
        dat_ticks = bench.ticks(DATA)
        self.assertEqual((clk_ticks[0][1], clk_ticks[1][1]), (0, 1))
        self.assertEqual(dat_ticks[0][0] - clk_ticks[0][0], Y_1MHZ * 64, "inhibit before DATA low exact to a tick")
        self.assertEqual(clk_ticks[1][0] - clk_ticks[0][0], (Y_1MHZ + 16) * 64, "CLK inhibit exact to a tick")

    def test_50mhz_inhibit_and_subclock_rx(self):
        """Default 50 MHz inhibit (105 us = 1,344,000 ticks) exact to a tick, plus sub-clock CLK RX."""
        bench = setup(None, y=None)                      # default .y 105us at 50 MHz
        bench.send(0, [0xAA])
        bench.run(6000)                                  # 120 us at 50 MHz
        self.assertFalse(bench.chip.sms[0].late)
        clk_ticks = bench.ticks(CLK)
        dat_ticks = bench.ticks(DATA)
        self.assertEqual(dat_ticks[0][0] - clk_ticks[0][0], 21000 * 64, "50 MHz 105 us inhibit exact to a tick")
        self.assertEqual(clk_ticks[1][0] - clk_ticks[0][0], (21000 + 16) * 64, "RTS edge exact to a tick")

        # Sub-clock CLK falling edges at fractional ticks (50.3 clocks/bit, 137 ticks offset)
        steps = []
        t = 100 * 256 + 137
        for b in ps2_bits(0x5A):
            dat = None if b else 0
            steps += [(t, {DATA: dat}), (t + 20 * 256, {CLK: 0, DATA: dat}), (t + 60 * 256, {CLK: None, DATA: dat})]
            t += 80 * 256 + 77
        steps.append((t, {CLK: None, DATA: None}))
        bench = setup(EdgeScript(steps))
        bench.run(1200)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([frame(w) for w in bench.received[0]], [(0x5A, 0)])


if __name__ == "__main__":
    unittest.main()
