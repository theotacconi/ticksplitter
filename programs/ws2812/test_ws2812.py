#!/usr/bin/env python3
"""WS2812B LED chain driven by the program and judged by the reference chain: every high and low
time within +-150 ns on the clock grid and exact to a tick (<= 2 ticks, < 1 ns; 0 ppm bit period)
at 48 MHz and 50 MHz via timed output; two frames latched by the 50 us low gap when the FIFO runs
empty. sigrok's WS281x decoder reads the same colours and the two latches.
Not covered: a TX FIFO that runs dry for 50 us or more inside a frame latches the LEDs early
(WS2812B parts from about 2017 latch only after 280 us)."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import Ws2812Chain                          # noqa: E402
from sigrok import ws2812 as sigrok_ws2812               # noqa: E402
from seeds import seeded                                 # noqa: E402

DIN, LEDS = 0, 4                                         # pin as in the program
UNIT = 2                                                 # 4 ticks/unit as in ws2812.asm


def words(colours):
    """(G, R, B) per LED -> 16-bit words, MSB first."""
    bits = "".join(f"{g:08b}{r:08b}{b:08b}" for g, r, b in colours)
    bits += "0" * (-len(bits) % 16)
    return [int(bits[i:i + 16], 2) for i in range(0, len(bits), 16)]


class Ws2812(unittest.TestCase):

    def test_two_frames(self):
        rng = seeded(5)
        for mhz in (48, 50):
            with self.subTest(mhz=mhz):
                frames = [[tuple(rng.randrange(256) for _ in range(3)) for _ in range(LEDS)] for _ in range(2)]
                ticks_per_ns = mhz * 256 / 1000
                x = round(400 * ticks_per_ns / (1 << UNIT))
                y = round(450 * ticks_per_ns / (1 << UNIT))
                bench = Bench()
                bench.load(0, (HERE / "ws2812.asm").read_text(), x=x, y=y)
                chain = bench.add(Ws2812Chain(DIN, LEDS, 1000 / mhz))
                bench.send(0, words(frames[0]))
                bench.start(1)
                bench.run(9000)                          # 96 bits, then the >50 us latch
                bench.send(0, words(frames[1]))
                bench.run(9000)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "every timed edge on time")
                self.assertEqual(chain.frames, frames)
                self.assertEqual(sigrok_ws2812(bench, DIN, mhz * 1e6), frames, "sigrok")

                # Tick-level check: exact pulse widths and period on every bit of both frames
                edges = bench.ticks(DIN)
                expected_bits = [int(b) for f in frames for g, r, b in f
                                 for b in f"{g:08b}{r:08b}{b:08b}"]
                self.assertEqual(len(edges), 2 * len(expected_bits))
                period_ticks = round(1250 * ticks_per_ns)
                for i, bit in enumerate(expected_bits):
                    t_rise, lv_r = edges[2 * i]
                    t_fall, lv_f = edges[2 * i + 1]
                    self.assertEqual((lv_r, lv_f), (1, 0))
                    want_high = (800 if bit else 400) * ticks_per_ns
                    self.assertLessEqual(abs((t_fall - t_rise) - want_high), 2,
                                         f"bit {i} high width exact to <= 2 ticks")
                    if i + 1 < len(expected_bits) and (i + 1) % (24 * LEDS) != 0:
                        t_next, _ = edges[2 * i + 2]
                        self.assertEqual(t_next - t_rise, period_ticks,
                                         f"bit {i} period on the tick grid")


if __name__ == "__main__":
    unittest.main()
