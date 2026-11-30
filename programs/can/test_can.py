#!/usr/bin/env python3
"""CAN transmitter and receiver against reference CAN nodes on a wired-AND bus: frames at 1 Mbit/s
(0 ppm, every transmitted bit edge on the tick grid with zero drift) and fast rates, ACK,
arbitration lost at the exact bit, CRC errors; the receiver over random settings inside what it
promises (rates from 18 to 208 clocks/bit, the sender's oscillator up to 0.75 % off, frames with
the most stuffing), its ACK within CAN's window and on the tick grid in width.
sigrok's CAN decoder reads the same frames on the bus (identifier, data, stuffing, ACK) with no
warning.
Not covered: extended (29-bit) frames, error frames (sent or detected), the transmitter waiting
for an idle bus or joining another node's SOF (the host starts it on an idle bus)."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench, EdgeScript                      # noqa: E402
from devices import WiredAndBus, CanNode, can_bits, can_wire  # noqa: E402
from sigrok import can as sigrok_can                     # noqa: E402
from seeds import seeded                                 # noqa: E402

TX, RX = 0, 1               # pins as in the programs
UNIT = 2                    # 4 ticks/unit in can_tx.asm / can_rx.asm
BIT = 8                     # clocks/bit for fast unit tests


def y_for(bit_clocks):
    """Half-bit preset Y for `bit_clocks` clocks/bit at UNIT=2."""
    return round(bit_clocks * 128 / (1 << UNIT))


def sigrok_frames(bench, bit=BIT):
    """[(id, data, acknowledged)] as sigrok reads the bus; no warning."""
    frames, warnings = sigrok_can(bench, RX, bit)
    assert warnings == [], warnings
    return [(f["id"], f["data"], f["ack"]) for f in frames]


def frame_words(ident, data):
    bits = can_bits(ident, data)
    bits += [0] * (-len(bits) % 16)
    return [len(can_bits(ident, data))] + [sum(b << (15 - i) for i, b in enumerate(bits[k:k + 16]))
                                          for k in range(0, len(bits), 16)]


def tx_bench(nodes, frames, bit=BIT):
    bench = Bench(pullups=1 << RX | 1 << TX)               # TXD pulled up, as on a transceiver
    bench.load(0, (HERE / "can_tx.asm").read_text(), y=y_for(bit))
    bus = bench.add(WiredAndBus([TX], [RX], nodes))
    for f in frames:
        bench.send(0, frame_words(*f))
    bench.start(1)
    return bench, bus


def check_tx_frame_ticks(tc, bench, frames, bit_ticks):
    """Every transmitted TX edge of every frame falls on the exact tick bit grid (0 ticks)."""
    edges = bench.ticks(TX)
    idx = 0
    for ident, data in frames:
        wire = can_wire(ident, data)[:-9]                  # SOF .. CRC delimiter (ends recessive)
        want = [(k, wire[k]) for k in range(len(wire)) if (k == 0 or wire[k] != wire[k - 1])]
        got = edges[idx:idx + len(want)]
        tc.assertEqual(len(got), len(want))
        t0 = got[0][0]
        for (k, lv), (inst, glv) in zip(want, got):
            tc.assertEqual(glv, lv)
            tc.assertEqual(inst - t0, k * bit_ticks, f"bit {k} edge on the tick grid")
        idx += len(want)
    tc.assertEqual(idx, len(edges))


class CanTx(unittest.TestCase):

    def test_frames_acknowledged(self):
        rng = seeded(6)
        frames = [(rng.randrange(0x7F0), [rng.randrange(256) for _ in range(rng.randrange(9))])
                  for _ in range(30)]                   # many CRCs: stuffing next to the delimiter
        frames[1] = (0x7EF, [0xFF])               # long recessive runs: stuffing (0x7F0 up: not legal)
        listener = CanNode(BIT)
        bench, _ = tx_bench([listener], [], bit=BIT)
        irqs = []
        for f in frames:
            bench.send(0, frame_words(*f))
            bench.run(2000, until=lambda: any(bench.chip.sms[0].irq_flags))
            irqs.append(bench.chip.reg_read(0, 0x10))
            bench.write(0, 0x10, 0xFF)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([(f["id"], f["data"]) for f in listener.frames], frames)
        self.assertTrue(all(f["crc_ok"] for f in listener.frames))
        self.assertEqual(irqs, [1] * len(frames), "IRQ 0: acknowledged")
        check_tx_frame_ticks(self, bench, frames, y_for(BIT) << (UNIT + 1))
        self.assertEqual(sigrok_frames(bench), [(i, d, True) for i, d in frames], "sigrok")

    def test_1mbit_from_50mhz(self):
        """Default configuration: 1 Mbit/s from 50 MHz (0 ppm, every edge on the tick grid)."""
        frames = [(0x123, [0x00, 0xFF, 0x55, 0xAA]), (0x7EF, [0xFF])]
        listener = CanNode(50)
        bench = Bench(pullups=1 << RX | 1 << TX)
        prog = bench.load(0, (HERE / "can_tx.asm").read_text())
        bit_ticks = prog.config()["y"] << (prog.config()["unit"] + 1)
        ppm = abs(bit_ticks - 50 * 256) / (50 * 256) * 1e6
        self.assertEqual(ppm, 0.0, "1 Mbit/s at 50 MHz is exact (0 ppm)")
        bench.add(WiredAndBus([TX], [RX], [listener]))
        bench.start(1)
        irqs = []
        for f in frames:
            bench.send(0, frame_words(*f))
            bench.run(10000, until=lambda: any(bench.chip.sms[0].irq_flags))
            irqs.append(bench.chip.reg_read(0, 0x10))
            bench.write(0, 0x10, 0xFF)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(irqs, [1] * len(frames))
        self.assertEqual([(f["id"], f["data"]) for f in listener.frames], frames)
        check_tx_frame_ticks(self, bench, frames, bit_ticks)
        self.assertEqual(sigrok_frames(bench, 50), [(i, d, True) for i, d in frames], "sigrok")

    def test_no_ack(self):
        bench, _ = tx_bench([CanNode(BIT, ack=False)], [(0x100, [1, 2])])
        bench.run(2000, until=lambda: any(bench.chip.sms[0].irq_flags))
        self.assertTrue(bench.chip.sms[0].irq_flags[1])
        bench.run(100)                                         # to the end of the ACK slot
        self.assertEqual(sigrok_frames(bench)[0], (0x100, [1, 2], False), "sigrok: no ACK")

    def test_lost_arbitration(self):
        rival = CanNode(BIT, send=[(0x0F0, [0xAB])], idle=0)   # lower ID; joins our SOF
        listener = CanNode(BIT)
        bench, _ = tx_bench([rival, listener], [(0x0F1, [0xCD])])
        bench.run(3000, until=lambda: any(bench.chip.sms[0].irq_flags))
        self.assertTrue(bench.chip.sms[0].irq_flags[2], "IRQ 2: lost")
        bench.run(400)
        self.assertEqual(bench.errors(), [])
        self.assertEqual(listener.frames[0], {"id": 0x0F0, "data": [0xAB], "crc_ok": True},
                         "the winner's frame is intact")
        self.assertEqual(rival.sent, [(0x0F0, True)])
        self.assertEqual(sigrok_frames(bench), [(0x0F0, [0xAB], True)], "sigrok: the winner's frame")


class CanRx(unittest.TestCase):

    def test_frames(self):
        rng = seeded(8)
        frames = [(rng.randrange(0x7F0), [rng.randrange(256) for _ in range(n)]) for n in (0, 3, 8)]
        bit = 50                                               # 1 Mbit/s at 50 MHz (default)
        sender = CanNode(bit, send=frames, idle=0)             # waits for 11 idle bits
        bench = Bench(pullups=1 << RX | 1 << TX)
        prog = bench.load(0, (HERE / "can_rx.asm").read_text())
        bit_ticks = prog.config()["y"] << (prog.config()["unit"] + 1)
        bench.add(WiredAndBus([TX], [RX], [sender]))
        bench.start(1)
        irqs = []
        for _ in frames:
            bench.run(20000, until=lambda: any(bench.chip.sms[0].irq_flags))
            irqs.append(bench.chip.reg_read(0, 0x10))
            bench.write(0, 0x10, 0xFF)
        bench.run(1200)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual(irqs, [1] * len(frames), "IRQ 0: CRC right")
        self.assertEqual(sender.sent, [(f[0], True) for f in frames], "acknowledged by the program")
        words, got = list(bench.received[0]), []
        while words:
            head, dlc = words.pop(0), words.pop(0) & 0xF
            got.append((head >> 3 & 0x7FF, [words.pop(0) & 0xFF for _ in range(dlc)]))
        self.assertEqual(got, frames)
        # Every ACK pulse width on the tick grid
        ack_edges = bench.ticks(TX)
        self.assertEqual(len(ack_edges), 2 * len(frames))
        for k in range(len(frames)):
            t_fall, lv0 = ack_edges[2 * k]
            t_rise, lv1 = ack_edges[2 * k + 1]
            self.assertEqual((lv0, lv1), (0, 1))
            self.assertEqual(t_rise - t_fall, bit_ticks, "ACK width on the tick grid")
        self.assertEqual(sigrok_frames(bench, bit), [(i, d, True) for i, d in frames], "sigrok")

    def test_remote_frames_and_long_dlc(self):
        """A remote frame asking for 4 bytes (no data field), data frames with DLC 9 and 15
        (8 bytes each), then a plain one: each read whole, its CRC right, acknowledged."""
        eight = list(range(0x10, 0x18))
        frames = [(0x123, [0] * 4, 1, 4), (0x234, eight, 0, 9), (0x345, eight[::-1], 0, 15),
                  (0x456, [0xAB], 0, None)]
        sender = CanNode(50, send=frames, idle=0)
        bench = Bench(pullups=1 << RX | 1 << TX)
        bench.load(0, (HERE / "can_rx.asm").read_text())
        bench.add(WiredAndBus([TX], [RX], [sender]))
        bench.start(1)
        irqs = []
        for _ in frames:
            bench.run(20000, until=lambda: any(bench.chip.sms[0].irq_flags))
            irqs.append(bench.chip.reg_read(0, 0x10))
            bench.write(0, 0x10, 0xFF)
        bench.run(1200)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual(irqs, [1] * len(frames), "IRQ 0: CRC right")
        self.assertEqual(sender.sent, [(f[0], True) for f in frames], "acknowledged")
        words, got = list(bench.received[0]), []
        while words:
            head, dlc = words.pop(0), words.pop(0) & 0xF
            n = 0 if head >> 2 & 1 else min(dlc, 8)
            got.append((head >> 3 & 0x7FF, head >> 2 & 1, dlc, [words.pop(0) & 0xFF for _ in range(n)]))
        self.assertEqual(got, [(0x123, 1, 4, []), (0x234, 0, 9, eight), (0x345, 0, 15, eight[::-1]),
                               (0x456, 0, 1, [0xAB])])

    def test_crc_error(self):
        """A frame with a corrupted CRC bit raises IRQ 1 and is not acknowledged."""
        wire = list(can_wire(0x123, [0x42]))
        # Flip a data/CRC bit in the stuffed stream without creating a stuff violation
        # Simplest: build bits, compute wrong CRC, then stuff
        bits = can_bits(0x123, [0x42])
        from devices import can_crc15, can_stuff
        bad_crc = can_crc15(bits) ^ 1
        bad_wire = can_stuff(bits + [bad_crc >> i & 1 for i in range(14, -1, -1)]) + [1] * 10
        bit_ticks = 50 * 256
        steps, t, prev = [(0, {RX: 1})], 15 * bit_ticks, 1
        for lv in bad_wire:
            if lv != prev:
                steps.append((t, {RX: lv}))
                prev = lv
            t += bit_ticks
        bench = Bench(pullups=1 << RX | 1 << TX)
        bench.load(0, (HERE / "can_rx.asm").read_text())
        bench.add(EdgeScript(steps))
        bench.start(1)
        bench.run(t // 256 + 200, until=lambda: any(bench.chip.sms[0].irq_flags))
        self.assertTrue(bench.chip.sms[0].irq_flags[1], "IRQ 1: CRC error")
        self.assertEqual(bench.ticks(TX), [], "no ACK on bad CRC")

    def test_sweep(self):
        """Random settings inside what can_rx.asm promises: rates from 18 to 208 clocks/bit
        (including fractional), a sender whose oscillator is up to 0.75 % fast or slow (crystals:
        0.01 %), identifiers 0 and 0x7EF and data of 0x00 and 0xFF among the frames (the longest
        runs, stuffed). Every frame read, its CRC right, acknowledged with exact 0-tick ACK width
        and edges from 1/8 bit early to 1/4 late (CanNode)."""
        rnd = seeded(16)
        for trial in range(4):
            bit = rnd.choice([18.0, 50.0, rnd.uniform(18.0, 208.0)])
            y = y_for(bit)
            actual_bit_ticks = y << (UNIT + 1)
            actual_bit = actual_bit_ticks / 256
            off = rnd.uniform(-0.0075, 0.0075)
            frames = [(rnd.choice([0, 0x7EF, rnd.randrange(0x7F0)]),
                       [rnd.choice([0x00, 0xFF, rnd.randrange(256)]) for _ in range(rnd.randrange(9))])
                      for _ in range(3)]
            with self.subTest(trial=trial, bit=f"{actual_bit:.2f}", off=f"{off:+.2%}"):
                sender = CanNode(actual_bit * (1 + off), send=frames, idle=0)
                bench = Bench(pullups=1 << RX | 1 << TX)
                bench.load(0, (HERE / "can_rx.asm").read_text(), y=y)
                bench.add(WiredAndBus([TX], [RX], [sender]))
                bench.start(1)
                irqs = []
                for _ in frames:
                    bench.run(round(400 * actual_bit), until=lambda: any(bench.chip.sms[0].irq_flags))
                    irqs.append(bench.chip.reg_read(0, 0x10))
                    bench.write(0, 0x10, 0xFF)
                bench.run(round(30 * actual_bit))
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual(irqs, [1] * len(frames), "IRQ 0: CRC right")
                self.assertEqual(sender.sent, [(f[0], True) for f in frames], "acknowledged")
                words, got = list(bench.received[0]), []
                while words:
                    head, dlc = words.pop(0), words.pop(0) & 0xF
                    got.append((head >> 3 & 0x7FF, [words.pop(0) & 0xFF for _ in range(dlc)]))
                self.assertEqual(got, frames)
                ack_edges = bench.ticks(TX)
                self.assertEqual(len(ack_edges), 2 * len(frames))
                for k in range(len(frames)):
                    self.assertEqual(ack_edges[2 * k + 1][0] - ack_edges[2 * k][0], actual_bit_ticks,
                                     "ACK width on the tick grid")


if __name__ == "__main__":
    unittest.main()
