#!/usr/bin/env python3
"""I2S master, full duplex, judged by the reference I2S codec at standard audio sample rates
(48 kHz and 44.1 kHz at 50 MHz, and 86.8 kHz, i2s_duplex.asm's fastest): stereo samples to the DAC (timed BCLK and LRCLK, 16 bits/word,
MSB one BCLK after LRCLK, setup verified) and from the ADC, on one SM (i2s_duplex.asm: each bit
placed and sampled at the same instant), and as two programs on two SMs sharing the chip
timebase (i2s_out.asm, i2s_in.asm); an empty TX FIFO sends silence without stopping BCLK. Every BCLK half-period is exact to
a tick (0 jitter), LRCLK sample rate is exact within 100 ppm, and no late writes or samples occur.
sigrok's I2S decoder reads the same samples both ways."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import I2sCodec                             # noqa: E402
from sigrok import i2s as sigrok_i2s                     # noqa: E402
from seeds import seeded                                 # noqa: E402

SDOUT, BCLK, LRCLK, SDIN = 0, 1, 2, 3                    # pins as in the programs
CLOCK_HZ = 50_000_000


class I2s(unittest.TestCase):

    def test_duplex_on_one_sm(self):
        self.both_directions(one_sm=True)

    def test_out_and_in_on_two_sms(self):
        self.both_directions(one_sm=False)

    def both_directions(self, one_sm):
        rng = seeded(9)
        # 48 kHz (H = 4167 ticks, 80 ppm), 44.1 kHz (H = 4535 ticks, 32 ppm) and i2s_duplex's
        # fastest, 86.8 kHz (H = 2304 ticks, 9 clocks), stereo 16-bit
        for fs_hz in (48_000, 44_100, 86_806):
            half_ticks = round(256 * CLOCK_HZ / (2 * 32 * fs_hz))
            with self.subTest(fs_hz=fs_hz, half_ticks=half_ticks):
                dac = [(rng.randrange(1 << 16), rng.randrange(1 << 16)) for _ in range(8)]
                adc = [(rng.randrange(1 << 16), rng.randrange(1 << 16)) for _ in range(8)]
                bench = Bench(n_sm=1 if one_sm else 2)
                if one_sm:
                    bench.load(0, (HERE / "i2s_duplex.asm").read_text(), y=half_ticks)
                else:
                    bench.load(0, (HERE / "i2s_out.asm").read_text(), y=half_ticks)
                    bench.load(1, (HERE / "i2s_in.asm").read_text(), y=half_ticks)
                codec = bench.add(I2sCodec(BCLK, LRCLK, SDOUT, SDIN, send=adc,
                                           setup=half_ticks // 256))
                bench.send(0, [s for pair in dac for s in pair])
                bench.start(1 if one_sm else 0b11)       # two: the same clock, a shared timebase
                clocks = int(12 * 64 * half_ticks / 256) + 200
                bench.run(clocks)                        # 8 frames, then ~4 of silence
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "i2s_out: no late writes")
                self.assertFalse(bench.chip.sms[-1].late, "no late samples")
                self.assertEqual(codec.received[:8], dac, "DAC")
                self.assertEqual(codec.received[8:11], [(0, 0)] * 3, "silence, BCLK running")
                got = bench.received[-1]
                self.assertEqual(list(zip(got[0:16:2], got[1:16:2])), adc, "ADC")
                # Every BCLK half-period is exact to a tick; LRCLK period matches fs_hz within 100 ppm
                bclk_edges = [t for t, _ in bench.ticks(BCLK)]
                self.assertGreater(len(bclk_edges), 700)
                halves = [b - a for a, b in zip(bclk_edges, bclk_edges[1:])]
                self.assertEqual(halves, [half_ticks] * (len(bclk_edges) - 1), "exact BCLK half-periods")
                lr_edges = [t for t, _ in bench.ticks(LRCLK)]
                lr_halves = [b - a for a, b in zip(lr_edges[2:], lr_edges[3:])]  # skip startup preamble
                self.assertEqual(lr_halves, [32 * half_ticks] * len(lr_halves), "exact LRCLK half-frames")
                measured_fs = 256 * CLOCK_HZ / (64 * half_ticks)
                ppm = abs(measured_fs - fs_hz) / fs_hz * 1e6
                self.assertLess(ppm, 100, f"sample rate error {ppm:.1f} ppm >= 100 ppm")
                self.assertEqual(sigrok_i2s(bench, BCLK, LRCLK, SDOUT)[:11], dac + [(0, 0)] * 3, "sigrok, DAC")
                self.assertEqual(sigrok_i2s(bench, BCLK, LRCLK, SDIN)[:8], adc, "sigrok, ADC")


if __name__ == "__main__":
    unittest.main()
