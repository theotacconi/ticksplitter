#!/usr/bin/env python3
"""SENT (SAE J2716) receiver fed by the reference SENT sensor: fast-channel frames of a status
nibble, six data nibbles and CRC4 back to back, nominal 3 us tick (50 MHz, 160 ns measurement
unit), +-20 % sensor clock, low times of 4 and 5 ticks; every nibble and CRC4 checked on chip
(good frames and wrong CRC); random sweep across tick rates (1.6 to 8 us at 50 MHz), +-20 % clock
tolerance, 4 or 5 tick low times, and +-1/8 tick edge jitter; plus sub-clock edges at 0.5 us/tick
via EdgeScript. Zero event overruns throughout.
Not covered: the pause pulse, the slow serial channel."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, EdgeScript                      # noqa: E402
from devices import SentTx, sent_crc4                    # noqa: E402
from seeds import seeded                                 # noqa: E402

LINE = 0                                                 # pin as in the program
TICK = 150                                               # 3 us at 50 MHz
CRC_OK = 1 << 4                                          # on the CRC nibble's word


def cfg_for(nom_tick_clocks: float) -> tuple[int, int]:
    """Choose (unit, y) so nominal sync S is in [504, 1120] units (tick in [9, 20] units)."""
    tick_ticks = nom_tick_clocks * 256
    for unit in range(16):
        if 9.0 <= tick_ticks / (1 << unit) <= 20.0:
            s0 = round(56 * tick_ticks / (1 << unit))
            return unit, 8 * s0 + 1
    raise ValueError(f"tick {nom_tick_clocks} clocks out of range")


def frames_from(words: list[int]) -> list[tuple[int, int, list[int], int, bool]]:
    """(4 S, status, data, crc, CRC good) for every sync word (> 31) followed by 8 nibbles."""
    out = []
    for i, w in enumerate(words):
        nib = words[i + 1:i + 9]
        if w > 31 and len(nib) == 8 and all(n < 32 for n in nib):
            out.append((w, nib[0] & 0xF, [n & 0xF for n in nib[1:7]], nib[7] & 0xF,
                        bool(nib[7] & CRC_OK)))
    return out


class Sent(unittest.TestCase):

    def run_sensor(self, frames, scale=1.0, low=5, nom_tick=TICK, jitter=0, seed=0,
                   glitch=(), glitch_pulse=(320, 384)):
        bench = Bench(pullups=1 << LINE)
        if nom_tick == TICK:
            prog = bench.load(0, (HERE / "sent_rx.asm").read_text())
            unit = prog.config()["unit"]
        else:
            unit, y = cfg_for(nom_tick)
            bench.load(0, (HERE / "sent_rx.asm").read_text(), unit=unit, y=y)
        sensor = bench.add(SentTx(LINE, frames, nom_tick * scale, start=2000, low=low,
                                  jitter=jitter, seed=seed, glitch=glitch,
                                  glitch_pulse=glitch_pulse))
        bench.start(1)
        bench.run(sensor.end + 2000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)
        return frames_from(bench.received[0]), unit, bench

    def test_frames(self):
        rng = seeded(11)
        for scale, low in ((1.0, 5), (0.8, 5), (1.2, 5), (1.0, 4), (0.8, 4), (1.2, 4)):
            with self.subTest(scale=scale, low=low):
                frames = [(rng.randrange(16), [rng.randrange(16) for _ in range(6)])
                          for _ in range(6)]
                got, unit, _ = self.run_sensor(frames, scale, low)
                self.assertEqual([(s, d, c, ok) for _, s, d, c, ok in got],
                                 [(s, d, sent_crc4(d), True) for s, d in frames])
                for sync, *_ in got:                     # 4 x sync in 2^U-tick units (160 ns)
                    expected = 56 * TICK * 256 * scale / (1 << unit)
                    self.assertAlmostEqual(sync / 4, expected, delta=1.5)

    def test_sweep(self):
        """Random settings inside what sent_rx.asm promises: nominal tick from 80 to 400 clocks
        (1.6 to 8 us at 50 MHz), tick +-20 % fast or slow, low times of 4 or 5 ticks, every
        falling edge moved by up to +-1/8 tick, nibbles 0 and 15 among the data, zero overruns."""
        rnd = seeded(17)
        for trial in range(4):
            nom_tick = rnd.uniform(80.0, 400.0)
            scale, low = rnd.uniform(0.8, 1.2), rnd.choice([4, 5])
            frames = [(rnd.randrange(16), [rnd.choice([0, 15, rnd.randrange(16)]) for _ in range(6)])
                      for _ in range(4)]
            tick = nom_tick * scale
            with self.subTest(trial=trial, nom_tick=f"{nom_tick:.1f}", scale=f"{scale:.3f}", low=low):
                got, _, _ = self.run_sensor(frames, scale, low, nom_tick, tick / 8, rnd.randrange(1 << 30))
                self.assertEqual([(s, d, c, ok) for _, s, d, c, ok in got],
                                 [(s, d, sent_crc4(d), True) for s, d in frames])

    def test_every_value_and_a_wrong_crc(self):
        frames = [(v, [v, 15 - v, v, 15 - v, v, 15 - v]) for v in range(16)]
        bad = [3, 1, 4, 1, 5, 9]
        frames[5] = (2, bad, sent_crc4(bad) ^ 0b0100)
        got, _, _ = self.run_sensor(frames, 1.13)
        self.assertEqual(len(got), len(frames))
        for (_, s, d, c, ok), frame in zip(got, frames):
            self.assertEqual((s, d, c), (frame[0], frame[1], frame[2] if len(frame) > 2
                                         else sent_crc4(frame[1])))
            self.assertEqual(ok, len(frame) == 2, f"CRC verdict of {frame}")

    def test_subclock_fast_rate(self):
        """Sub-clock falling edges at a fast SENT rate (0.5 us/tick = 25 clocks/tick at 50 MHz,
        fractional phase): channel A timestamps decode every nibble and CRC with zero overrun."""
        frames = [(0xA, [0x0, 0xF, 0x5, 0xA, 0x3, 0xC]), (0x1, [0x1, 0x2, 0x3, 0x4, 0x5, 0x6])]
        tick_ticks = 25.37 * 256                         # non-integer clocks/tick
        steps, t = [], 500.41 * 256
        for status, data in frames:
            crc = sent_crc4(data)
            for n in [56] + [12 + v for v in [status, *data, crc]]:
                steps += [(round(t), {LINE: 0}), (round(t + 5 * tick_ticks), {LINE: None})]
                t += n * tick_ticks
        steps += [(round(t), {LINE: 0}), (round(t + 5 * tick_ticks), {LINE: None})]
        unit, y = cfg_for(25.0)
        bench = Bench(pullups=1 << LINE)
        bench.load(0, (HERE / "sent_rx.asm").read_text(), unit=unit, y=y)
        bench.add(EdgeScript(steps))
        bench.start(1)
        bench.run(round(t / 256) + 1000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)
        got = frames_from(bench.received[0])
        self.assertEqual([(s, d, c, ok) for _, s, d, c, ok in got],
                         [(s, d, sent_crc4(d), True) for s, d in frames])

    def test_line_rise_glitch(self):
        """A 25-40 ns fall/rise glitch pair across different half-clocks after SENT open-drain
        rising edges (sync, status, min/max nibbles, CRC, fast clock, fast tick rate, and initial
        rising edge) must not be taken as a pulse or overrun channel A."""
        frames = [(0x5, [0x0, 0xF, 0xA, 0x5, 0x3, 0xC]),
                  (0xA, [0x1, 0x2, 0x3, 0x4, 0x5, 0x6])]
        expect = [(s, d, sent_crc4(d), True) for s, d in frames]
        # 1-based rises: 1 sync, 2 status, 3 nibble 0 (val 0, shortest 12 ticks), 4 nibble 1 (val 15),
        # 9 CRC, 10 second sync, ..., 19 trailing (19 clean rises).
        cases = [
            ("sync", [1], 1.0, 5, TICK, (320, 384)),
            ("status", [2], 1.0, 5, TICK, (320, 384)),
            ("min_nibble", [3], 1.0, 5, TICK, (512, 512)),
            ("max_nibble", [4], 1.0, 5, TICK, (320, 384)),
            ("crc", [9], 1.0, 5, TICK, (512, 512)),
            ("multi_fast_clk", [1, 2, 3, 4, 9, 10, 14, 18], 0.8, 5, TICK, (320, 384)),
            ("multi_fast_rate", [1, 2, 3, 9, 10, 18], 0.8, 5, 80, (512, 512)),
        ]
        for name, rises, scale, low, nom_tick, pulse in cases:
            with self.subTest(pos=name):
                got, _, bench = self.run_sensor(frames, scale=scale, low=low, nom_tick=nom_tick,
                                                glitch=rises, glitch_pulse=pulse)
                self.assertEqual([(s, d, c, ok) for _, s, d, c, ok in got], expect)
                line_rises = [t for t, lv in bench.ticks(LINE) if lv == 1]
                self.assertEqual(len(line_rises), 19 + len(rises), "glitch rise(s) actually occurred")

        # Initial rising edge with a slow-rise glitch before the first frame (tests init blanking)
        with self.subTest(pos="init_rise"):
            tick_ticks = TICK * 256
            steps = [(0, {LINE: 0}), (500 * 256, {LINE: None}),
                     (500 * 256 + 320, {LINE: 0}), (500 * 256 + 704, {LINE: None})]
            t = 2000 * 256
            for status, data in frames[:1]:
                crc = sent_crc4(data)
                for n in [56] + [12 + v for v in [status, *data, crc]]:
                    steps += [(t, {LINE: 0}), (t + 5 * tick_ticks, {LINE: None})]
                    t += n * tick_ticks
            steps += [(t, {LINE: 0}), (t + 5 * tick_ticks, {LINE: None})]
            bench = Bench(pullups=1 << LINE)
            bench.load(0, (HERE / "sent_rx.asm").read_text())
            bench.add(EdgeScript(steps))
            bench.start(1)
            bench.run(t // 256 + 2000)
            self.assertEqual(bench.errors(), [])
            self.assertFalse(bench.chip.sms[0].overrun)
            self.assertGreater(bench.received[0][0], 31, "first word must be sync, not bogus glitch nibble")
            got = frames_from(bench.received[0])
            self.assertEqual([(s, d, c, ok) for _, s, d, c, ok in got], expect[:1])


if __name__ == "__main__":
    unittest.main()
