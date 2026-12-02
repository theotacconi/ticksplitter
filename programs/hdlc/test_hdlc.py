#!/usr/bin/env python3
"""HDLC transmitter judged by the reference HDLC receiver and tick-exact edge checks: NRZI,
flags, zero insertion after five 1s (also inside the FCS), FCS against CRC-16/X.25, frames of
1 to 20 bytes including bytes that look like flags, at 1 Mbit/s from 50 MHz (0 ppm, every edge
on the tick grid with zero drift) and fast rates; a frame the host cancels is aborted at once
(seven 1s), the next one goes out once the host has loaded the program again. The receiver
program on the other SM gets the same frames from the line with the FCS verdict and flags a
corrupted frame; frames after an idle line of any length; random settings inside what the
receiver promises (rates from 8 to 160 clocks/bit including fractional rates, a line +-4 % fast
or slow with sub-clock jittered edges, flags and idle between frames)."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench, EdgeScript                      # noqa: E402
from chip import IRQ                                     # noqa: E402
from devices import HdlcRx, crc16_x25                    # noqa: E402
from seeds import seeded                                 # noqa: E402

LINE, BIT = 0, 8                                         # pin as in the programs
UNIT = 2                                                 # 4 ticks/unit in hdlc_tx.asm


def y_for(bit_clocks):
    return round(bit_clocks * 128 / (1 << UNIT))


def check_tx_nrzi_ticks(tc, bench, frames, bit_ticks):
    """Every transmitted NRZI edge of all back-to-back frames falls on the exact tick bit grid."""
    edges = bench.ticks(LINE)
    # First edge is initial idle setup (0 -> 1); remaining edges are NRZI transitions (0 bits)
    tc.assertEqual(edges[0][1], 1)
    wire_edges = edges[1:]
    bits = []
    for f in frames:
        bits += flag() + stuffed(f + crc_bytes(f)) + flag()
    # In NRZI, each 0 bit toggles the line starting from 1
    want = []
    level = 1
    for k, b in enumerate(bits):
        if b == 0:
            level ^= 1
            want.append((k, level))
    tc.assertEqual(len(wire_edges), len(want))
    t0 = wire_edges[0][0]
    for (k, lv), (inst, glv) in zip(want, wire_edges):
        tc.assertEqual(glv, lv)
        tc.assertEqual(inst - t0, k * bit_ticks, f"NRZI bit {k} edge on the tick grid")


class Hdlc(unittest.TestCase):

    def test_frames(self):
        rng = seeded(8)
        frames = [[0x7E, 0xFF, 0xFF, 0x7E], [0x00], [0xFF] * 3] + \
                 [[rng.randrange(256) for _ in range(rng.randrange(1, 21))] for _ in range(4)]
        tx_bench = Bench()
        tx_bench.load(0, (HERE / "hdlc_tx.asm").read_text(), y=y_for(BIT))
        rx = tx_bench.add(HdlcRx(LINE, BIT))
        for f in frames:
            tx_bench.send(0, [len(f)] + f)
        tx_bench.start(1)
        tx_bench.run(sum(len(f) + 4 for f in frames) * 8 * BIT * 5 // 4 + 200)
        self.assertEqual((tx_bench.errors(), rx.aborted), ([], 0))
        self.assertFalse(tx_bench.chip.sms[0].late)
        self.assertEqual([f["data"] for f in rx.frames], frames)
        self.assertTrue(all(f["fcs_ok"] for f in rx.frames), "FCS")
        check_tx_nrzi_ticks(self, tx_bench, frames, BIT * 256)

        steps = [(0, {LINE: 1}), *[(t, {LINE: lv}) for t, lv in tx_bench.ticks(LINE)[1:]]]
        rx_bench = Bench()
        rx_bench.load(0, (HERE / "hdlc_rx.asm").read_text(), pau_half=BIT * 128)
        rx_bench.add(EdgeScript(steps))
        rx_bench.start(1)
        rx_bench.run(tx_bench.t + 100)
        self.assertFalse(rx_bench.chip.sms[0].overrun)
        self.assertEqual(received(rx_bench.received[0]), [(f + crc_bytes(f), True) for f in frames])

    def test_1mbit_from_50mhz(self):
        """Default 1 Mbit/s at 50 MHz (H = 6400 ticks, 0 ppm): exact 0-tick edges and loopback."""
        frames = [[0x7E, 0xFF, 0x00], [0xA5, 0x5A, 0x12, 0x34]]
        tx_bench = Bench()
        tx_prog = tx_bench.load(0, (HERE / "hdlc_tx.asm").read_text())
        bit_ticks = tx_prog.config()["y"] << (tx_prog.config()["unit"] + 1)
        self.assertEqual(bit_ticks, 50 * 256, "1 Mbit/s at 50 MHz is 0 ppm")
        rx = tx_bench.add(HdlcRx(LINE, 50))
        for f in frames:
            tx_bench.send(0, [len(f)] + f)
        tx_bench.start(1)
        tx_bench.run(sum(len(f) + 4 for f in frames) * 8 * 50 * 5 // 4 + 500)
        self.assertEqual((tx_bench.errors(), rx.aborted), ([], 0))
        self.assertFalse(tx_bench.chip.sms[0].late)
        self.assertEqual([f["data"] for f in rx.frames], frames)
        self.assertTrue(all(f["fcs_ok"] for f in rx.frames), "FCS")
        check_tx_nrzi_ticks(self, tx_bench, frames, bit_ticks)

        steps = [(0, {LINE: 1}), *[(t, {LINE: lv}) for t, lv in tx_bench.ticks(LINE)[1:]]]
        rx_bench = Bench()
        rx_prog = rx_bench.load(0, (HERE / "hdlc_rx.asm").read_text())
        self.assertEqual(2 * rx_prog.config()["pau_half"], bit_ticks)
        rx_bench.add(EdgeScript(steps))
        rx_bench.start(1)
        rx_bench.run(tx_bench.t + 200)
        self.assertFalse(rx_bench.chip.sms[0].overrun)
        self.assertEqual(received(rx_bench.received[0]), [(f + crc_bytes(f), True) for f in frames])

    def test_abort(self):
        bench = Bench()
        bench.load(0, (HERE / "hdlc_tx.asm").read_text(), y=y_for(BIT))
        rx = bench.add(HdlcRx(LINE, BIT))
        bench.send(0, [20] + list(range(20)))
        bench.start(1)
        bench.run(10 * 8 * BIT)                                    # the opening flag and ~8 bytes
        bench.write(0, IRQ, 1 << 9)                                # the host sets IRQ 1
        bench.run(40 * BIT, until=lambda: bench.chip.sms[0].irq_flags[0])
        self.assertTrue(bench.chip.sms[0].irq_flags[0])
        bench.load(0, (HERE / "hdlc_tx.asm").read_text(), y=y_for(BIT))
        bench.start(1)
        bench.send(0, [2, 0xA5, 0x5A])
        bench.run(8 * 8 * BIT)
        self.assertEqual((rx.aborted, [f["data"] for f in rx.frames]), (1, [[0xA5, 0x5A]]))
        self.assertEqual(bench.errors(), [])

    def test_receiver_flags_a_bad_fcs(self):
        """A reference line with idle, a good frame, a corrupted one, flags back to back."""
        good, bad = [0x7E, 0x01, 0xFF], [0x55, 0xAA]
        bits = (idle(20) + flag() + stuffed(good + crc_bytes(good)) + flag() + flag()
                + stuffed(bad + [0x12, 0x34]) + flag() + idle(20))
        bench = Bench()
        bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=BIT * 128)
        bench.add(EdgeScript(nrzi_ticks(bits)))
        bench.start(0b10)
        bench.run(len(bits) * BIT + 100)
        self.assertFalse(bench.chip.sms[1].overrun)
        self.assertEqual(received(bench.received[1]),
                         [(good + crc_bytes(good), True), (bad + [0x12, 0x34], False)])

    def test_receiver_abort(self):
        """A frame aborted by seven 1s after three bytes, then a good frame: the receiver marks
        the first aborted, so the host drops it, and takes the second whole."""
        cut, good = [0x11, 0x22, 0x33], [0xA5, 0x5A]
        bits = (idle(20) + flag() + stuffed(cut) + [1] * 7 + idle(10)
                + flag() + stuffed(good + crc_bytes(good)) + flag() + idle(20))
        bench = Bench()
        bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=BIT * 128)
        bench.add(EdgeScript(nrzi_ticks(bits)))
        bench.start(0b10)
        bench.run(len(bits) * BIT + 100)
        self.assertFalse(bench.chip.sms[1].overrun)
        self.assertEqual(received(bench.received[1]), [(cut, "aborted"), (good + crc_bytes(good), True)])

    def test_receiver_after_any_idle(self):
        """Frames after an idle line of 7 to 30 bit times, every length a stuffing slot could
        fall on: found on the board, where frames come whenever the host sends them. A
        destuffer counting through the idle deleted the first 0 of a flag after 6k + 5 1s."""
        good = [0x41, 0x7E, 0xFF]
        bits = []
        for n in range(7, 31):
            bits += idle(n) + flag() + stuffed(good + crc_bytes(good)) + flag()
        bits += idle(3)
        bench = Bench()
        bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=BIT * 128)
        bench.add(EdgeScript(nrzi_ticks(bits)))
        bench.start(0b10)
        bench.run(len(bits) * BIT + 100)
        self.assertFalse(bench.chip.sms[1].overrun)
        self.assertEqual(received(bench.received[1]), [(good + crc_bytes(good), True)] * 24)

    def test_receiver_shared_flags(self):
        """Frames sharing their flags, at the promise's corner: 8 clocks a bit, 4 % fast or slow,
        edges off by 1/16 bit. The next frame's first bit comes a bit after the closing flag."""
        frames = [[0x11, 0x22], [0x00, 0x55], [0xFF], [0x7E, 0x01]]
        bits = idle(20) + flag()
        for f in frames:
            bits += stuffed(f + crc_bytes(f)) + flag()
        bits += idle(10)
        for off in (-0.04, 0.0, 0.04):
            for seed in range(3):
                with self.subTest(off=off, seed=seed):
                    bit = 8.0 * (1 + off)
                    bench = Bench()
                    bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=1024)
                    bench.add(EdgeScript(nrzi_ticks(bits, bit=bit, jitter=bit / 16, rnd=seeded(seed))))
                    bench.start(0b10)
                    bench.run(int(len(bits) * bit) + 100)
                    self.assertFalse(bench.chip.sms[1].overrun)
                    self.assertEqual(received(bench.received[1]), [(f + crc_bytes(f), True) for f in frames])

    def test_receiver_sweep(self):
        """Random settings inside what hdlc_rx.asm promises: rates from 8 to 160 clocks/bit
        (including fractional rates and 1 Mbit/s), a line up to 4 % fast or slow, every edge
        up to 1/16 bit off (sub-clock ticks), frames of 1 to 20 bytes rich in 0x00, 0xFF and
        0x7E, one flag between them (shared), more flags, or an idle line."""
        rnd = seeded(18)
        for trial in range(4):
            nom_bit = [8.0, 50.0, rnd.uniform(8.0, 160.0), rnd.uniform(8.0, 160.0)][trial]
            h = round(nom_bit * 128)
            off = rnd.uniform(-0.04, 0.04)
            frames = [[rnd.choice([0x00, 0xFF, 0x7E, rnd.randrange(256)])
                       for _ in range(rnd.randrange(1, 21))] for _ in range(4)]
            bits = idle(rnd.randrange(7, 40)) + flag()
            for f in frames:
                bits += stuffed(f + crc_bytes(f)) + flag()
                bits += rnd.choice([[], [], flag(), flag() * 2, idle(rnd.randrange(7, 30)) + flag()])
            bits += idle(10)
            bit = nom_bit * (1 + off)
            with self.subTest(trial=trial, bit=f"{nom_bit:.2f}", off=f"{off:+.2%}"):
                bench = Bench()
                bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=h)
                bench.add(EdgeScript(nrzi_ticks(bits, bit=bit, jitter=bit / 16, rnd=rnd)))
                bench.start(0b10)
                bench.run(int(len(bits) * bit) + 100)
                self.assertFalse(bench.chip.sms[1].overrun)
                self.assertEqual(received(bench.received[1]), [(f + crc_bytes(f), True) for f in frames])


    def test_receiver_started_bits_before_a_flag(self):
        """The receiver started 1 to 9 idle bits before the first flag: every frame received.
        With 7, the ISR's reset 0 and six 1s made a flag one bit early (seed 46745992612)."""
        for n in range(1, 10):
            bits = idle(n) + flag()
            for _ in range(2):
                bits += stuffed([1, 2, 3] + crc_bytes([1, 2, 3])) + flag()
            bits += idle(10)
            with self.subTest(idle_bits=n):
                bench = Bench()
                bench.load(1, (HERE / "hdlc_rx.asm").read_text(), pau_half=50 * 128)
                bench.add(EdgeScript(nrzi_ticks(bits, start=0, bit=50)))
                bench.start(0b10)
                bench.run(len(bits) * 50 + 100)
                self.assertEqual(received(bench.received[1]), [([1, 2, 3] + crc_bytes([1, 2, 3]), True)] * 2)

