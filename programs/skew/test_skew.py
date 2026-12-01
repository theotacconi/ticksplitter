"""skew.asm on the model: one source on channel A and, delayed by -255..+300 ticks, on channel B
(pins 5 and 4, as wired on the Tang Nano). Every edge gives one word: the level B went to and
E_B - E_A + 255 ticks, within a tick: the model, like the chip, reads each edge in taps of
its delay line and converts them to ticks.

raw.asm on the model, in raw mode: the same edges as codes, converted by the host (raw_skew)
with the model's reference line, within a tick of their delay.

echo.asm on the model: a device copies pin 2 to pin 5 after a delay, a different one for rising
and falling edges; every edge gives its delay, within a tick."""

import random
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, Device, EdgeScript              # noqa: E402
from chip import REF_RISE, REF_FALL, TICK_CFG            # noqa: E402
from host import raw_skew                                # noqa: E402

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
                    t += rnd.randrange(10 * 256, 60 * 256)           # edges 10..60 clocks apart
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


class Rate(unittest.TestCase):
    def test_edges_10_clocks_apart(self):
        """The header's rate, sustained: 300 edges each 10 clocks after the last, B leading by
        255 ticks, lagging by 300, or with A."""
        for delay in (0, 300, -255):
            with self.subTest(delay=delay):
                bench = Bench(n_sm=1, pullups=1 << A | 1 << B)
                bench.load(0, (HERE / "skew.asm").read_text())
                t, level, steps, want = 4000 * 256, 1, [(0, {A: 1, B: 1})], []
                for _ in range(300):
                    t += 10 * 256
                    level ^= 1
                    steps += [(t, {A: level}), (t + delay, {B: level})]
                    want.append(level << 15 | (delay + 255))
                bench.add(EdgeScript(steps))
                bench.start(1)
                bench.run(t // 256 + 200)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(len(bench.received[0]), len(want))
                self.assertEqual([w >> 15 for w in bench.received[0]], [w >> 15 for w in want])
                self.assertLessEqual(max(abs((g & 0x7FFF) - (w & 0x7FFF))
                                         for g, w in zip(bench.received[0], want)), 1)


class Copy(Device):
    """Copies pin `src` to pin `dst`, rising edges `rise` ticks later, falling ones `fall`."""

    def __init__(self, bench, src, dst, rise, fall):
        super().__init__()
        self.bench, self.src, self.dst, self.delay, self.seen = bench, src, dst, (fall, rise), 0
        self.drive[dst] = 0

    def tick(self, t, levels):
        ticks = self.bench.ticks(self.src)
        for instant, level in ticks[self.seen:]:
            self.edges.append((instant + self.delay[level], self.dst, level))
        self.seen = len(ticks)


class Echo(unittest.TestCase):
    def test_delays(self):
        rnd = random.Random(7)
        pairs = [(rnd.randrange(256, 5000), rnd.randrange(256, 5000)) for _ in range(4)]
        for rise, fall in ((256, 256), (300, 1000), *pairs):
            with self.subTest(rise=rise, fall=fall):
                bench = Bench(n_sm=1)
                bench.load(0, (HERE / "echo.asm").read_text())
                bench.add(Copy(bench, 2, A, rise, fall))
                bench.start(1)
                bench.run(3000, until=lambda: len(bench.received[0]) >= 20)
                self.assertEqual(bench.errors(), [])
                got = bench.received[0][:20]
                want = [rise, fall] * 10
                self.assertEqual(len(got), len(want), "a word for every edge")
                self.assertLessEqual(max(abs(g - w) for g, w in zip(got, want)), 1, got)


class Raw(unittest.TestCase):
    def test_codes(self):
        rnd = random.Random(32)
        for delay in (0, 1, 140, 300, *(rnd.randrange(0, 301) for _ in range(5))):
            with self.subTest(delay=delay):
                bench = Bench(n_sm=1, pullups=1 << A | 1 << B)
                bench.write(0, TICK_CFG, bench.chip.reg_read(0, TICK_CFG) | 1)
                bench.load(0, (HERE / "raw.asm").read_text())
                t, level, steps, want = 4000 * 256, 1, [(0, {A: 1, B: 1})], []
                for _ in range(24):
                    t += rnd.randrange(12 * 256, 60 * 256) + rnd.randrange(256)   # any phase
                    level ^= 1
                    steps += [(t, {A: level}), (t + delay, {B: level})]
                    want.append(level)
                bench.add(EdgeScript(steps))
                bench.start(1)
                bench.run(t // 256 + 200)
                self.assertEqual(bench.errors(), [])
                got = bench.received[0]
                self.assertEqual([w >> 15 for w in got[::2]], want)
                self.assertEqual([w >> 15 for w in got[1::2]], want)
                refs = {1: bench.chip.reg_read(0, REF_RISE), 0: bench.chip.reg_read(0, REF_FALL)}
                for a, b in zip(got[::2], got[1::2]):
                    skew = raw_skew(a & 0x1FF, b & 0x1FF, refs[a >> 15], delay + 40)
                    self.assertLessEqual(abs(skew - delay), 1, (hex(a), hex(b)))


if __name__ == "__main__":
    unittest.main()
