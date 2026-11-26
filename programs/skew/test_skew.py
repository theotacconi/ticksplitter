"""skew.asm on the model: one source on channel A and, delayed by -255..+300 ticks, on channel B
(pins 5 and 4, as wired on the Tang Nano). Every edge gives one word: the level B went to and
E_B - E_A + 255 ticks, within a tick: the model, like the chip, reads each edge in taps of
its delay line and converts them to ticks."""

import random
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench, EdgeScript                      # noqa: E402

A, B = 5, 4


class Skew(unittest.TestCase):
    def test_delays(self):
        rnd = random.Random(31)
        for delay in (0, 1, -255, 300, *(rnd.randrange(-255, 301) for _ in range(5))):
            with self.subTest(delay=delay):
                bench = Bench(n_sm=1, pullups=1 << A | 1 << B)
                bench.load(0, (HERE / "skew.asm").read_text())
                t, level, steps, want = 4000 * 256, 1, [(0, {A: 1, B: 1})], []
                for _ in range(24):
                    t += rnd.randrange(12 * 256, 60 * 256)           # edges 12..60 clocks apart
                    level ^= 1
                    steps += [(t, {A: level}), (t + delay, {B: level})]
                    want.append(level << 15 | (delay + 255))
                bench.add(EdgeScript(steps))
                bench.start(1)
                bench.run(t // 256 + 200)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
                got = bench.received[0]
                self.assertEqual(len(got), len(want))
                self.assertEqual([w >> 15 for w in got], [w >> 15 for w in want], "levels")
                skew = [(g & 0x7FFF) - (w & 0x7FFF) for g, w in zip(got, want)]
                self.assertLessEqual(max(map(abs, skew)), 1, skew)


if __name__ == "__main__":
    unittest.main()
