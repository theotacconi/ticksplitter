#!/usr/bin/env python3
"""SWD host (1.6 MHz exact, fractional 31.25 clocks/cycle, timed SWCLK/SWDIO) against a reference
ADIv5 target: DP / AP reads and writes, ACK (OK, WAIT and FAULT), read parity, write parity computed on the chip, no
contention on SWDIO around the turnarounds, every SWCLK half-period exact to a tick (4000 ticks,
0 ppm) across all transactions with no late writes. sigrok's SWD decoder reads the same requests,
ACKs and data, with no parity error."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import SwdTarget                            # noqa: E402
from sigrok import swd as sigrok_swd                     # noqa: E402

CLK, DIO = 0, 1  # pins as in the program
DPIDR = 0x0BC11477
HALF_TICKS = 4000                                        # 312.5 ns = 15.625 clocks -> 1.6 MHz exact


def request(ap, rnw, addr):
    a2, a3 = addr >> 2 & 1, addr >> 3 & 1
    bits = [1, ap, rnw, a2, a3, (ap + rnw + a2 + a3) % 2, 0, 1]
    return sum(b << i for i, b in enumerate(bits))


def write(ap, addr, value):
    return [request(ap, 0, addr), value & 0xFFFF, value >> 16]


class Swd(unittest.TestCase):

    def test_reads_and_writes(self):
        bench = Bench()
        bench.load(0, (HERE / "swd.asm").read_text())
        target = bench.add(SwdTarget(CLK, DIO, {(0, 0x0): DPIDR}))
        bench.send(0, [request(0, 1, 0x0)] + write(1, 0x4, 0xCAFE1234) + [request(1, 1, 0x4)]
                   + write(0, 0x4, 0x50000000) + [request(0, 1, 0x4)])
        bench.start(1)
        bench.run(8000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
        # Every SWCLK half-period across all 5 transactions is exact to a tick (0 ppm)
        clk_edges = [t for t, _ in bench.ticks(CLK)]
        self.assertGreater(len(clk_edges), 400)
        halves = [b - a for a, b in zip(clk_edges, clk_edges[1:])]
        self.assertEqual(halves, [HALF_TICKS] * (len(clk_edges) - 1), "exact 1.6 MHz SWCLK")
        self.assertEqual(target.log, [("r", 0, 0x0, DPIDR), ("w", 1, 0x4, 0xCAFE1234),
                                      ("r", 1, 0x4, 0xCAFE1234), ("w", 0, 0x4, 0x50000000),
                                      ("r", 0, 0x4, 0x50000000)])
        words = bench.received[0]
        reads = [words[0:4], words[5:9], words[10:14]]   # ACK, data lo, data hi, parity
        for (ack, lo, hi, par), value in zip(reads, [DPIDR, 0xCAFE1234, 0x50000000]):
            self.assertEqual(ack >> 13, 0b001, "ACK OK")
            self.assertEqual(lo | hi << 16, value)
            self.assertEqual(par >> 15, bin(value).count("1") % 2)
        self.assertEqual([words[4] >> 13, words[9] >> 13], [1, 1], "write ACKs")
        self.assertEqual(sigrok_swd(bench, CLK, DIO),
                         ["IDCODE", "OK", "0x0bc11477", "W AP4", "OK", "0xcafe1234", "R AP4", "OK",
                          "0xcafe1234", "W CTRL/STAT", "OK", "0x50000000", "R CTRL/STAT", "OK",
                          "0x50000000"], "sigrok")

    def test_other_rates(self):
        """.unit 5 and 6 (800 and 400 kHz): the same transactions, no late write, every SWCLK
        half-period exact."""
        for unit in (5, 6):
            with self.subTest(unit=unit):
                bench = Bench()
                bench.load(0, (HERE / "swd.asm").read_text(), unit=unit)
                target = bench.add(SwdTarget(CLK, DIO, {(0, 0x0): DPIDR}))
                bench.send(0, [request(0, 1, 0x0)] + write(1, 0x4, 0xCAFE1234) + [request(1, 1, 0x4)])
                bench.start(1)
                bench.run(4000 << max(0, unit - 4))
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
                clk_edges = [t for t, _ in bench.ticks(CLK)]
                self.assertEqual({b - a for a, b in zip(clk_edges, clk_edges[1:])},
                                 {HALF_TICKS << unit >> 4})
                self.assertEqual(target.log, [("r", 0, 0x0, DPIDR), ("w", 1, 0x4, 0xCAFE1234),
                                              ("r", 1, 0x4, 0xCAFE1234)])

    def test_wait_and_fault(self):
        """A write answered WAIT (its data dropped from the TX FIFO, no data phase) then sent
        again, a read answered FAULT, then reads and writes go on."""
        bench = Bench()
        bench.load(0, (HERE / "swd.asm").read_text())
        target = bench.add(SwdTarget(CLK, DIO, {(0, 0x0): DPIDR},
                                     acks=[SwdTarget.WAIT, SwdTarget.OK, SwdTarget.FAULT]))
        bench.send(0, write(1, 0x4, 0x12345678) + write(1, 0x4, 0x12345678) + [request(0, 1, 0x0)]
                   + [request(1, 1, 0x4)])
        bench.start(1)
        bench.run(6000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
        self.assertEqual(target.log, [("wait", 1, 0x4, None), ("w", 1, 0x4, 0x12345678),
                                      ("fault", 0, 0x0, None), ("r", 1, 0x4, 0x12345678)])
        words = bench.received[0]
        self.assertEqual([w >> 13 for w in words[:3]], [0b010, 0b001, 0b100], "ACKs WAIT, OK, FAULT")
        self.assertEqual(words[3] >> 13, 0b001)
        self.assertEqual(words[4] | words[5] << 16, 0x12345678)
        self.assertEqual(len(words), 7)
        clk_edges = [t for t, _ in bench.ticks(CLK)]
        halves = [b - a for a, b in zip(clk_edges, clk_edges[1:])]
        self.assertEqual(set(halves) - {HALF_TICKS}, set(), "exact 1.6 MHz SWCLK")

    def test_line_reset_first(self):
        """A target fresh from power-up answers nothing until a line reset: the JTAG-to-SWD
        switch as raw sequences (50+ 1s, 0xE79E, 50+ 1s, idle), then the DPIDR read; an ACK of
        0b111 (no target) skips the data phase."""
        bench = Bench()
        bench.load(0, (HERE / "swd.asm").read_text())
        target = bench.add(SwdTarget(CLK, DIO, {(0, 0x0): DPIDR}, acks=[SwdTarget.OK, 0b111], reset=True))
        ones = [0xFFFF] * 4
        switch = [(len(ones) * 2 + 2 - 1) << 8] + ones + [0xE79E] + ones + [0x0000]
        bench.send(0, switch + [request(0, 1, 0x0)] + [request(0, 1, 0x0)] + [request(0, 1, 0x0)])
        bench.start(1)
        bench.run(9000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
        # the first line reset unlocks it inside 0xE79E, which it takes for a bad request; the
        # second one unlocks it for good
        self.assertEqual(target.log, [("reset",), ("lockout",), ("reset",), ("r", 0, 0x0, DPIDR),
                                      ("error", 0, 0x0, None), ("r", 0, 0x0, DPIDR)])
        words = bench.received[0]
        self.assertEqual([words[0] >> 13, words[1] | words[2] << 16], [0b001, DPIDR])
        self.assertEqual([words[4] >> 13, words[5] >> 13], [0b111, 0b001], "0b111: no data phase")
        self.assertEqual(words[6] | words[7] << 16, DPIDR)


if __name__ == "__main__":
    unittest.main()