def crc_bytes(data):
    fcs = crc16_x25(data)
    return [fcs & 0xFF, fcs >> 8]


def received(words):
    """RX FIFO words -> [(bytes, FCS ok)], an aborted frame as (bytes, "aborted")."""
    frames, data = [], []
    for w in words:
        if w & 1:
            frames.append((data, "aborted" if w & 4 else bool(w & 2)))
            data = []
        else:
            data.append(w >> 8)
    return frames


def idle(n):
    return [1] * n


def flag():
    return [0, 1, 1, 1, 1, 1, 1, 0]


def stuffed(data):
    bits, ones = [], 0
    for b in [byte >> i & 1 for byte in data for i in range(8)]:
        bits.append(b)
        ones = ones + 1 if b else 0
        if ones == 5:
            bits.append(0)
            ones = 0
    return bits


def nrzi_ticks(bits, start=10, bit=BIT, jitter=0, rnd=None):
    """EdgeScript steps in ticks: a 0 is a transition; `bit` clocks a bit (fractional), each
    edge moved by up to +- `jitter` clocks (`rnd`)."""
    steps, level, t = [(0, {LINE: 1})], 1, float(start)
    for b in bits:
        if b == 0:
            level ^= 1
            j = rnd.uniform(-jitter, jitter) if jitter else 0.0
            steps.append((round((t + j) * 256), {LINE: level}))
        t += bit
    return steps


if __name__ == "__main__":
    unittest.main()
