#!/usr/bin/env python3
"""LIN master against a reference LIN slave on a wired-AND bus: break of 13 bits, sync 0x55,
protected ID parity, a response from the slave (data and checksum read back) and one from the
master (checksum checked by the slave), at 19200 baud (16 ppm) and fast rates with every
transmitted edge on the tick grid with zero drift; random settings inside what the master
promises (rates from 16 to 96 clocks/bit, a slave 2 % fast or slow answering at once or later,
bytes back to back or apart).
sigrok's LIN decoder reads the same break, sync, IDs with their parity, data and checksums on
the bus."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench                                        # noqa: E402
from devices import LinSlave, WiredAndBus, lin_checksum, lin_pid  # noqa: E402
from sigrok import lin as sigrok_lin                           # noqa: E402
from seeds import seeded                                       # noqa: E402

TX, RX = 0, 1               # pins as in the program
UNIT = 4                    # 16 ticks/unit in lin_master.asm
BIT = 16                    # clocks/bit for fast unit test


def y_for(bit_clocks):
    """Half-bit preset Y for `bit_clocks` clocks/bit at UNIT=4."""
    return round(bit_clocks * 128 / (1 << UNIT))


def tx_frame_bits(pid, resp=()):
    """Bit sequence on TX for one LIN frame: 14-bit break, 2-bit delimiter, sync, PID, response."""
    bits = [0] * 14 + [1] * 2
    for byte in [0x55, pid, *resp]:
        bits += [0] + [byte >> i & 1 for i in range(8)] + [1]
    return bits


def check_tx_ticks(tc, bench, tx_frames, bit_ticks):
    """Every transmitted TX edge of each frame falls on its exact tick bit grid (0 ticks)."""
    edges = bench.ticks(TX)
    idx = 0
    for bits in tx_frames:
        want = [(k, bits[k]) for k in range(len(bits)) if (k == 0 or bits[k] != bits[k - 1])]
        got = edges[idx:idx + len(want)]
        tc.assertEqual(len(got), len(want))
        t0 = got[0][0]
        for (k, lv), (inst, glv) in zip(want, got):
            tc.assertEqual(glv, lv)
            tc.assertEqual(inst - t0, k * bit_ticks, f"bit {k} edge on the tick grid")
        idx += len(want)
    tc.assertEqual(idx, len(edges))


class LinMaster(unittest.TestCase):

    def test_slave_and_master_responses(self):
        y = y_for(BIT)
        bit_ticks = y << (UNIT + 1)
        slave = LinSlave(BIT, publish={0x10: [0x11, 0x22, 0x33]}, subscribe={0x21: 2})
        bench = Bench(pullups=1 << TX | 1 << RX)
        bench.load(0, (HERE / "lin_master.asm").read_text(), y=y)
        bench.add(WiredAndBus([TX], [RX], [slave]))
        pub, data = lin_pid(0x21), [0xA5, 0x5A]
        chk = lin_checksum(pub, data)
        bench.send(0, [lin_pid(0x10) | 4 << 8,                                  # slave answers
                       pub | 3 << 8 | 1 << 15] + data + [chk])                  # master sends
        bench.start(1)
        bench.run(5000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        got = [w >> 8 for w in bench.received[0]]
        self.assertEqual(got, [0x11, 0x22, 0x33, lin_checksum(lin_pid(0x10), [0x11, 0x22, 0x33])])
        self.assertEqual(slave.frames, [(0x10, [0x11, 0x22, 0x33], True), (0x21, data, True)])
        check_tx_ticks(self, bench, [tx_frame_bits(lin_pid(0x10)), tx_frame_bits(pub, data + [chk])],
                       bit_ticks)

        def frame(ident, data):
            return (["Break condition", "Sync", f"ID: {ident:02X} Parity: {lin_pid(ident) >> 6} (ok)"]
                    + [f"Data: 0x{d:02X}" for d in data]
                    + [f"Checksum: 0x{lin_checksum(lin_pid(ident), data):02X}"])
        self.assertEqual(sigrok_lin(bench, RX, BIT), frame(0x10, [0x11, 0x22, 0x33]) + frame(0x21, data),
                         "sigrok")

    def test_19200_baud_from_50_mhz(self):
        """Default configuration: 19200 baud from 50 MHz (16 ppm, every edge on the tick grid)."""
        bit = 50e6 / 19200
        slave = LinSlave(round(bit), publish={0x12: [0xDE, 0xAD]}, subscribe={0x23: 1})
        bench = Bench(pullups=1 << TX | 1 << RX)
        prog = bench.load(0, (HERE / "lin_master.asm").read_text())
        bit_ticks = prog.config()["y"] << (prog.config()["unit"] + 1)
        ppm = abs(bit_ticks / 256 - bit) / bit * 1e6
        self.assertLessEqual(ppm, 20, f"19200 baud error {ppm:.1f} ppm")
        bench.add(WiredAndBus([TX], [RX], [slave]))
        pub, data = lin_pid(0x23), [0x42]
        chk = lin_checksum(pub, data)
        bench.send(0, [lin_pid(0x12) | 3 << 8,
                       pub | 2 << 8 | 1 << 15] + data + [chk])
        bench.start(1)
        bench.run(round(bit * 140))
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertEqual([w >> 8 for w in bench.received[0]],
                         [0xDE, 0xAD, lin_checksum(lin_pid(0x12), [0xDE, 0xAD])])
        self.assertEqual(slave.frames, [(0x12, [0xDE, 0xAD], True), (0x23, data, True)])
        check_tx_ticks(self, bench, [tx_frame_bits(lin_pid(0x12)), tx_frame_bits(pub, data + [chk])],
                       bit_ticks)

    def test_sweep(self):
        """Random settings inside what lin_master.asm promises: rates from 16 to 96 clocks/bit
        (including fractional), a slave whose bits are up to 2 % short or long after it
        synchronized (LIN's tolerance then), answering at once after the header or up to 2 bits
        later, its bytes back to back or up to 2 bits apart (both spaces may be 0), 1 to 8 data
        bytes rich in 0x00 and 0xFF; then a response from the master. Every byte read, every
        checksum right, every transmitted edge on the tick grid."""
        rnd = seeded(21)
        for trial in range(4):
            bit = rnd.choice([16.0, 24.0, rnd.uniform(16.0, 96.0)])
            y = y_for(bit)
            actual_bit_ticks = y << (UNIT + 1)
            actual_bit = actual_bit_ticks / 256
            off = [-0.02, 0.02, rnd.uniform(-0.02, 0.02), rnd.uniform(-0.02, 0.02)][trial]
            space, spaces = [(0, 0), (0, 0), (rnd.uniform(0, 2), 0), (rnd.uniform(0, 2), 2)][trial]
            pub, sub = rnd.sample(range(0x3C), 2)
            data = [rnd.choice([0x00, 0xFF, rnd.randrange(256)]) for _ in range(rnd.randrange(1, 9))]
            mine = [rnd.randrange(256) for _ in range(rnd.randrange(1, 9))]
            with self.subTest(trial=trial, bit=f"{actual_bit:.2f}", off=f"{off:+.2%}", space=f"{space:.2f}"):
                slave = LinSlave(round(actual_bit), publish={pub: data}, subscribe={sub: len(mine)},
                                 space=space, spaces=lambda: rnd.uniform(0, spaces),
                                 send_bit=actual_bit * (1 + off))
                bench = Bench(pullups=1 << TX | 1 << RX)
                bench.load(0, (HERE / "lin_master.asm").read_text(), y=y)
                bench.add(WiredAndBus([TX], [RX], [slave]))
                p = lin_pid(sub)
                chk = lin_checksum(p, mine)
                bench.send(0, [lin_pid(pub) | (len(data) + 1) << 8,
                               p | (len(mine) + 1) << 8 | 1 << 15] + mine + [chk])
                bench.start(1)
                bench.run(int(actual_bit * (34 + 30 * 10 * 3)))
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual([w >> 8 for w in bench.received[0]],
                                 data + [lin_checksum(lin_pid(pub), data)])
                self.assertEqual(slave.frames, [(pub, data, True), (sub, mine, True)])
                check_tx_ticks(self, bench,
                               [tx_frame_bits(lin_pid(pub)), tx_frame_bits(p, mine + [chk])],
                               actual_bit_ticks)

    def test_no_or_short_response(self):
        """A slave that does not answer, and one that answers 2 bytes of 4: the master marks
        each with 0x0001 and sends the next header, instead of waiting for ever."""
        y = y_for(BIT)
        slave = LinSlave(BIT, publish={0x10: [0x11, 0x22, 0x33], 0x11: [0x44]})
        bench = Bench(pullups=1 << TX | 1 << RX)
        bench.load(0, (HERE / "lin_master.asm").read_text(), y=y)
        bench.add(WiredAndBus([TX], [RX], [slave]))
        bench.send(0, [lin_pid(0x20) | 2 << 8,                  # nobody publishes 0x20
                       lin_pid(0x11) | 4 << 8,                  # 0x44 and its checksum, of 4
                       lin_pid(0x10) | 4 << 8])
        bench.start(1)
        bench.run(9000)
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        chk = lin_checksum(lin_pid(0x10), [0x11, 0x22, 0x33])
        self.assertEqual(bench.received[0], [0x0001, 0x4400, lin_checksum(lin_pid(0x11), [0x44]) << 8,
                                             0x0001, 0x1100, 0x2200, 0x3300, chk << 8])

    def test_pid_stop_and_rx_rise_glitch(self):
        """A 25-40 ns fall/rise glitch pair after the PID stop bit's rising edge on RX (and on
        slave stop-bit rises) must not be taken as the slave's first response start bit."""
        # PID lin_pid(0x10) = 0x50 (bit 7 = 0 -> stop bit is a rising edge, 9th RX rise:
        # 1 break delimiter, 2..6 sync 0x55, 7..8 PID data bits 4 & 6, 9 PID stop bit).
        pid = lin_pid(0x10)
        data = [0x11, 0x22, 0x33]
        chk = lin_checksum(pid, data)
        # Test at 19200 baud (50 MHz default) and at the minimum 16-clock bit with space=0
        for label, bit_clocks, y, space, rises, pulse in [
            ("19200_pid_stop", round(50e6 / 19200), None, 0, [9], (320, 384)),
            ("19200_pid_and_resp", round(50e6 / 19200), None, 1, [9, 12, 16], (512, 512)),
            ("min16_pid_stop", 16, y_for(16), 0, [9], (320, 384)),
        ]:
            with self.subTest(case=label):
                slave = LinSlave(bit_clocks, publish={0x10: data}, space=space)
                bench = Bench(pullups=1 << TX | 1 << RX)
                cfg = {} if y is None else {"y": y}
                bench.load(0, (HERE / "lin_master.asm").read_text(), **cfg)
                bench.add(WiredAndBus([TX], [RX], [slave], glitch=rises, glitch_pulse=pulse))
                bench.send(0, [pid | (len(data) + 1) << 8])
                bench.start(1)
                bench.run(bit_clocks * 90)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                self.assertEqual([w >> 8 for w in bench.received[0]], data + [chk])
                self.assertEqual(slave.frames, [(0x10, data, True)])


if __name__ == "__main__":
    unittest.main()
