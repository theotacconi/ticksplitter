#!/usr/bin/env python3
"""UART transmitter and receiver judged by the reference UART devices: random bytes back to
back; TX at integer, fractional and standard baud rates (115200 baud, 8 ppm; every edge on
the tick grid with zero drift), RX with a transmitter 3 % fast or slow and with framing errors,
and over random settings inside what it promises (rates from 8 to 320 clocks/bit, the
transmitter up to 3 % off, edges off by up to 1/16 bit, gaps from none, the bytes with the
longest runs). Full duplex on one SM through the PAU: both directions at once, TX edges on the
tick grid at integer and fractional rates, a framing error. Autobaud: the rate learned from a
leading 0x55 via timed input A, then random bytes back to back from 10 to 511.9 clocks/bit
(including sub-clock edges measured to <= 18 ticks). Every line, sent or received, is read by
sigrok's UART decoder as well: the same bytes."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench, EdgeScript                      # noqa: E402
from devices import UartRx, UartTx                       # noqa: E402
from sigrok import uart as sigrok_bytes                  # noqa: E402
from seeds import seeded                                 # noqa: E402

TX_UNIT = 1                                              # 2 ticks/unit in uart_tx.asm / uart_rx.asm


def uart_edges_script(pin, bit_ticks, data, start_ticks=40 * 256):
    """Sub-clock EdgeScript for 8N1 UART frames at exact tick period `bit_ticks`."""
    steps, t, prev = [(0, {pin: 1})], float(start_ticks), 1
    for byte in data:
        for lv in [0] + [byte >> i & 1 for i in range(8)] + [1]:
            if lv != prev:
                steps.append((round(t), {pin: lv}))
                prev = lv
            t += bit_ticks
    return EdgeScript(steps), round(t)


class UartTxTest(unittest.TestCase):

    def check(self, bit_clocks, n_bytes=30, max_ppm=None):
        data = seeded(round(bit_clocks * 10)).choices(range(256), k=n_bytes)
        x = round(bit_clocks * 256 / (1 << TX_UNIT))
        actual_bit_ticks = x << TX_UNIT
        actual_bit = actual_bit_ticks / 256
        if max_ppm is not None:
            ppm = abs(actual_bit - bit_clocks) / bit_clocks * 1e6
            self.assertLessEqual(ppm, max_ppm, f"rate error {ppm:.1f} ppm")
        bench = Bench(pullups=1)                         # UART lines idle high
        bench.load(0, (HERE / "uart_tx.asm").read_text(), x=x)
        rx = bench.add(UartRx(0, round(actual_bit)))
        bench.send(0, data)
        bench.start(1)
        bench.run(int(actual_bit * 10 * (len(data) + 2)))
        self.assertEqual(rx.frames, data)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late, "every timed edge on time")
        self.assertEqual(sigrok_bytes(bench, 0, actual_bit), data, "sigrok")

        # Tick-level check: every single edge of the entire back-to-back stream on the tick grid
        line = [b for d in data for b in [0] + [d >> i & 1 for i in range(8)] + [1]]
        want_edges = [(i, line[i]) for i in range(len(line)) if (i == 0 or line[i] != line[i - 1])]
        got = bench.ticks(0)
        self.assertEqual(len(got), len(want_edges))
        t0 = got[0][0]
        for (k, lv), (inst, glv) in zip(want_edges, got):
            self.assertEqual(glv, lv)
            self.assertEqual(inst - t0, k * actual_bit_ticks,
                             f"bit {k} edge on the tick grid (zero drift)")

    def test_integer_rate(self):
        self.check(24.0, max_ppm=0)                      # 2.083 Mbaud at 50 MHz

    def test_fractional_rate(self):
        self.check(20.5, max_ppm=0)                      # 2.439 Mbaud at 50 MHz: 0-tick jitter

    def test_115200_baud(self):
        self.check(50e6 / 115200, n_bytes=12, max_ppm=10)   # 115200 baud at 50 MHz (8 ppm)


def promised(bit: float, err: float, jitter: float) -> bool:
    """uart_rx.asm's bounds: a transmitter off by `err`, edges off by `jitter` bit, `bit` clocks."""
    return (bit * (0.5 - 10 * abs(err) - 2 * jitter) >= 2
            and bit * (1.5 - 11 * abs(err) - 2 * jitter) >= 11)


