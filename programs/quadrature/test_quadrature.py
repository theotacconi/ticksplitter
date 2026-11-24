#!/usr/bin/env python3
"""Quadrature encoder counter judged against the reference encoder: random walks forward and
back from the fastest step rate promised (6 clocks/step, 8.33 Msteps/s at 50 MHz) to slower and
sub-clock variable rates, the position read from register X at any time; steps faster than the
sampling loop and simultaneous changes of both lines raise the missed-step IRQ."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, Device, EdgeScript              # noqa: E402
from chip import IRQ, X                                  # noqa: E402
from devices import QuadratureEncoder                    # noqa: E402
from seeds import seeded                                 # noqa: E402

A, B = 0, 1                                              # pins as in the program


def run(steps, period):
    bench = Bench()
    bench.load(0, (HERE / "quadrature.asm").read_text())
    enc = bench.add(QuadratureEncoder(A, B, steps, period, start=20))
    bench.start(1)
    positions = []
    while bench.t < enc.end + 20:
        bench.run(period)
        positions.append((enc.position, bench.chip.reg_read(0, X)))
    return bench, positions


class Quadrature(unittest.TestCase):

    def test_random_walk(self):
        rng = seeded(4)
        for period in (6, 8, 24):
            with self.subTest(period=period):
                steps = [rng.choice((1, 1, -1)) for _ in range(300)]
                bench, positions = run(steps, period)
                self.assertEqual(bench.errors(), [])
                self.assertEqual(positions[-1], (sum(steps), sum(steps) & 0xFFFF))
                behind = [(want - got + 0x8000) % 0x10000 - 0x8000 for want, got in positions]
                self.assertLessEqual(max(map(abs, behind)), 1, "never more than one step behind")
                self.assertEqual(bench.chip.reg_read(0, IRQ), 0, "no missed step")

    def test_subclock_variable_rate(self):
        """Non-integer and variable step spacing (down to 7 clocks) placed at sub-clock instants."""
        rng = seeded(19)
        steps = [rng.choice((1, 1, -1)) for _ in range(200)]
        pos, t = 0, 20 * 256
        script = [(0, {A: 0, B: 0})]
        for s in steps:
            t += rng.randrange(7 * 256, 30 * 256)
            pos += s
            a, b = QuadratureEncoder.GRAY[pos % 4]
            script.append((t, {A: a, B: b}))
        bench = Bench()
        bench.load(0, (HERE / "quadrature.asm").read_text())
        bench.add(EdgeScript(script))
        bench.start(1)
        bench.run(t // 256 + 30)
        self.assertEqual(bench.errors(), [])
        self.assertEqual(bench.chip.reg_read(0, X), pos & 0xFFFF)
        self.assertEqual(bench.chip.reg_read(0, IRQ), 0, "no missed step")

    def test_backwards_below_zero(self):
        bench, positions = run([-1] * 10, 6)
        self.assertEqual(positions[-1], (-10, (-10) & 0xFFFF))

    def test_too_fast_is_reported(self):
        bench, _ = run([1] * 40, 2)
        self.assertEqual(bench.chip.reg_read(0, IRQ) & 1, 1, "missed step")

    def test_each_missed_step(self):
        """Both lines changing at once, from each of the 4 states."""
        for a, b in QuadratureEncoder.GRAY:
            with self.subTest(state=(a, b)):
                bench = Bench()
                bench.load(0, (HERE / "quadrature.asm").read_text())
                lines = bench.add(Device())
                lines.drive = {A: a, B: b}
                bench.run(4)                         # inputs through the synchronizer, as a
                bench.start(1)                       # real host takes far longer to load
                bench.run(30)
                lines.drive = {A: 1 - a, B: 1 - b}
                bench.run(30)
                self.assertEqual((bench.chip.reg_read(0, IRQ), bench.chip.reg_read(0, X)), (1, 0))


if __name__ == "__main__":
    unittest.main()
