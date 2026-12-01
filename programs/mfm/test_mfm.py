#!/usr/bin/env python3
"""MFM disk controller against a reference drive: sectors written at 500 kbit/s (HD floppy, 0 ppm)
and across rates (390 kbit/s to 5 Mbit/s, including fractional clocks/cell) with every written
transition on the tick grid with zero drift; the drive verifies the half-cell grid, MFM boundary
rule, address mark 0xA1, data and CRC-16/CCITT. Sectors played by the drive (gap, zeros, 0xA1,
data, CRC) are found by a software sync hunt and read back with their CRC verdict (good and
corrupted). Random sweep inside what the controller promises (rates from 390 kbit/s to 5 Mbit/s,
a disk +-3 % fast or slow, +-1/8 half-cell peak shift jitter, sectors of 1..40 bytes), zero late
writes and zero event overruns.
Not covered: the IBM / PC floppy format (the 0x4489 sync with a missing clock, three of them
and an address mark byte, the CRC over them); this is a format of its own, read by a drive
written to it."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import MfmDisk, crc16_ccitt, mfm_halves, mfm_sector  # noqa: E402
from seeds import seeded                                 # noqa: E402

WR, RD = 0, 1
DEFAULT_CELL = 100                                       # 500 kbit/s at 50 MHz (H = 50 clocks)


def check_wr_ticks(tc, edges: list[tuple[int, int]], data: list[int], half_ticks: int):
    """Every MFM transition of a written sector (+ trailing 0x00 gap byte) is on the tick grid."""
    bits = mfm_sector(data) + [0] * 8                    # 4x 0x00, 0xA1, data, CRC16, gap 0x00
    halves = mfm_halves(bits)
    halves.append(0)                                     # pin returns to gpio_out = 0 on drain
    want = [(k, halves[k]) for k in range(len(halves))
            if (k == 0 and halves[k] != 0) or (k > 0 and halves[k] != halves[k - 1])]
    tc.assertEqual(len(edges), len(want))
    t0 = edges[0][0]
    for (k, lv), (inst, glv) in zip(want, edges):
        tc.assertEqual(glv, lv)
        tc.assertEqual(inst - t0, k * half_ticks, f"half-cell {k} edge on the tick grid")


class MfmController(unittest.TestCase):

    def test_write_sectors(self):
        rng = seeded(7)
        sectors = [[rng.randrange(256) for _ in range(n)] for n in (1, 6, 16)]
        bench = Bench()
        prog = bench.load(0, (HERE / "mfm_controller.asm").read_text())
        half_ticks = prog.config()["pau_half"]
        self.assertEqual(half_ticks, 50 * 256, "500 kbit/s at 50 MHz: 0 ppm")
        disk = bench.add(MfmDisk(WR, RD, DEFAULT_CELL))
        bench.start(1)
        prev_edges = 0
        for data in sectors:
            bench.send(0, [0x8000 | len(data) - 1, *(b << 8 for b in data)])
            bench.run(DEFAULT_CELL * 8 * (len(data) + 12))
            disk.decode(len(data))
            disk.seen.clear()
            all_edges = bench.ticks(WR)
            check_wr_ticks(self, all_edges[prev_edges:], data, half_ticks)
            prev_edges = len(all_edges)
        self.assertEqual(disk.sectors, [(d, True) for d in sectors])
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)

    def test_read_sectors(self):
        for corrupt in (False, True):
            with self.subTest(corrupt=corrupt):
                data = seeded(9).choices(range(256), k=10)
                bench = Bench()
                bench.load(0, (HERE / "mfm_controller.asm").read_text())
                disk = bench.add(MfmDisk(WR, RD, DEFAULT_CELL, play=200, sector=data))
                if corrupt:                              # a bit of the data flipped on the disk
                    k = len(disk.out) // 2
                    disk.out[k:] = [1 - v for v in disk.out[k:]]
                bench.send(0, [len(data) - 1])
                bench.start(1)
                bench.run(200 + len(disk.out) + 400, until=lambda: len(bench.received[0]) == len(data) + 3)
                got = bench.received[0]
                crc = crc16_ccitt(data)
                if not corrupt:
                    self.assertEqual([w & 0xFF for w in got[:-1]], [*data, crc >> 8, crc & 0xFF])
                self.assertEqual(bool(got[-1] >> 12 & 1), not corrupt, "the CRC verdict")
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)

    def test_sweep(self):
        """Random settings inside what mfm_controller.asm promises. Reading: rates from ~390 kbit/s
        to 5 Mbit/s (cells 10..128 clocks, the fastest twice, including fractional clocks/cell), a disk 3 % slow,
        3 % fast and twice at random within, each pulse up to 1/8 of a half-cell off, sectors of
        1 to 40 bytes rich in 0x00, 0xFF and 0xA1; every byte and CRC verdict right. Writing: rates
        across 390 kbit/s to 5 Mbit/s (both integer cells checked by MfmDisk and fractional
        tick rates), every transition on the tick grid."""
        rnd = seeded(26)
        for trial in range(4):
            cell = [10.0, 10.0, rnd.uniform(10.0, 128.0), rnd.uniform(10.0, 128.0)][trial]
            half_ticks = round(cell * 128)               # H in ticks (cell / 2 clocks)
            actual_cell = half_ticks / 128
            off = [-0.03, 0.03, rnd.uniform(-0.03, 0.03), rnd.uniform(-0.03, 0.03)][trial]
            data = [rnd.choice([0x00, 0xFF, 0xA1, rnd.randrange(256)]) for _ in range(rnd.randrange(1, 41))]
            with self.subTest(trial=trial, read=True, cell=f"{actual_cell:.2f}", off=f"{off:+.2%}", n=len(data)):
                bench = Bench()
                bench.load(0, (HERE / "mfm_controller.asm").read_text(), pau_half=half_ticks)
                disk = bench.add(MfmDisk(WR, RD, round(actual_cell), play=200, sector=data,
                                         play_cell=actual_cell * (1 + off), jitter=actual_cell / 16,
                                         seed=rnd.randrange(1 << 30)))
                bench.send(0, [len(data) - 1])
                bench.start(1)
                bench.run(200 + len(disk.out) + round(50 * actual_cell),
                          until=lambda: len(bench.received[0]) == len(data) + 3)
                got = bench.received[0]
                crc = crc16_ccitt(data)
                self.assertEqual([w & 0xFF for w in got[:-1]], [*data, crc >> 8, crc & 0xFF])
                self.assertTrue(got[-1] >> 12 & 1, "the CRC verdict")
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
            wcell = [10, rnd.randrange(5, 65) * 2, rnd.randrange(5, 65) * 2, rnd.randrange(5, 65) * 2][trial]             # even integer clocks/cell for MfmDisk
            whalf_ticks = wcell * 128
            data = [rnd.choice([0x00, 0xFF, 0xA1, rnd.randrange(256)]) for _ in range(rnd.randrange(1, 41))]
            with self.subTest(trial=trial, write=True, cell=wcell, n=len(data)):
                bench = Bench()
                bench.load(0, (HERE / "mfm_controller.asm").read_text(), pau_half=whalf_ticks)
                disk = bench.add(MfmDisk(WR, RD, wcell))
                bench.start(1)
                bench.send(0, [0x8000 | len(data) - 1, *(b << 8 for b in data)])
                bench.run(wcell * 8 * (len(data) + 12))
                disk.decode(len(data))
                self.assertEqual(disk.sectors, [(data, True)])
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                check_wr_ticks(self, bench.ticks(WR), data, whalf_ticks)

    def test_fractional_write_rate(self):
        """Fractional clocks/cell (777,777 bit/s at 50 MHz): every MFM edge on the tick grid."""
        half_ticks = round(256 * 50e6 / (2 * 777_777))   # 8229 ticks (32.1445 clocks/half-cell)
        data = [0x00, 0xFF, 0xA1, 0x5A, 0xC3]
        bench = Bench()
        bench.load(0, (HERE / "mfm_controller.asm").read_text(), pau_half=half_ticks)
        bench.start(1)
        bench.send(0, [0x8000 | len(data) - 1, *(b << 8 for b in data)])
        bench.run(round((half_ticks / 128) * 8 * (len(data) + 12)))
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        check_wr_ticks(self, bench.ticks(WR), data, half_ticks)


if __name__ == "__main__":
    unittest.main()
