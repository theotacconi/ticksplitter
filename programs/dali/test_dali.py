#!/usr/bin/env python3
"""DALI master against reference control gear on a DALI bus behind an inverting transceiver:
forward frames at 1200 baud from a 50 MHz clock (8 ppm, every edge on the tick grid with zero
drift), Manchester on the PAU with INV; backward frames received by the PAU 5.5 ms and 10.5 ms
after the forward frame (the settling window of IEC 62386-101), no answer, and two gear answering
at once; random settings inside what the master promises (rates from 16 to 176 clocks/half-bit,
gear whose half-bits are 22 % short, 25 % long or jittered, any time in the window, slow rising
edges). sigrok's DALI decoder reads the same forward and backward frames on the bus."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench                                  # noqa: E402
from devices import DaliBus, DaliGear                    # noqa: E402
from sigrok import dali as sigrok_dali                   # noqa: E402
from seeds import seeded                                 # noqa: E402

TX, RX = 0, 1
MS = 1200 / 500                                          # half-bits (Te) a millisecond


def check_fwd_ticks(tc, bench, frames, te_ticks):
    """Every transmitted TX half-bit edge of each forward frame is on the tick grid."""
    edges = bench.ticks(TX)
    idx = 0
    for f in frames:
        # Manchester with INV: TX = 1 - bus; idle TX = 0; bit b -> bus (~b, b) -> TX (b, ~b)
        halves = []
        for b in [1] + [f >> i & 1 for i in range(15, -1, -1)]:
            halves += [b, 1 - b]
        halves.append(0)                                 # return to idle TX = 0
        want = [(k, halves[k]) for k in range(len(halves))
                if (k == 0 or halves[k] != halves[k - 1])]
        got = edges[idx:idx + len(want)]
        tc.assertEqual(len(got), len(want))
        t0 = got[0][0]
        for (k, lv), (inst, glv) in zip(want, got):
            tc.assertEqual(glv, lv)
            tc.assertEqual(inst - t0, k * te_ticks, f"half-bit {k} edge on the tick grid")
        idx += len(want)
    tc.assertEqual(idx, len(edges))


def run(frames, gear, te=32.0, default_cfg=False):
    """Send the forward frames; gear: (answers, settle in Te) per DaliGear."""
    bench = Bench()
    if default_cfg:
        prog = bench.load(0, (HERE / "dali_master.asm").read_text())
        te_ticks = prog.config()["y"] << prog.config()["unit"]
    else:
        y = round(te * 256 / 2)                          # unit=1 (2 ticks/unit) for fast rates
        bench.load(0, (HERE / "dali_master.asm").read_text(), unit=1, y=y)
        te_ticks = y << 1
    actual_te = te_ticks / 256
    gear_devs = [DaliGear(actual_te, answers=a, settle=round(s * actual_te)) for a, s in gear]
    bench.add(DaliBus(TX, RX, gear_devs))
    bench.send(0, frames)
    bench.start(1)
    bench.run(round(len(frames) * 100 * actual_te),
              until=lambda: len(bench.received[0]) == len(frames))
    return bench, gear_devs, te_ticks


class DaliMaster(unittest.TestCase):

    def test_1200_baud_from_50_mhz(self):
        nominal_te = 50e6 / 2400
        bench, gear, te_ticks = run([0xFF90], [({0xFF90: 0x04}, 5.5 * MS)], default_cfg=True)
        ppm = abs(te_ticks / 256 - nominal_te) / nominal_te * 1e6
        self.assertLessEqual(ppm, 10, f"1200 baud error {ppm:.1f} ppm")
        self.assertEqual((gear[0].frames, bench.received[0]), ([0xFF90], [0x0104]))
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        check_fwd_ticks(self, bench, [0xFF90], te_ticks)
        bench.run(1000)
        self.assertEqual(sigrok_dali(bench, RX, te_ticks / 256),
                         [("forward", 0xFF90), ("backward", 0x04)], "sigrok")

    def test_answers_and_silence(self):
        """A command (no answer), queries answered early and late in the window, a query no gear
        answers."""
        frames = [0x0105, 0x0190, 0x03A0, 0x05A1]
        bench, gear, te_ticks = run(frames, [({0x0190: 0xA5}, 5.5 * MS), ({0x03A0: 0x5A}, 10.5 * MS)])
        self.assertEqual(gear[0].frames, frames)
        self.assertEqual(bench.received[0], [0, 0x01A5, 0x015A, 0])
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        check_fwd_ticks(self, bench, frames, te_ticks)
        self.assertEqual(sigrok_dali(bench, RX, te_ticks / 256),
                         [("forward", 0x0105), ("forward", 0x0190), ("backward", 0xA5),
                          ("forward", 0x03A0), ("backward", 0x5A), ("forward", 0x05A1)], "sigrok")
        self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_two_gear_answer_at_once(self):
        bench, gear, _ = run([0xFF91], [({0xFF91: 0xFF}, 6 * MS), ({0xFF91: 0x00}, 6 * MS)])
        self.assertTrue(bench.chip.sms[0].irq_flags[0], "the collision is no 9-bit frame")
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)

    def test_sweep(self):
        """Random settings inside what dali_master.asm promises: half-bit rates from 16 to 176
        clocks (including fractional), answers at any time in the 5.5 to 10.5 ms window, answers
        0x00, 0xFF and random; and half-bits as the bus shows them: 22 % short or 25 % long at 16
        clocks with clean edges (IEC 62386-101 asks a receiver for 20 %: 333.3 to 500 us on the
        bus), or gear up to 15 %
        off whose edges are up to 1/16 half-bit off and the bus rising up to 1/10 half-bit late
        (42 us at 1200 baud), as a bus supply's limited current makes it. Every answer read, no
        IRQ, every forward-frame edge on the tick grid."""
        rnd = seeded(19)
        for trial in range(4):
            te = [16.0, 16.0, rnd.uniform(32.0, 176.0), rnd.uniform(32.0, 176.0)][trial]
            y = round(te * 256 / 2)                      # unit=1 (2 ticks/unit)
            te_ticks = y << 1
            actual_te = te_ticks / 256
            off = [-0.22, 0.25, rnd.uniform(-0.15, 0.15), rnd.uniform(-0.15, 0.15)][trial]
            queries = [rnd.randrange(0x10000) | 0x0100 for _ in range(3)]
            answers = {q: rnd.choice([0x00, 0xFF, rnd.randrange(256)]) for q in queries}
            rise, jitter = (0, 0) if trial < 2 else (round(rnd.uniform(0, actual_te / 10)), actual_te / 16)
            with self.subTest(trial=trial, te=f"{actual_te:.2f}", off=f"{off:+.1%}", rise=rise):
                gear = DaliGear(actual_te, answers=answers, settle=round(rnd.uniform(5.6, 10.4) * MS * actual_te),
                                answer_te=actual_te * (1 + off), jitter=jitter, seed=rnd.randrange(1 << 30))
                bench = Bench()
                bench.load(0, (HERE / "dali_master.asm").read_text(), unit=1, y=y)
                bench.add(DaliBus(TX, RX, [gear], rise=rise))
                bench.send(0, queries)
                bench.start(1)
                bench.run(round(len(queries) * 100 * actual_te),
                          until=lambda: len(bench.received[0]) == len(queries))
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(gear.frames, queries)
                self.assertEqual(bench.received[0], [0x0100 | answers[q] for q in queries])
                self.assertFalse(bench.chip.sms[0].irq_flags[0])
                check_fwd_ticks(self, bench, queries, te_ticks)


if __name__ == "__main__":
    unittest.main()
