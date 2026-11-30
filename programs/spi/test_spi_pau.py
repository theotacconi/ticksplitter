#!/usr/bin/env python3
"""SPI target through the PAU's external bit clock (timed inputs A/B on MOSI/SCK), against the
reference SPI master: transfers of several bytes both ways, answers from the TX FIFO and 0xFF when
empty, MISO set up before every rising SCK edge (checked by the master), a byte cut by CS_N
dropped, another target's transfer on the same bus left alone, no timed-input overrun. sigrok's SPI decoder reads the same bytes both ways."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import SpiMaster                            # noqa: E402
from sigrok import spi as sigrok_spi                     # noqa: E402
from seeds import seeded                                 # noqa: E402

MOSI, SCK, CS, MISO = 0, 1, 2, 3


class SpiPauTarget(unittest.TestCase):

    def run_target(self, transfers, answers):
        bench = Bench(pullups=1 << MISO | 1 << CS)
        bench.load(0, (HERE / "spi_pau_target.asm").read_text())
        master = bench.add(SpiMaster(SCK, MOSI, MISO, CS, transfers, half=14, start=50, lead=14,
                                     gap=40))
        bench.send(0, [a << 8 for a in answers])
        bench.start(1)
        bench.run(master.end + 50)
        return bench, master

    def test_transfers(self):
        rng = seeded(6)
        transfers = [[rng.randrange(256) for _ in range(n)] for n in (1, 4, 9)]
        answers = [rng.randrange(256) for _ in range(12)]
        bench, master = self.run_target(transfers, answers)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun, "no timed-input overrun")
        self.assertEqual([w & 0xFF for w in bench.received[0]], sum(transfers, []), "MOSI")
        self.assertEqual(sum(master.received, []), answers + [0xFF] * 2, "MISO; 0xFF once out")
        self.assertEqual(sigrok_spi(bench, MOSI, SCK, CS, MISO),
                         (sum(transfers, []), answers + [0xFF] * 2), "sigrok")

    def test_a_byte_cut_by_cs(self):
        bench, master = self.run_target([[0x12, (0xA0, 5)], [0x34]], [0x55, 0x66, 0x77])
        self.assertEqual([w & 0xFF for w in bench.received[0]], [0x12, 0x34], "the cut byte dropped")
        self.assertEqual(master.received, [[0x55], [0x77]], "its answer used up")
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun, "no timed-input overrun")

    def test_another_target_on_the_bus(self):
        # the master's second transfer is to another target (its own CS_N, pin 5): SCK and MOSI
        # toggle while this target's CS_N is high; it must not shift its waiting answer out or
        # take those bits
        other = 5
        bench = Bench(pullups=1 << MISO | 1 << CS | 1 << other)
        bench.load(0, (HERE / "spi_pau_target.asm").read_text())
        master = SpiMaster(SCK, MOSI, MISO, CS, [[0x12, 0x34], [0xC3, 0x5A], [0x56]], half=14,
                           start=50, lead=14, gap=40)
        cs_edges = [i for i, (_, d) in enumerate(master.schedule) if CS in d]
        for i in cs_edges[2:4]:                             # the second transfer's CS_N
            t, d = master.schedule[i]
            master.schedule[i] = (t, {other: d[CS]})
        bench.add(master)
        bench.send(0, [a << 8 for a in (0x55, 0x66, 0x77)])
        bench.start(1)
        bench.run(master.end + 50)
        self.assertEqual([w & 0xFF for w in bench.received[0]], [0x12, 0x34, 0x56], "its bytes only")
        self.assertEqual(master.received, [[0x55, 0x66], [0xFF, 0xFF], [0x77]],
                         "the other target's transfer leaves its answer waiting")
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun, "no timed-input overrun")


if __name__ == "__main__":
    unittest.main()
