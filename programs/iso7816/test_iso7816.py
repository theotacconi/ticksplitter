#!/usr/bin/env python3
"""ISO/IEC 7816-3 smart-card reader against a reference card (T = 0, direct convention,
F = 372, D = 1): 5 MHz card clock on SM 1 (0 ppm, every edge on the tick grid) and reader on
SM 0, or the reader alone on one SM with the card clock from the board's microcontroller (74.4 us ETU, 0 ppm, every transmitted I/O edge, 12 ETU guard time, and 10.5..12.0 ETU
error signal on the tick grid); cold reset (RST low >= 400 card clocks), answer to reset, T = 0
command header and card answer (procedure byte, data, 90 00), every bit sampled by the card at
0.2, 0.5 and 0.8 ETU, guard times of 12 ETU between characters and 16 between directions. Error
signalling both ways: a card character with wrong parity signalled by the reader at 10.5 ETU and
repeated by the card; a reader character rejected by the card repeated by the reader. Zero late
writes and zero event overruns. sigrok's UART decoder (8 bits, even parity) reads the ATR up to
the bad character, flags its parity error, and reads the card's answer."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import ClockSource, IsoCard                 # noqa: E402
from sigrok import uart_stream as sigrok_uart            # noqa: E402

IO, CLK, RST = 0, 1, 2                                   # pins as in the programs
ATR = [0x3B, 0x02, 0x14, 0x50]                           # T = 0, two historical bytes
HEADER = [0x00, 0xB0, 0x00, 0x00, 0x04]                  # READ BINARY, 4 bytes
DATA = [0xDE, 0xAD, 0xBE, 0xEF]
ERROR = 1 << 15                                          # a character with a parity error
CLK_HALF_TICKS = 5 * 256                                 # 100 ns (5 MHz at 50 MHz, 0 ppm)
ETU_TICKS = 372 * 2 * CLK_HALF_TICKS                     # 3720 clocks = 74.4 us (0 ppm)


def char_edges(byte: int, etu: int) -> list[tuple[int, int]]:
    """Expected (offset in ticks, level) of I/O edges for one reader character (start, 8 LSB, even parity, stop)."""
    bits = [0] + [byte >> i & 1 for i in range(8)] + [bin(byte).count("1") & 1, 1]
    prev = 1
    out = []
    for k, b in enumerate(bits):
        if b != prev:
            out.append((k * etu, b))
            prev = b
    return out


class Iso7816(unittest.TestCase):

    def test_reset_command_and_error_signalling(self):
        bench = Bench(pullups=1 << IO)
        rprog = bench.load(0, (HERE / "iso7816_reader.asm").read_text())
        cprog = bench.load(1, (HERE / "iso7816_clk.asm").read_text())
        self.assertEqual(cprog.config()["x"] << cprog.config()["unit"], CLK_HALF_TICKS, "5 MHz CLK: 0 ppm")
        self.assertEqual((rprog.config()["y"] << rprog.config()["unit"]) * 2, ETU_TICKS, "74.4 us ETU: 0 ppm")
        card = bench.add(IsoCard(IO, CLK, RST, ATR, DATA, bad_parity=[2], reject=[3]))
        bench.start(0b11)                                # the clock and the reader together
        bench.run(2_000_000, until=lambda: len(bench.received[0]) >= len(ATR) + 1)
        atr = bench.received[0][:]
        self.assertEqual([w & 0xFF for w in atr if not w & ERROR], ATR)
        self.assertEqual([w & 0xFF for w in atr if w & ERROR], [ATR[2]],
                         "the bad character, flagged, then again")
        bench.run(20 * 3720)                             # the card's turn ends: 16 ETU
        tx_start_edges = len(bench.ticks(IO))
        bench.send(0, HEADER)
        answer = [HEADER[1], *DATA, 0x90, 0x00]
        bench.run(3_000_000, until=lambda: len(bench.received[0]) >= len(atr) + len(answer))
        bench.run(20 * 3720)
        self.assertEqual(card.errors, [])
        self.assertEqual(card.received, HEADER)
        self.assertEqual([w & 0x1FF for w in bench.received[0][len(atr):]],
                         [b | (bin(b).count("1") & 1) << 8 for b in answer], "data and parity")
        self.assertEqual((card.reader_signals, card.card_signals), (1, 1))
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)
        self.assertFalse(bench.chip.sms[1].late)

        # Every CLK edge is on the tick grid (5 MHz, zero drift)
        clk_edges = bench.ticks(CLK)
        self.assertGreater(len(clk_edges), 10_000)
        self.assertTrue(all(b[0] - a[0] == CLK_HALF_TICKS for a, b in zip(clk_edges, clk_edges[1:])),
                        "every CLK half-period on the tick grid")

        # Reader's error signal on ATR[2]: exact 1.5 ETU low (10.5..12.0 ETU after card's start edge)
        atr_edges = bench.ticks(IO)[:tx_start_edges]
        # Find the 1.5-ETU low pulse (the reader's error signal on ATR[2])
        err_pulses = [(atr_edges[i][0], atr_edges[i + 1][0] - atr_edges[i][0])
                      for i in range(len(atr_edges) - 1)
                      if atr_edges[i][1] == 0 and atr_edges[i + 1][1] == 1
                      and abs((atr_edges[i + 1][0] - atr_edges[i][0]) - 3 * ETU_TICKS // 2) < 512]
        self.assertEqual(len(err_pulses), 1)
        self.assertEqual(err_pulses[0][1], 3 * ETU_TICKS // 2, "reader error signal 1.5 ETU on the tick grid")

        # Reader's transmitted header bytes: every bit edge on the tick grid, back-to-back bytes 12 ETU apart
        tx_edges = bench.ticks(IO)[tx_start_edges:]
        idx = 0
        # Bytes 0, 1, 2, 3 (rejected by card), 3 (repeated), 4
        starts = []
        for k, byte in enumerate([HEADER[0], HEADER[1], HEADER[2], HEADER[3], HEADER[3], HEADER[4]]):
            want = char_edges(byte, ETU_TICKS)
            got = tx_edges[idx:idx + len(want)]
            t0 = got[0][0]
            starts.append(t0)
            for (off, lv), (inst, glv) in zip(want, got):
                self.assertEqual(glv, lv)
                self.assertEqual(inst - t0, off, f"header tx {k} edge on the tick grid")
            idx += len(want)
            if k == 3:                                   # skip the card's error signal (falling + rising)
                idx += 2
        for a, b in ((0, 1), (1, 2), (2, 3), (4, 5)):    # accepted back-to-back bytes: exact 12 ETU
            self.assertEqual(starts[b] - starts[a], 12 * ETU_TICKS, "12 ETU guard on the tick grid")

        line = sigrok_uart(bench, IO, 3720, parity="even")    # an ETU: 372 card clocks of 10
        self.assertEqual(line[:4], ["3B", "02", "14", "Parity error"], "sigrok: the ATR's bad parity")
        self.assertEqual(line[-len(answer):], [f"{b:02X}" for b in answer], "sigrok: the answer")

    def test_card_clock_from_the_board(self):
        """The reader alone, on the one SM of the Tiny Tapeout chip: the card's 5 MHz clock comes
        from the board's microcontroller, at a phase of its own; answer to reset with a parity
        error signalled and repeated, then a command and its answer."""
        bench = Bench(n_sm=1, pullups=1 << IO)
        bench.load(0, (HERE / "iso7816_reader.asm").read_text())
        bench.add(ClockSource(CLK, 5, start=3))
        card = bench.add(IsoCard(IO, CLK, RST, ATR, DATA, bad_parity=[2]))
        bench.start(1)
        bench.run(2_000_000, until=lambda: len(bench.received[0]) >= len(ATR) + 1)
        atr = bench.received[0][:]
        self.assertEqual([w & 0xFF for w in atr if not w & ERROR], ATR)
        bench.run(20 * 3720)
        bench.send(0, HEADER)
        answer = [HEADER[1], *DATA, 0x90, 0x00]
        bench.run(3_000_000, until=lambda: len(bench.received[0]) >= len(atr) + len(answer))
        bench.run(20 * 3720)
        self.assertEqual(card.errors, [])
        self.assertEqual(bench.errors(), [])
        self.assertEqual(card.received, HEADER)
        self.assertEqual([w & 0xFF for w in bench.received[0][len(atr):]], answer)
        self.assertEqual(card.reader_signals, 1)
        self.assertFalse(bench.chip.sms[0].late)
        self.assertFalse(bench.chip.sms[0].overrun)

    def test_io_rise_glitch_after_parity_error_and_stop_bit(self):
        """A 25-40 ns fall/rise glitch pair across different half-clocks after I/O rises — as
        from a slow 20 kohm pull-up without input hysteresis — must not mis-anchor the next start
        bit or overrun channel A: tested after a reader parity-error signal release (stale rising
        edge and post-100ns fall/rise pair), after an ordinary character's stop bit, on a
        bad-parity byte's stop bit, on reader TX data/stop rises, and on a card error-signal
        release."""
        rsrc = (HERE / "iso7816_reader.asm").read_text()
        csrc = (HERE / "iso7816_clk.asm").read_text()

        # Short ATR cases:
        # [0x14, 0x50] with bad_parity=[0] (10 clean rises): rise 4 = parity-error release at
        # 12.0 ETU (before retried 0x14 start bit), rise 7 = 0x14 retry stop bit at 10.0 ETU
        # (before 0x50 start bit).
        # [0x3B, 0x14, 0x50] with bad_parity=[0] (13 clean rises): rise 3 = bad-parity 0x3B stop
        # bit (parity 0 -> rises at 10.0 ETU before error signal), rise 4 = parity-error release,
        # rise 10 = ordinary 0x14 stop bit (before 0x50 start bit).
        rx_cases = [
            ("parity_err_stale_rise", [0x14, 0x50], [0], [4], (768, 384), 10),
            ("parity_err_fall_rise", [0x14, 0x50], [0], [4], (2560, 384), 10),
            ("stop_bit_and_bad_stop", [0x3B, 0x14, 0x50], [0], [3, 4, 10], (320, 384), 13),
        ]
        for name, atr_bytes, bad, rises, pulse, clean in rx_cases:
            with self.subTest(case=name):
                bench = Bench(pullups=1 << IO)
                bench.load(0, rsrc)
                bench.load(1, csrc)
                card = bench.add(IsoCard(IO, CLK, RST, atr_bytes, DATA,
                                         bad_parity=bad, glitch=rises, glitch_pulse=pulse))
                bench.start(0b11)
                bench.run(400_000, until=lambda: len(bench.received[0]) >= len(atr_bytes) + len(bad))
                bench.run(4 * 3720)
                sm = bench.chip.sms[0]
                self.assertEqual(card.errors, [])
                self.assertEqual(bench.errors(), [])
                self.assertFalse(sm.late, "no late timed writes/samples")
                self.assertFalse(sm.overrun, "no channel A overrun")
                self.assertEqual([w & 0xFF for w in bench.received[0] if not w & ERROR], atr_bytes)
                self.assertEqual([w & 0xFF for w in bench.received[0] if w & ERROR],
                                 [atr_bytes[i] for i in bad])
                self.assertEqual(card.reader_signals, len(bad))
                io_rises = [t for t, lv in bench.ticks(IO) if lv == 1]
                self.assertEqual(len(io_rises), clean + len(rises), "glitch rise(s) actually occurred")

        # Full exchange with glitches across parity-error release, ordinary ATR stop bit,
        # reader TX bit/stop rises (0xB0 bit 4, 0x60 stop bit), card error-signal release, and
        # answer stop bit (0xDE stop bit before 0x90 start bit): 29 clean rises.
        atr_bytes = [0x14, 0x50]
        hdr = [0x00, 0xB0, 0x60, 0x00, 0x01]
        rises = [4, 7, 12, 15, 17, 25]
        with self.subTest(case="full_exchange_multi"):
            bench = Bench(pullups=1 << IO)
            bench.load(0, rsrc)
            bench.load(1, csrc)
            card = bench.add(IsoCard(IO, CLK, RST, atr_bytes, DATA,
                                     bad_parity=[0], reject=[3], glitch=rises,
                                     glitch_pulse=(2560, 448)))
            bench.start(0b11)
            bench.run(400_000, until=lambda: len(bench.received[0]) >= len(atr_bytes) + 1)
            atr = bench.received[0][:]
            bench.run(20 * 3720)
            bench.send(0, hdr)
            answer = [hdr[1], DATA[0], 0x90, 0x00]
            bench.run(800_000, until=lambda: len(bench.received[0]) >= len(atr) + len(answer))
            bench.run(20 * 3720)
            sm = bench.chip.sms[0]
            self.assertEqual(card.errors, [])
            self.assertEqual(bench.errors(), [])
            self.assertFalse(sm.late)
            self.assertFalse(sm.overrun)
            self.assertEqual([w & 0xFF for w in atr if not w & ERROR], atr_bytes)
            self.assertEqual(card.received, hdr)
            self.assertEqual([w & 0x1FF for w in bench.received[0][len(atr):]],
                             [b | (bin(b).count("1") & 1) << 8 for b in answer])
            self.assertEqual((card.reader_signals, card.card_signals), (1, 1))
            io_rises = [t for t, lv in bench.ticks(IO) if lv == 1]
            self.assertEqual(len(io_rises), 29 + len(rises), "glitch rise(s) actually occurred")


if __name__ == "__main__":
    unittest.main()