class UartRxTest(unittest.TestCase):

    def run_rx(self, bit, data, gap=0.0, stop_low=frozenset(), tx_bit=None,
               jitter=0.0, seed=0):
        x = round(bit * 256 / (1 << TX_UNIT))
        y = round(bit * 128 / (1 << TX_UNIT))
        bench = Bench(pullups=1 << 3)
        bench.load(0, (HERE / "uart_rx.asm").read_text(), x=x, y=y)
        wire_bit = tx_bit or bit
        tx = bench.add(UartTx(3, wire_bit, data, start=20, gap=gap, stop_low=stop_low,
                              jitter=jitter, seed=seed))
        bench.start(1)
        bench.run(tx.end + 40 + round(2 * wire_bit))
        self.assertEqual(sigrok_bytes(bench, 3, wire_bit), data, "sigrok")
        self.assertEqual(len(sigrok_bytes(bench, 3, wire_bit, warnings=True)), len(stop_low),
                         "sigrok: a framing error for each low stop bit")
        self.assertFalse(bench.chip.sms[0].late, "no late sample")
        self.assertFalse(bench.chip.sms[0].overrun, "no channel A overrun")
        return bench, [w >> 8 for w in bench.received[0]]

    def test_glitch_on_idle_line(self):
        """A 3-clock low pulse on the idle line is no start bit: the next byte comes in whole."""
        bit = 32.0
        frame = [0] + [0xA5 >> i & 1 for i in range(8)] + [1]
        edges = [(round(60 * 256 + i * bit * 256), {3: lv}) for i, lv in enumerate(frame)
                 if i == 0 or lv != frame[i - 1]]
        steps = EdgeScript([(0, {3: 1}), (10 * 256, {3: 0}), (13 * 256, {3: 1})] + edges)
        end = round(60 * 256 + 10 * bit * 256)
        bench = Bench(pullups=1 << 3)
        bench.load(0, (HERE / "uart_rx.asm").read_text(), x=round(bit * 128), y=round(bit * 64))
        bench.add(steps)
        bench.start(1)
        bench.run(end // 256 + 80)
        self.assertEqual([w >> 8 for w in bench.received[0]], [0xA5])
        self.assertFalse(bench.chip.sms[0].irq_flags[0], "no framing error")
        self.assertFalse(bench.chip.sms[0].late)

    def test_back_to_back(self):
        data = seeded(7).choices(range(256), k=30)
        for bit in (8.0, 32.0):
            with self.subTest(bit=bit):
                bench, got = self.run_rx(bit, data)
                self.assertEqual(got, data)
                self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_baud_tolerance(self):
        """A transmitter 3 % fast or slow: sampling in the middle of each bit still reads it."""
        data = seeded(9).choices(range(256), k=20)
        for tx_bit in (31, 33):                          # receiver: 32 clocks a bit
            with self.subTest(tx_bit=tx_bit):
                bench, got = self.run_rx(32.0, data, gap=0.5, tx_bit=tx_bit)
                self.assertEqual(got, data)
                self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_sweep(self):
        """Random settings inside what uart_rx.asm promises: rates from 8 to 320 clocks/bit
        (including fractional), a transmitter fast or slow and every bit's edge off by up to
        1/16 bit within its two bounds, back to back or with gaps, 0x00 and 0xFF (the longest
        runs) among the bytes. Every byte read, no framing error, no late sample or overrun."""
        rnd = seeded(13)
        for trial in range(10):
            bit = rnd.choice([8.0, 10.5, 16.0, 24.0, rnd.uniform(32.0, 320.0)])
            off = rnd.uniform(-0.03, 0.03)
            while not promised(bit, off, 1 / 16):
                off /= 1.25
            data = [0x00, 0xFF] + [rnd.randrange(256) for _ in range(rnd.randrange(4, 16))]
            rnd.shuffle(data)
            gap = [rnd.choice([0, 0, 0.25, 2]) for _ in data]
            with self.subTest(trial=trial, bit=f"{bit:.2f}", off=f"{off:+.2%}"):
                bench, got = self.run_rx(bit, data, gap=gap, tx_bit=bit * (1 + off),
                                         jitter=bit / 16, seed=rnd.randrange(1 << 30))
                self.assertEqual(got, data)
                self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_at_its_bounds(self):
        """The two bounds' corners, back to back, both sides: 0x00 and 0xFF, 0x55 (an edge every
        bit), 0x80 then 0x00 (a stop bit's edge right after the last sample)."""
        data = [0x00, 0xFF] * 4 + [0x55] * 4 + [0x80, 0x00] * 4
        for bit, err, jitter in ((8.0, 0.011, 0), (8.0, 0, 0.06), (10.0, 0.02, 0.049),
                                 (16.0, 0.03, 0.037), (27.0, 0.03, 1 / 16)):
            self.assertTrue(promised(bit, err, jitter))
            for off in (-err, err):
                for seed in range(3):
                    with self.subTest(bit=bit, off=off, jitter=jitter, seed=seed):
                        bench, got = self.run_rx(bit, data, tx_bit=bit * (1 + off),
                                                 jitter=bit * jitter, seed=seed)
                        self.assertEqual(got, data)
                        self.assertFalse(bench.chip.sms[0].irq_flags[0])

    def test_framing_error(self):
        data = [0x11, 0x22, 0x33, 0x44]
        bench, got = self.run_rx(8.0, data, gap=1, stop_low={1})
        self.assertEqual(got, [0x11, 0x33, 0x44], "the frame with a low stop bit is dropped")
        self.assertTrue(bench.chip.sms[0].irq_flags[0])


class UartDuplexTest(unittest.TestCase):

    def run_duplex(self, out, into, bit=16.0, stop_low=frozenset()):
        half = round(bit * 128)
        actual_bit = 2 * half / 256
        bench = Bench(pullups=0b11)
        bench.load(0, (HERE / "uart_duplex.asm").read_text(), pau_half=half)
        rx = bench.add(UartRx(0, round(actual_bit)))
        tx = bench.add(UartTx(1, actual_bit, into, start=50, stop_low=stop_low))
        bench.send(0, out)
        bench.start(1)
        bench.run(max(tx.end, round(actual_bit * 12 * len(out))) + 400)
        return bench, rx, half

    def check_tx_ticks(self, bench, bit_ticks):
        """Every edge inside every transmitted frame falls on the exact tick bit grid."""
        edges = bench.ticks(0)
        self.assertTrue(edges)
        t_start = None
        for inst, lv in edges:
            if t_start is None or inst - t_start >= 10 * bit_ticks:
                self.assertEqual(lv, 0, "frame begins with falling start bit")
                t_start = inst
            else:
                self.assertEqual((inst - t_start) % bit_ticks, 0,
                                 "in-frame TX edge on the tick grid")

    def test_both_directions_at_once(self):
        rnd = seeded(11)
        for bit in (5.0, 16.0, 20.5):
            with self.subTest(bit=bit):
                out = [rnd.randrange(256) for _ in range(40)]
                into = [rnd.randrange(256) for _ in range(40)]
                bench, rx, half = self.run_duplex(out, into, bit=bit)
                actual_bit = 2 * half / 256
                self.assertEqual(rx.frames, out)
                if bit == int(bit):
                    self.assertEqual(rx.skew, 0, "every TX edge on the clock bit grid")
                self.check_tx_ticks(bench, 2 * half)
                self.assertEqual([w >> 8 for w in bench.received[0]], into)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].irq_flags[0])
                self.assertEqual(sigrok_bytes(bench, 0, actual_bit), out, "sigrok, the chip's TX")
                self.assertEqual(sigrok_bytes(bench, 1, actual_bit), into, "sigrok, the chip's RX")

    def test_framing_error(self):
        bench, rx, _ = self.run_duplex([0x55], [0x11, 0x22, 0x33], stop_low={1})
        self.assertTrue(bench.chip.sms[0].irq_flags[0])
        self.assertEqual(rx.frames, [0x55])


