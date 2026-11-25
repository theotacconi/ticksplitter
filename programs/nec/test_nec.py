#!/usr/bin/env python3
"""NEC infrared remote receiver judged against the reference remote (the IR receiver module's
output): frames with random address and command, the repeat code, a lone 3 ms burst ignored,
at nominal timing and 10 % fast or slow; random settings inside what the receiver promises (clock
rates 1 to 5 MHz, the remote 10 % fast or slow, receiver mark distortion +-160 us, jittered
edges, plus sub-clock edges and +-300 us mark distortion immune to falling-to-falling timing,
zero event overruns). At nominal timing sigrok's NEC decoder reads the same keys and repeat."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, EdgeScript                      # noqa: E402
from chip import IRQ                                     # noqa: E402
from devices import NecRemote, nec_levels                # noqa: E402
from sigrok import ir_nec as sigrok_nec                  # noqa: E402
from seeds import seeded                                 # noqa: E402

IR = 0                                                   # pin as in the program


def y_for(mhz: float) -> int:
    """562.5 us in U=7 units (128 ticks/unit = 0.5 clocks/unit) at `mhz` clocks/us."""
    return round(562.5 * mhz * 2)


class Nec(unittest.TestCase):

    def test_frames_repeat_and_noise(self):
        rng = seeded(6)
        for scale in (1.0, 1.1, 0.9):
            with self.subTest(scale=scale):
                keys = [(rng.randrange(256), rng.randrange(256)) for _ in range(2)]
                bench = Bench(pullups=1 << IR)
                bench.load(0, (HERE / "nec_rx.asm").read_text(), y=y_for(1.0))
                remote = bench.add(NecRemote(IR, [("glitch", 3000), keys[0], "repeat", keys[1]],
                                             us=scale, start=1000))
                bench.start(1)
                repeats = 0
                while bench.t < remote.end:
                    bench.run(1000)
                    if bench.chip.reg_read(0, IRQ):
                        repeats += 1
                        bench.write(0, IRQ, 1)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(bench.received[0], [w for a, c in keys for w in (a | (a ^ 0xFF) << 8,
                                                                                   c | (c ^ 0xFF) << 8)])
                self.assertEqual(repeats, 1)
                if scale == 1.0:                         # 1 clock = 1 us
                    def key(a, c):
                        return [f"Address: 0x{a:02X}", f"Address#: 0x{a ^ 0xFF:02X}",
                                f"Command: 0x{c:02X}", f"Command#: 0x{c ^ 0xFF:02X}"]
                    self.assertEqual(sigrok_nec(bench, IR, 1e6),
                                     key(*keys[0]) + ["Repeat code"] + key(*keys[1]), "sigrok")

    def test_sweep(self):
        """Random settings inside what nec_rx.asm promises: a chip clock from 1 to 5 MHz
        (fractional), every time of the remote 10 % longer or shorter, the receiver module's
        marks 160 us longer or shorter (a TSOP's output pulse width error, its spaces as much
        shorter or longer), each edge up to 20 us off, keys 0x00 and 0xFF among random ones,
        frames 2 to 40 ms apart. Every key read and the repeat code seen."""
        rnd = seeded(20)
        for trial in range(3):
            mhz = rnd.uniform(1.0, 5.0)
            scale = [0.9, 1.1, rnd.uniform(0.9, 1.1)][trial]      # the limits too
            mark = [-160, 160, rnd.uniform(-160, 160)][rnd.randrange(3)]
            keys = [(rnd.choice([0x00, 0xFF, rnd.randrange(256)]), rnd.choice([0x00, 0xFF, rnd.randrange(256)]))
                    for _ in range(3)]
            with self.subTest(trial=trial, mhz=f"{mhz:.3f}", scale=f"{scale:.3f}", mark=f"{mark:+.0f}"):
                bench = Bench(pullups=1 << IR)
                bench.load(0, (HERE / "nec_rx.asm").read_text(), y=y_for(mhz))
                remote = bench.add(NecRemote(IR, [keys[0], "repeat", keys[1], keys[2]], us=mhz * scale,
                                             start=1000, gap=rnd.uniform(2000, 40000),
                                             mark=mark / scale, jitter=20 / scale,
                                             seed=rnd.randrange(1 << 30)))
                bench.start(1)
                repeats = 0
                while bench.t < remote.end:
                    bench.run(1000)
                    if bench.chip.reg_read(0, IRQ):
                        repeats += 1
                        bench.write(0, IRQ, 1)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(bench.received[0], [w for a, c in keys for w in (a | (a ^ 0xFF) << 8,
                                                                                   c | (c ^ 0xFF) << 8)])
                self.assertEqual(repeats, 1)

    def test_subclock_and_pulse_distortion(self):
        """Sub-clock input edges and heavy mark distortion (+-300 us, beyond a fixed space sample):
        falling-to-falling event timing decodes cleanly with zero overruns."""
        for mark in (-300.0, 300.0):
            with self.subTest(mark=mark):
                steps, t = [], 500.37 * 256
                key = (0x5A, 0xC3)
                for lv, us in nec_levels(key):
                    e = t + (mark * 256 if lv else 0)
                    steps.append((round(e), {IR: lv}))
                    t += us * 256
                steps.append((round(t + mark * 256), {IR: 1}))
                bench = Bench(pullups=1 << IR)
                bench.load(0, (HERE / "nec_rx.asm").read_text(), y=y_for(1.0))
                bench.add(EdgeScript(steps))
                bench.start(1)
                bench.run(round(t / 256) + 2000)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
                a, c = key
                self.assertEqual(bench.received[0], [a | (a ^ 0xFF) << 8, c | (c ^ 0xFF) << 8])

    def test_ir_rise_glitch(self):
        """A 25-40 ns fall/rise glitch pair across different half-clocks after IR rising edges
        (as from an open-collector IR receiver's slow pull-up) must not turn a frame into a repeat,
        corrupt a 0 or 1 bit, or overrun channel A."""
        key = (0x5A, 0xC3)
        frames = [("glitch", 3000), key, "repeat"]
        # 1-based rises: 1 noise burst; 2..35 key (2 leader, 3 bit0=0, 4 bit1=1, ..., 34 bit31,
        # 35 trailing); 36..37 repeat (36 leader, 37 trailing) -> 37 clean rises.
        cases = [
            ("leader", [2], (380, 8)),
            ("bit0_zero", [3], (380, 8)),
            ("bit1_one", [4], (378, 10)),
            ("multi", [1, 2, 3, 4, 19, 34, 35, 36, 37], (378, 10)),
        ]
        a, c = key
        want = [a | (a ^ 0xFF) << 8, c | (c ^ 0xFF) << 8]
        src = (HERE / "nec_rx.asm").read_text()
        for name, rises, pulse in cases:
            with self.subTest(pos=name):
                bench = Bench(pullups=1 << IR)
                bench.load(0, src, y=y_for(1.0))
                remote = bench.add(NecRemote(IR, frames, us=1.0, start=500, gap=2000,
                                             glitch=rises, glitch_pulse=pulse))
                bench.start(1)
                repeats = 0
                while bench.t < remote.end:
                    bench.run(1000)
                    if bench.chip.reg_read(0, IRQ):
                        repeats += 1
                        bench.write(0, IRQ, 1)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(bench.received[0], want)
                self.assertEqual(repeats, 1)
                ir_rises = [t for t, lv in bench.ticks(IR) if lv == 1]
                self.assertEqual(len(ir_rises), 37 + len(rises), "glitch rise(s) actually occurred")

        # 50 MHz default (.y 562.5us) with 30 ns fall/rise glitches on a repeat code
        # (2 clean rises: 1 leader, 2 trailing).
        with self.subTest(mhz=50):
            bench = Bench(pullups=1 << IR)
            bench.load(0, src)
            remote = bench.add(NecRemote(IR, ["repeat"], us=50.0, start=500, gap=200,
                                         glitch=[1, 2], glitch_pulse=(320, 384)))
            bench.start(1)
            repeats, irq_at = 0, []
            while bench.t < remote.end:
                bench.run(5000)
                if bench.chip.reg_read(0, IRQ):
                    repeats += 1
                    irq_at.append(bench.t)
                    bench.write(0, IRQ, 1)
            self.assertEqual(bench.errors(), [])
            self.assertFalse(bench.chip.sms[0].overrun)
            self.assertEqual(bench.received[0], [])
            self.assertEqual(repeats, 1)
            self.assertGreater(irq_at[0], 500 + 11_000 * 50, "repeat IRQ only after 2.25 ms space, not leader glitch")
            ir_rises = [t for t, lv in bench.ticks(IR) if lv == 1]
            self.assertEqual(len(ir_rises), 2 + 2, "glitch rises actually occurred")


if __name__ == "__main__":
    unittest.main()
