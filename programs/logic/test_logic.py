#!/usr/bin/env python3
"""Logic analyzer: the host writes the trigger condition at run time (ALU destination COND)
and the sample count; the samples are the 14 input pins, timed with @t at 3 or 6 clocks/sample
without jitter or late samples. Triggers: a pin rising, a pin falling (an inverted condition,
pin 12 on ui_in), an IRQ flag the host sets, the other SM's IRQ flag (a capture started by the
UART receiver's framing error). Edge intervals (timed input A): every sub-clock edge of a random
waveform measured to <= 2 ticks (156 ps at 50 MHz) at U = 0 and within 1 unit with zero drift
at U = 9. A recording of all pins (SM status: a pin changed): every change of a random waveform
on the 13 input pins, with the exact clocks between changes. Two pins in one stream (timed
inputs A and B): each edge's pin and level in order, edges of the two pins within a clock of each
other among them, every time within a unit of 4 ticks; a gap of 1000 clocks saturates and the
edges after it are timed again."""
import itertools
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from asm import condition                                # noqa: E402
from bench import Bench, EdgeScript, Script              # noqa: E402
from devices import UartTx                               # noqa: E402
from seeds import seeded                                 # noqa: E402

PADS_IN = 0xF8FF                                         # pins with an input pad (HOST.md)


def wave(n, seed, trigger_pin=None, rise=True, at=0):
    """n clocks of random levels on the input pins; trigger_pin held at the idle level until
    clock `at`, then at the active one."""
    rnd = seeded(seed)
    levels = []
    for t in range(n):
        v = rnd.getrandbits(16) & PADS_IN
        if trigger_pin is not None:
            v = v & ~(1 << trigger_pin) | (int(t >= at) == rise) << trigger_pin
        levels.append(v)
    return levels


def run(levels, trigger, n, period=3, irq_at=None):
    bench = Bench()
    bench.load(0, (HERE / "logic_analyzer.asm").read_text(), y=period)
    bench.add(Script([(t, {p: v >> p & 1 for p in range(16) if PADS_IN >> p & 1})
                      for t, v in enumerate(levels)]))
    bench.send(0, [trigger, n - 1])
    bench.start(1)
    if irq_at is not None:
        bench.run(irq_at)
        bench.write(0, 0x10, 1 << (8 + (trigger & 7)))       # IRQ: set the flag
    bench.run(len(levels) - bench.t)
    return bench, bench.received[0]


class LogicAnalyzer(unittest.TestCase):

    def offset(self, samples, levels, step):
        """The clock of sample 0, the same for every sample."""
        starts = [t for t in range(len(levels) - step * len(samples))
                  if all(levels[t + step * k] == s for k, s in enumerate(samples))]
        self.assertEqual(len(starts), 1, "every sample is the pins of one clock, exact period apart")
        return starts[0]

    def test_pin_rising(self):
        levels = wave(600, 1, trigger_pin=5, at=200)
        bench, samples = run(levels, condition("gpio 5"), 100, period=3)
        self.assertEqual(len(samples), 100)
        self.assertFalse(bench.chip.sms[0].late, "no late sample")
        self.assertIn(self.offset(samples, levels, 3) - 200, range(0, 5), "within 4 clocks")

    def test_pin_falling_slower(self):
        levels = wave(1500, 2, trigger_pin=12, rise=False, at=300)
        bench, samples = run(levels, condition("!gpio 12"), 150, period=6)
        self.assertEqual(len(samples), 150, "more than the FIFO holds: the host reads along")
        self.assertFalse(bench.chip.sms[0].late, "no late sample")
        self.assertEqual(self.offset(samples, levels, 6) - 300, 3,
                         "exact 3-clock trigger latency regardless of sample period")

    def test_irq_flag(self):
        levels = wave(500, 3)
        bench, samples = run(levels, condition("irq 2"), 50, period=3, irq_at=150)
        self.assertFalse(bench.chip.sms[0].late, "no late sample")
        self.assertEqual(self.offset(samples, levels, 3) - 150, 2,
                         "first sample is pins 2 clocks after host sets flag")

    def test_peer_irq(self):
        """SM 0 receives UART bytes and raises IRQ 0 at a framing error; SM 1 captures from
        there, triggered by its peer's flag."""
        bench = Bench(pullups=1 << 3)
        bench.load(0, (HERE.parent / "uart" / "uart_rx.asm").read_text(), x=1024, y=512)  # 8 clk/bit
        bench.load(1, (HERE / "logic_analyzer.asm").read_text())
        tx = bench.add(UartTx(3, 8, [0x11, 0x22, 0x33], start=20, gap=1, stop_low={1}))
        bench.send(1, [condition("peer_irq 0"), 39])
        bench.start(0b11)
        flagged = first = None
        while bench.t < tx.end + 150:
            bench.run(1)
            if flagged is None and bench.chip.sms[0].irq_flags[0]:
                flagged = bench.t
            if first is None and (bench.chip.sms[1].rx_level or bench.received[1]):
                first = bench.t                                # the first sample pushed
        self.assertEqual(len(bench.received[1]), 40)
        self.assertFalse(bench.chip.sms[1].late, "no late sample")
        self.assertEqual(first - flagged, 4, "sampling starts immediately after peer IRQ")
        self.assertEqual([w >> 3 & 1 for w in bench.received[1]], [bench.trace[t - 2] >> 3 & 1
                         for t in range(first - 1, first - 1 + 40 * 3, 3)],
                         "the RX line, every 3 clocks")


