#!/usr/bin/env python3
"""MIL-STD-1553B bus controller against a reference remote terminal behind a bus transceiver,
1 Mbit/s Manchester II at 50 MHz (0 ppm): every transmitted TX / TXB edge on the tick grid with
zero drift across back-to-back words; a receive command with its data words and the terminal's
status word; a transmit command answered by the status word and data words, one with a wrong
parity (flagged); response times of 4 and 12 us; a command to an absent terminal (no response by
14 us). The terminal checks every word's sync, mid-bit transitions, TX against TXB, odd parity,
and bus contention. Random sweep inside what the controller promises (a terminal +-1 % fast or
slow, +-100 ns zero-crossing jitter, 4..12 us response time, 1..32 words), zero late writes and
zero event overruns."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import Mil1553Rt                            # noqa: E402
from seeds import seeded                                 # noqa: E402

TX, TXB, INH, RX = 0, 1, 2, 3                            # pins as in the program
RT = 5
PARITY_OK = 1 << 12                                      # in the STATUS word after each word
HALF_TICKS = 25 * 256                                    # 500 ns at 50 MHz (0 ppm)


def command(address: int, transmit: int, subaddress: int, count: int) -> int:
    return address << 11 | transmit << 10 | subaddress << 5 | count & 0x1F


def tx_word_halves(words: list[int]) -> list[int]:
    """Expected TX level per 500 ns half-bit for back-to-back command + data words, ending 0."""
    halves = []
    for idx, val in enumerate(words):
        s = 1 if idx == 0 else 0                         # command sync: 1,1,1,0,0,0; data: opposite
        halves += [s, s, s, 1 - s, 1 - s, 1 - s]
        bits = [val >> (15 - i) & 1 for i in range(16)]
        bits.append((sum(bits) + 1) & 1)                 # odd parity
        for b in bits:
            halves += [b, 1 - b]
    halves.append(0)                                     # TX=0 when TXINH turns off (set pins, 4)
    return halves


def check_tx_ticks(tc, bench, send: list[int]):
    """Every transmitted TX and TXB edge is on the tick grid with zero drift."""
    halves = tx_word_halves(send)
    want_tx = [(k, halves[k]) for k in range(len(halves))
               if (k == 0 and halves[k] != 0) or (k > 0 and halves[k] != halves[k - 1])]
    # TXB starts at 0, equals 1 - TX during the words, and returns to 0 at end (set pins, 4)
    txb_halves = [1 - h for h in halves[:-1]] + [0]
    want_txb = [(k, txb_halves[k]) for k in range(len(txb_halves))
                if (k == 0 and txb_halves[k] != 0) or (k > 0 and txb_halves[k] != txb_halves[k - 1])]
    got_tx = bench.ticks(TX)
    got_txb = bench.ticks(TXB)
    got_inh = bench.ticks(INH)
    tc.assertEqual(len(got_tx), len(want_tx))
    tc.assertEqual(len(got_txb), len(want_txb))
    tc.assertEqual(len(got_inh), 2)                      # falls at start, rises at exact end
    t0 = got_inh[0][0]
    tc.assertEqual(got_inh[0][1], 0)
    tc.assertEqual(got_inh[1], (t0 + len(send) * 40 * HALF_TICKS, 1), "TXINH off on the tick grid")
    for (k, lv), (inst, glv) in zip(want_tx, got_tx):
        tc.assertEqual(glv, lv)
        tc.assertEqual(inst - t0, k * HALF_TICKS, f"TX half-bit {k} on the tick grid")
    for (k, lv), (inst, glv) in zip(want_txb, got_txb):
        tc.assertEqual(glv, lv)
        tc.assertEqual(inst - t0, k * HALF_TICKS, f"TXB half-bit {k} on the tick grid")


class Mil1553(unittest.TestCase):

    def bus(self, response: float = 4, data=(), bad=()):
        bench = Bench(pullups=1 << INH)                  # the transmitter off until driven
        bench.load(0, (HERE / "mil1553_bc.asm").read_text())
        rt = bench.add(Mil1553Rt(TX, TXB, INH, RX, RT, list(data), response=response, bad=bad))
        bench.start(1)
        return bench, rt

    def message(self, bench, send: list[int], receive: int) -> list[int]:
        start = len(bench.received[0])
        bench.send(0, [len(send) - 1, *send, receive - 1])
        bench.run(100_000, until=lambda: len(bench.received[0]) >= start + 2 * receive + 1)
        bench.run(500)
        return bench.received[0][start:]

    def test_receive_command(self):
        for response in (4, 12):
            with self.subTest(response=response):
                bench, rt = self.bus(response)
                data = [0x1234, 0xFFFF, 0x0000]
                send = [command(RT, 0, 2, 3), *data]
                got = self.message(bench, send, 1)
                self.assertEqual(rt.errors, [])
                self.assertEqual(rt.received, [data])
                self.assertEqual(got[0], RT << 11, "status word")
                self.assertTrue(got[1] & PARITY_OK)
                self.assertEqual(got[2:], [0xFFFF], "every word came")
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                check_tx_ticks(self, bench, send)

    def test_transmit_command_with_a_parity_error(self):
        data = [0xBEEF, 0x8001, 0x7FFE, 0x0F0F]
        bench, rt = self.bus(12, data, bad=[2])
        send = [command(RT, 1, 7, 4)]
        got = self.message(bench, send, 5)
        self.assertEqual(rt.errors, [])
        self.assertEqual(got[0:-1:2], [RT << 11, *data])
        self.assertEqual([bool(st & PARITY_OK) for st in got[1:-1:2]], [True, True, True, False, True])
        self.assertEqual(got[-1], 0xFFFF)
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        check_tx_ticks(self, bench, send)

    def test_fewer_words_than_expected(self):
        """The terminal sends a status and 2 data words where the controller expects 4 data
        words: it ends the message after the third word (2 missing: Y = 1) and takes the next."""
        data = [0x1111, 0x2222]
        bench, rt = self.bus(4, data)
        got = self.message(bench, [command(RT, 1, 3, 2)], 5)
        self.assertEqual(rt.errors, [])
        self.assertEqual(got[0:-1:2], [RT << 11, *data])
        self.assertTrue(all(st & PARITY_OK for st in got[1:-1:2]))
        self.assertEqual(got[-1], 1, "two words missing (2 - 1)")
        got = self.message(bench, [command(RT, 1, 3, 2)], 3)
        self.assertEqual(got[0:-1:2] + got[-1:], [RT << 11, *data, 0xFFFF], "the next message, whole")
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)

    def test_no_response(self):
        bench, rt = self.bus()
        send = [command(9, 1, 1, 2)]
        got = self.message(bench, send, 3)
        self.assertEqual(rt.errors, [])
        self.assertEqual(got, [2], "three words missing (3 - 1), none received")
        self.assertEqual(rt.commands, send)
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        check_tx_ticks(self, bench, send)

    def test_sweep(self):
        """Random settings inside what mil1553_bc.asm promises: a terminal 1 % fast or slow
        (1553B allows 0.1 %), each of its zero crossings up to 100 ns off (5 clocks; intervals
        between crossings within 200 ns of ideal, past the 150 ns a receiver must take),
        answering 4 to 12 us after the command, 1 to 32 data words rich in 0x0000 and 0xFFFF,
        some with wrong parity. Every word read, parity verdict right, TX edges on the tick grid,
        zero late writes and zero event overruns."""
        rnd = seeded(23)
        for trial in range(3):
            off = [-0.01, 0.01, rnd.uniform(-0.01, 0.01)][trial]
            n = rnd.randrange(1, 33)
            data = [rnd.choice([0x0000, 0xFFFF, rnd.randrange(1 << 16)]) for _ in range(n)]
            bad = [i for i in range(n) if rnd.random() < 0.1]
            response = rnd.uniform(4, 12)
            with self.subTest(trial=trial, off=f"{off:+.2%}", words=n, response=f"{response:.1f}"):
                bench = Bench(pullups=1 << INH)
                bench.load(0, (HERE / "mil1553_bc.asm").read_text())
                rt = bench.add(Mil1553Rt(TX, TXB, INH, RX, RT, data, response=response, bad=bad,
                                         send_bit=50 * (1 + off), jitter=5, seed=rnd.randrange(1 << 30)))
                bench.start(1)
                send = [command(RT, 1, rnd.randrange(1, 31), n)]
                got = self.message(bench, send, n + 1)
                self.assertEqual(rt.errors, [])
                self.assertEqual(got[0:-1:2], [RT << 11, *data])
                self.assertEqual([bool(st & PARITY_OK) for st in got[1:-1:2]],
                                 [True] + [i not in bad for i in range(n)])
                self.assertEqual(got[-1], 0xFFFF, "every word came")
                self.assertFalse(bench.chip.sms[0].late)
                self.assertFalse(bench.chip.sms[0].overrun)
                check_tx_ticks(self, bench, send)


if __name__ == "__main__":
    unittest.main()
