#!/usr/bin/env python3
"""SPI master (one program, 4 modes, timed MOSI/SCK) judged by the reference SPI slave at 5 MHz
(5 clocks/half) and 4 MHz (6.25 clocks/half, fractional): random words both ways, CS_N around each
word, SCK idle level, MOSI setup and hold around every sampling edge, every in-word SCK half-period
exact to a tick (0 ppm) with no late writes. SPI target driven by the reference SPI master up to
1.78 MHz: random words both ways in multi-word transfers, 0xFF when the host has none, MISO
released while CS_N is high, a word cut by CS_N dropped, IRQ 0 on RX FIFO overflow, 12-bit words
by push_thresh alone; random settings inside what the target promises (SCK 0.625-1.78 MHz, CS_N
timing, word lengths). The master's transfers of several bytes under one CS_N, all modes. Two protocols on one SM (spi_log.asm): an SPI master that logs every byte
it reads on a UART through the PAU, the log's edges while CS_N is low, every byte the same on
MISO, in the RX FIFO and in the log, every log edge on the clock bit grid, from 2.5 MHz SCK to
the fastest, 2.78 MHz, with a log slower and faster than the SPI. sigrok's SPI decoder reads the
same words both ways, and its UART decoder the log.
Not covered: words other than 8 bits."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import SpiMaster, SpiSlave, UartRx         # noqa: E402
from sigrok import spi as sigrok_spi                     # noqa: E402
from sigrok import uart as sigrok_uart                   # noqa: E402
from seeds import seeded                                 # noqa: E402

MOSI, SCK, CS, MISO = 0, 1, 2, 3
CLOCK_HZ = 50_000_000


class SpiMasterTest(unittest.TestCase):

    def test_all_modes(self):
        rng = seeded(3)
        # 5 MHz (H = 1280 ticks = 5 clocks) and 4 MHz (H = 1600 ticks = 6.25 clocks, exact)
        for rate_hz, half_ticks in ((5_000_000, 1280), (4_000_000, 1600)):
            for mode in range(4):
                with self.subTest(rate_hz=rate_hz, mode=mode):
                    sent = [rng.randrange(256) for _ in range(20)]
                    reply = [rng.randrange(256) for _ in range(20)]
                    bench = Bench(pullups=1 << CS)              # CS_N pulled up on the board
                    bench.load(0, (HERE / "spi_master.asm").read_text(), x=mode, y=half_ticks)
                    slave = bench.add(SpiSlave(SCK, MOSI, MISO, mode=mode, reply=reply, cs=CS,
                                               setup=half_ticks // 256))
                    bench.send(0, [b << 8 for b in sent])
                    bench.start(1)
                    bench.run(4000)
                    self.assertEqual(slave.words, sent, "MOSI")
                    self.assertEqual([w & 0xFF for w in bench.received[0]], reply, "MISO")
                    self.assertEqual(bench.errors(), [])
                    self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
                    self.assertEqual(bench.wave(SCK)[-1], str(mode >> 1), "SCK back at CPOL")
                    cs_low = [n for lv, n in bench.runs(CS) if lv == 0]
                    self.assertEqual(len(cs_low), len(sent), "CS_N low once per word")
                    # Every in-word SCK half-period (15 intervals per 8-bit word) is exact to a tick
                    sck_edges = [t for t, _ in bench.ticks(SCK)]
                    self.assertEqual(len(sck_edges), 16 * len(sent) + (mode >> 1))
                    offset = mode >> 1                          # CPOL 1 has one startup idle-high edge
                    for w in range(len(sent)):
                        w_edges = sck_edges[offset + 16 * w:offset + 16 * (w + 1)]
                        halves = [b - a for a, b in zip(w_edges, w_edges[1:])]
                        self.assertEqual(halves, [half_ticks] * 15, f"word {w} SCK half-periods")
                    self.assertEqual(sigrok_spi(bench, MOSI, SCK, CS, MISO, mode), (sent, reply), "sigrok")

    def test_transfers_of_several_bytes(self):
        """Bit 7 of a TX word keeps CS_N low into the next: transfers of 1 to 5 bytes, all modes."""
        rng = seeded(32)
        for mode in range(4):
            with self.subTest(mode=mode):
                lengths = [1, 3, 5, 2]
                sent = [rng.randrange(256) for _ in range(sum(lengths))]
                reply = [rng.randrange(256) for _ in range(sum(lengths))]
                more = [k < n - 1 for n in lengths for k in range(n)]
                bench = Bench(pullups=1 << CS)
                bench.load(0, (HERE / "spi_master.asm").read_text(), x=mode, y=1600)
                slave = bench.add(SpiSlave(SCK, MOSI, MISO, mode=mode, reply=reply, cs=CS, setup=6))
                bench.send(0, [b << 8 | m << 7 for b, m in zip(sent, more)])
                bench.start(1)
                bench.run(4000)
                self.assertEqual(slave.words, sent, "MOSI")
                self.assertEqual([w & 0xFF for w in bench.received[0]], reply, "MISO")
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
                cs_low = [n for lv, n in bench.runs(CS) if lv == 0]
                self.assertEqual(len(cs_low), len(lengths), "CS_N low once per transfer")
                self.assertEqual(bench.wave(SCK)[-1], str(mode >> 1), "SCK back at CPOL")
                self.assertEqual(sigrok_spi(bench, MOSI, SCK, CS, MISO, mode), (sent, reply), "sigrok")


class SpiLogTest(unittest.TestCase):
    TX, SCK, MOSI, CS, MISO = 0, 1, 2, 3, 4

    def test_spi_and_its_log_on_one_sm(self):
        rng = seeded(31)
        # SCK 2.78 MHz (H = 9 clocks, the fastest) and 2.5 MHz; the log at 1 Mbaud (slower than
        # the SPI: it spaces the words) and at 10 Mbaud (faster: the words go back to back)
        for half_ticks, uart_bit in ((2304, 50), (2304, 5), (2560, 50), (2560, 5)):
            with self.subTest(half_ticks=half_ticks, uart_bit=uart_bit):
                sent = [rng.randrange(256) for _ in range(12)]
                reply = [rng.randrange(256) for _ in range(12)]
                bench = Bench(pullups=1 << self.CS | 1 << self.TX)
                bench.load(0, (HERE / "spi_log.asm").read_text(), y=half_ticks, pau_half=uart_bit * 128)
                slave = bench.add(SpiSlave(self.SCK, self.MOSI, self.MISO, mode=0, reply=reply, cs=self.CS,
                                           setup=half_ticks // 256))
                log = bench.add(UartRx(self.TX, uart_bit))
                bench.send(0, [b << 8 for b in sent])
                bench.start(1)
                bench.run(len(sent) * (16 * half_ticks // 256 + 10 * uart_bit + 20) + 400)
                self.assertEqual(slave.words, sent, "MOSI")
                self.assertEqual([w & 0xFF for w in bench.received[0]], reply, "MISO")
                self.assertEqual(log.frames, reply, "the log")
                self.assertEqual(log.skew, 0, "every log edge on the clock bit grid")
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "no late timed writes or samples")
                sck_edges = [t for t, _ in bench.ticks(self.SCK)]
                self.assertEqual(len(sck_edges), 16 * len(sent))
                for w in range(len(sent)):
                    w_edges = sck_edges[16 * w:16 * (w + 1)]
                    halves = [b - a for a, b in zip(w_edges, w_edges[1:])]
                    self.assertEqual(halves, [half_ticks] * 15, f"word {w} SCK half-periods")
                self.assertEqual(sigrok_spi(bench, self.MOSI, self.SCK, self.CS, self.MISO, 0), (sent, reply), "sigrok")
                self.assertEqual(sigrok_uart(bench, self.TX, uart_bit), reply, "sigrok, the log")
                cs = bench.ticks(self.CS)
                selected = list(zip([t for t, lv in cs if lv == 0], [t for t, lv in cs if lv == 1]))
                overlap = [t for t, _ in bench.ticks(self.TX) if any(a < t < b for a, b in selected)]
                self.assertTrue(overlap, "the log runs while the SPI does")


class SpiTargetTest(unittest.TestCase):
    SCK, MOSI, CS, MISO = 0, 1, 2, 3

    def run_target(self, transfers, answers, host_word_clocks=0, bits=8):
        bench = Bench(pullups=1 << self.MISO, host_word_clocks=host_word_clocks)
        bench.load(0, (HERE / "spi_target.asm").read_text(), push_thresh=bits & 15)
        master = bench.add(SpiMaster(self.SCK, self.MOSI, self.MISO, self.CS, transfers, half=14,
                                     start=50, lead=14, gap=40, bits=bits))
        bench.send(0, [a << (16 - bits) for a in answers])
        bench.start(1)
        bench.run(master.end + 50)
        return bench, master

    def test_transfers(self):
        rng = seeded(4)
        transfers = [[rng.randrange(256) for _ in range(n)] for n in (1, 4, 9)]
        answers = [rng.randrange(256) for _ in range(12)]
        bench, master = self.run_target(transfers, answers)
        self.assertEqual(bench.errors(), [])
        self.assertEqual([w & 0xFF for w in bench.received[0]], sum(transfers, []), "MOSI")
        self.assertEqual(sum(master.received, []), answers + [0xFF] * 2, "MISO; 0xFF once out")
        released = [bench.chip.pins[1] >> self.MISO & 1 for _ in range(1)]
        self.assertEqual(released, [0], "MISO released after the transfer")
        self.assertEqual(sigrok_spi(bench, self.MOSI, self.SCK, self.CS, self.MISO),
                         (sum(transfers, []), answers + [0xFF] * 2), "sigrok")

    def test_12_bit_words(self):
        bench, master = self.run_target([[0xABC, 0x123], [0xFED]], [0x5A5, 0x0F0, 0x777], bits=12)
        self.assertEqual(bench.received[0], [0xABC, 0x123, 0xFED])
        self.assertEqual(master.received, [[0x5A5, 0x0F0], [0x777]])
        self.assertEqual(bench.errors(), [])
        self.assertEqual(sigrok_spi(bench, self.MOSI, self.SCK, self.CS, self.MISO, bits=12),
                         ([0xABC, 0x123, 0xFED], [0x5A5, 0x0F0, 0x777]), "sigrok")

    def test_word_cut_by_cs(self):
        bench, master = self.run_target([[0x12, (0x34, 5)], [0x56]], [0xA1, 0xA2, 0xA3])
        self.assertEqual([w & 0xFF for w in bench.received[0]], [0x12, 0x56])
        self.assertEqual(master.received, [[0xA1], [0xA3]], "the cut word's answer is used up")

    def test_sweep(self):
        """Random settings inside what spi_target.asm promises: SCK 0.625-1.78 MHz (half-periods
        280-800 ns, 14-40 clocks at 50 MHz), first edge 0-280 ns after CS_N falls, CS_N high
        40-800 ns between transfers, words of 1-16 bits rich in all 0s and all 1s, 1-5 a transfer.
        Every word read, every answer on MISO settling within 180 ns (9 clocks) of the shift edge."""
        rnd = seeded(24)
        for trial in range(4):
            half, lead, gap, bits = rnd.randrange(14, 41), rnd.randrange(15), rnd.randrange(2, 41), rnd.randrange(1, 17)
            ones = (1 << bits) - 1
            transfers = [[rnd.choice([0, ones, rnd.randrange(ones + 1)]) for _ in range(rnd.randrange(1, 6))]
                         for _ in range(3)]
            answers = [rnd.choice([0, ones, rnd.randrange(ones + 1)]) for _ in range(sum(map(len, transfers)))]
            with self.subTest(trial=trial, rate_hz=CLOCK_HZ // (2 * half), lead=lead, gap=gap, bits=bits):
                bench = Bench(pullups=1 << self.MISO)
                bench.load(0, (HERE / "spi_target.asm").read_text(), push_thresh=bits & 15)
                master = bench.add(SpiMaster(self.SCK, self.MOSI, self.MISO, self.CS, transfers, half=half,
                                             start=50, lead=lead, gap=gap, bits=bits, setup=half - 9))
                bench.send(0, [a << (16 - bits) for a in answers])
                bench.start(1)
                bench.run(master.end + 50)
                self.assertEqual(bench.errors(), [])
                self.assertEqual([w & ones for w in bench.received[0]], sum(transfers, []), "MOSI")
                self.assertEqual(sum(master.received, []), answers, "MISO")

    def test_rx_fifo_overflow(self):
        bench, master = self.run_target([[k & 0xFF for k in range(140)]], [], host_word_clocks=10 ** 9)
        self.assertTrue(bench.chip.sms[0].irq_flags[0])
        self.assertEqual(bench.chip.sms[0].rx_level, 133)


if __name__ == "__main__":
    unittest.main()