class EdgeTimes(unittest.TestCase):

    def run_edges(self, unit, min_ticks, max_ticks, seed):
        rnd = seeded(seed)
        edges, t = [], 30 * 256
        for _ in range(60):
            t += rnd.randrange(min_ticks, max_ticks)
            edges.append(t)
        bench = Bench()
        bench.load(0, (HERE / "edges.asm").read_text(), unit=unit)
        bench.add(EdgeScript([(0, {0: 0})] + [(e, {0: (k + 1) & 1}) for k, e in enumerate(edges)]))
        bench.start(1)
        bench.run(edges[-1] // 256 + 30)
        self.assertFalse(bench.chip.sms[0].overrun, "no channel A overrun")
        level, *intervals = bench.received[0]
        self.assertEqual((level & 1, len(intervals)), (0, len(edges) - 1),
                         "initial level, then every inter-edge interval")
        return [b - a for a, b in zip(edges, edges[1:])], intervals

    def test_tick_resolution_unit_0(self):
        true_ticks, got = self.run_edges(0, 5 * 256, 40 * 256, 6)
        self.assertTrue(all(abs(g - t) <= 2 for g, t in zip(got, true_ticks)),
                        "every sub-clock interval within <= 2 ticks (156 ps at 50 MHz)")
        self.assertLessEqual(abs(sum(got) - sum(true_ticks)), 2, "no cumulative drift")

    def test_longer_intervals_unit_9(self):
        unit = 9                                         # 512 ticks (2 clocks) per unit
        scale = 1 << unit
        true_ticks, got = self.run_edges(unit, 5 * scale, 200 * scale, 7)
        self.assertTrue(all(abs(g * scale - t) <= scale + 2 for g, t in zip(got, true_ticks)),
                        "every interval within 1 unit")
        self.assertLessEqual(abs(sum(got) * scale - sum(true_ticks)), scale + 2,
                             "zero cumulative drift across 59 edges")


class TwoPins(unittest.TestCase):

    def test_edges_of_two_pins_in_one_stream(self):
        """edges2.asm: random sub-clock edges on pins 0 and 1, some within a clock of each other,
        and a gap of 1000 clocks: every edge in order with its pin and level; the gap reads 16383
        (or more), and from each end of it every edge's time within 4 ticks (one unit). The data
        keeps to what the program promises: 13 clocks an edge on average (a pair of close edges
        comes 26 clocks or more after the edge before it), and close edges a unit apart or more
        (closer, the two pins' instants can read the same, and A is taken first)."""
        rnd = seeded(12)
        edges, t, lv = [], 30 * 256, [0, 0]
        for k in range(100):
            if k % 2 == 0:
                pair = rnd.random() < 0.5                # half the odd edges a clock or less after
                t += rnd.randrange((26 if pair else 13) * 256, 40 * 256)
            elif pair:
                t += rnd.randrange(4, 256)
            else:
                t += rnd.randrange(13 * 256, 40 * 256)
            t += 1000 * 256 if k == 50 else 0
            p = 1 - edges[-1][1] if k % 2 and pair else rnd.randrange(2)   # on the other pin
            lv[p] ^= 1
            edges.append((t, p, lv[p]))
        bench = Bench()
        bench.load(0, (HERE / "edges2.asm").read_text())
        bench.add(EdgeScript([(0, {0: 0, 1: 0})] + [(e, {p: v}) for e, p, v in edges]))
        bench.start(1)
        bench.run(edges[-1][0] // 256 + 40)
        self.assertFalse(bench.chip.sms[0].overrun, "no event queue overrun")
        words = bench.received[0]
        self.assertEqual([(w >> 1 & 1, w & 1) for w in words], [(p, v) for _, p, v in edges], "pin, level")
        self.assertEqual(words[50] >> 2, 16383, "the gap: 16383")
        for a, b in ((0, 50), (50, 100)):
            times = [edges[a][0] + 4 * s for s in itertools.accumulate(w >> 2 for w in words[a + 1:b])]
            self.assertTrue(all(abs(g - e) <= 4 for g, (e, _, _) in zip(times, edges[a + 1:b])),
                            f"the times of edges {a + 1} to {b - 1}")

    def test_sustained_rate(self):
        """edges2.asm at its promised rate: 300 edges each 13 clocks after the last, on one pin,
        alternating pins, random pins: every edge, no overrun."""
        rnd = seeded(14)
        for how in ("same", "alternate", "random"):
            with self.subTest(how=how):
                edges, lv = [], [0, 0]
                for k in range(300):
                    p = {"same": 0, "alternate": k % 2, "random": rnd.randrange(2)}[how]
                    lv[p] ^= 1
                    edges.append((30 * 256 + 13 * 256 * k + rnd.randrange(256), p, lv[p]))
                bench = Bench()
                bench.load(0, (HERE / "edges2.asm").read_text())
                bench.add(EdgeScript([(0, {0: 0, 1: 0})] + [(e, {p: v}) for e, p, v in edges]))
                bench.start(1)
                bench.run(edges[-1][0] // 256 + 40)
                self.assertFalse(bench.chip.sms[0].overrun, "no event queue overrun")
                self.assertEqual([(w >> 1 & 1, w & 1) for w in bench.received[0]],
                                 [(p, v) for _, p, v in edges], "pin, level")


class Record(unittest.TestCase):

    def test_every_change_of_every_pin(self):
        rnd = seeded(10)
        changes, t, v = [], 40, 0
        for _ in range(80):
            t += rnd.randrange(5, 30)                    # >= 5 clocks apart (5-clock loop)
            v = (v ^ rnd.getrandbits(16)) & PADS_IN or 1
            changes.append((t, v))
        bench = Bench()
        bench.load(0, (HERE / "record.asm").read_text())
        bench.add(Script([(0, {p: 0 for p in range(16) if PADS_IN >> p & 1})] +
                         [(c, {p: v >> p & 1 for p in range(16) if PADS_IN >> p & 1}) for c, v in changes]))
        bench.run(4)                                     # the synchronizer settles
        bench.start(1)
        bench.run(t + 40)
        first, *rest = bench.received[0]
        deltas, pins = rest[0::2], rest[1::2]
        self.assertEqual(first, 0)
        self.assertEqual(pins, [v for _, v in changes])
        self.assertEqual(deltas[1:], [b - a for (a, _), (b, _) in zip(changes, changes[1:])])

    def test_close_changes_share_a_record(self):
        """Two changes 1..6 clocks apart: from 5 on, a record each; closer, one record that
        holds the pins after both."""
        for gap in range(1, 7):
            with self.subTest(gap=gap):
                bench = Bench()
                bench.load(0, (HERE / "record.asm").read_text())
                bench.add(Script([(0, {0: 0, 1: 0}), (50, {0: 1}), (50 + gap, {1: 1})]))
                bench.run(4)
                bench.start(1)
                bench.run(120)
                _, *rest = bench.received[0]
                self.assertEqual(rest[1::2], [1, 3] if gap >= 5 else [3], "the pins of each record")
                if gap >= 5:
                    self.assertEqual(rest[2], gap, "the second record's delta")


if __name__ == "__main__":
    unittest.main()
