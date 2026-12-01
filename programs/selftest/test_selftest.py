#!/usr/bin/env python3
"""selftest.asm on the model, on every bidirectional pin, in its four runs: 256 rising and 256
falling edges, one per fraction (the bench's record of the pin in ticks), each read back by the
timed input on its own pad within a tick of where it was placed (the model has no latency), so
the fit gives latency 0, scale 1 and residuals within a tick; then the program stops."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
sys.path.insert(0, str(HERE))
from bench import Bench                                  # noqa: E402
from selftest import BIDIR, RUNS, delays, fit, for_pin   # noqa: E402


class SelfTest(unittest.TestCase):
    def test_every_pin(self):
        for pin in BIDIR:
            with self.subTest(pin=pin):
                runs = {}
                for f0 in RUNS:
                    bench = Bench(n_sm=1)
                    bench.load(0, for_pin(pin), x=f0)
                    bench.start(1)
                    bench.run(32 + 64 * 26 + 200)
                    self.assertEqual(bench.errors(), [])
                    self.assertFalse(bench.chip.sms[0].overrun)
                    placed = [(t % 256, level) for t, level in bench.ticks(pin)]
                    self.assertEqual(placed, [(f0 + k // 2, 1 - k % 2) for k in range(128)], "the sweep")
                    runs[f0] = bench.received[0]
                for name, ys in delays(runs).items():
                    self.assertTrue(all(abs(y) <= 1 for y in ys), (name, sorted(set(ys))))
                    lat, scale, res = fit(ys)
                    self.assertLess(abs(lat), 1, name)
                    self.assertLess(abs(scale - 1), 0.01, name)
                    self.assertLessEqual(max(map(abs, res)), 1.5, name)


if __name__ == "__main__":
    unittest.main()