class UartAutobaudTest(unittest.TestCase):

    def test_rates(self):
        for bit, count in ((10.0, 30), (12.0, 30), (37.3, 30), (60.7, 30), (50e6 / 115200, 10), (511.9, 4)):
            with self.subTest(bit=f"{bit:.2f}"):
                data = seeded(int(bit)).choices(range(256), k=count)
                bench = Bench(pullups=1)
                bench.load(0, (HERE / "uart_autobaud.asm").read_text())
                tx = bench.add(UartTx(0, bit, [0x55] + data, start=40))
                bench.start(1)
                bench.run(tx.end + round(2 * bit))
                words = bench.received[0]
                self.assertLessEqual(abs((words[0] << 4) / 256 - 8 * bit), 0.6,
                                     "8 bit times measured within UartTx clock rounding")
                self.assertEqual([w >> 8 for w in words[1:]], data)
                self.assertEqual(sigrok_bytes(bench, 0, bit), [0x55] + data, "sigrok")
                self.assertFalse(bench.chip.sms[0].irq_flags[0])
                self.assertFalse(bench.chip.sms[0].overrun)

    def test_subclock_precision(self):
        """Sub-clock edges (EdgeScript) at a fractional rate: 8 bit times measured to <= 18 ticks."""
        bit_ticks = 37.3 * 256
        data = seeded(37).choices(range(256), k=20)
        bench = Bench(pullups=1)
        bench.load(0, (HERE / "uart_autobaud.asm").read_text())
        script, end_ticks = uart_edges_script(0, bit_ticks, [0x55] + data)
        bench.add(script)
        bench.start(1)
        bench.run(end_ticks // 256 + round(2 * 37.3))
        words = bench.received[0]
        self.assertLessEqual(abs((words[0] << 4) - 8 * bit_ticks), 18,
                             "8 bit times measured to <= 18 ticks (1.4 ns at 50 MHz)")
        self.assertEqual([w >> 8 for w in words[1:]], data)
        self.assertEqual(sigrok_bytes(bench, 0, 37.3), [0x55] + data, "sigrok")
        self.assertFalse(bench.chip.sms[0].irq_flags[0])


if __name__ == "__main__":
    unittest.main()
