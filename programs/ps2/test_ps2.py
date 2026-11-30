#!/usr/bin/env python3
"""PS/2 host against a reference PS/2 keyboard: scan codes received with their parity checked
on the chip (a 1-bit CRC), a command sent with tick-exact inhibit, request to send, parity and
the device's ACK, and the keyboard's 0xFA answer; sub-clock edges and 50 MHz default inhibit
verified with bench.ticks() (zero late writes or event overruns).
Not covered: timeouts (a device that stops clocking stalls the host until it is reset), clock
rates other than 12.5 kHz."""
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

    def test_clk_rise_glitch_rx(self):
        """A 25-40 ns fall/rise glitch pair across different half-clocks after CLK rises must
        not be taken as a bit while receiving (start, data, parity, stop, and multi-rise)."""
        keys = [0x1C, 0xA5]
        # 1-based CLK rises: 1 start, 2..9 data, 10 parity, 11 stop; 12..22 second key (22 clean).
        cases = [
            ("start", [1], (380, 8)),
            ("data", [4], (380, 8)),
            ("parity", [10], (378, 10)),
            ("stop", [11], (380, 8)),
            ("multi", [1, 4, 10, 11, 15], (380, 8)),
        ]
        for name, rises, pulse in cases:
            with self.subTest(pos=name):
                bench = setup(Ps2Device(CLK, DATA, keys, glitch=rises, glitch_pulse=pulse))
                bench.run(len(keys) * 1300)
                sm = bench.chip.sms[0]
                self.assertEqual(bench.errors(), [])
                self.assertFalse(sm.late)
                self.assertFalse(sm.overrun)
                self.assertEqual([frame(w) for w in bench.received[0]], [(k, 0) for k in keys])
                clk_rises = [t for t, lv in bench.ticks(CLK) if lv == 1]
                self.assertEqual(len(clk_rises), 22 + len(rises), "glitch rise(s) actually occurred")

    def test_clk_rise_glitch_tx(self):
        """A 25-40 ns fall/rise glitch pair across different half-clocks after CLK rises must
        not slip a host command or its ACK (RTS, data, parity, before ACK, after ACK, answer)."""
        # 1-based CLK rises: 1 RTS, 2..9 data, 10 parity, 11 stop (before ACK), 12 ACK,
        # 13..23 0xFA answer (23 clean rises).
        cases = [
            ("rts", [1], (380, 8)),
            ("data", [3], (380, 8)),
            ("parity", [10], (378, 10)),
            ("before_ack", [11], (380, 8)),
            ("after_ack", [12], (380, 8)),
            ("answer", [14], (380, 8)),
            ("multi", [1, 3, 10, 11, 12, 14, 23], (378, 10)),
        ]
        for name, rises, pulse in cases:
            with self.subTest(pos=name):
                dev = Ps2Device(CLK, DATA, glitch=rises, glitch_pulse=pulse)
                bench = setup(dev)
                bench.send(0, [0xED])
                bench.run(3000)
                sm = bench.chip.sms[0]
                self.assertEqual(bench.errors(), [])
                self.assertFalse(sm.late)
                self.assertFalse(sm.overrun)
                self.assertEqual(dev.received, [0xED])
                self.assertEqual(len(bench.received[0]), 2, "ACK + 0xFA answer")
                ack, answer = bench.received[0]
                self.assertEqual(ack >> 15, 0, "device ACK")
                self.assertEqual(frame(answer), (0xFA, 0), "keyboard answers 0xFA")
                clk_rises = [t for t, lv in bench.ticks(CLK) if lv == 1]
                self.assertEqual(len(clk_rises), 23 + len(rises), "glitch rise(s) actually occurred")

    def test_clk_rise_glitch_50mhz(self):
        """At 50 MHz (default .y 105us), 30-40 ns fall/rise glitches across different half-clocks
        on receive, RTS, send data, before ACK and after ACK."""
        # Receive at 50 MHz with 30 ns glitch (25 ns delay, 30 ns width) on start, data, parity, stop.
        rx_rises = [1, 4, 10, 11]
        bench = setup(Ps2Device(CLK, DATA, [0x5A], glitch=rx_rises, glitch_pulse=(320, 384), us=50),
                      y=None)
        bench.run(60_000, until=lambda: len(bench.received[0]) == 1)
        bench.run(2_000)
        sm = bench.chip.sms[0]
        self.assertEqual(bench.errors(), [])
        self.assertFalse(sm.late)
        self.assertFalse(sm.overrun)
        self.assertEqual([frame(w) for w in bench.received[0]], [(0x5A, 0)])
        self.assertEqual(len([t for t, lv in bench.ticks(CLK) if lv == 1]), 11 + len(rx_rises))

        # Send + ACK + 0xFA answer at 50 MHz with 40 ns glitch (40 ns delay, 40 ns width).
        tx_rises = [1, 3, 11, 12, 15]
        dev = Ps2Device(CLK, DATA, glitch=tx_rises, glitch_pulse=(512, 512), us=50)
        bench = setup(dev, y=None)
        bench.send(0, [0xED])
        bench.run(130_000, until=lambda: len(bench.received[0]) == 2)
        bench.run(2_000)
        sm = bench.chip.sms[0]
        self.assertEqual(bench.errors(), [])
        self.assertFalse(sm.late)
        self.assertFalse(sm.overrun)
        self.assertEqual(dev.received, [0xED])
        ack, answer = bench.received[0]
        self.assertEqual(ack >> 15, 0, "device ACK")
        self.assertEqual(frame(answer), (0xFA, 0), "keyboard answers 0xFA")
        self.assertEqual(len([t for t, lv in bench.ticks(CLK) if lv == 1]), 23 + len(tx_rises))


if __name__ == "__main__":
    unittest.main()
