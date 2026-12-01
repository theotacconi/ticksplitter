#!/usr/bin/env python3
"""The board's tools on the Python model (1 SM, as taped out), through the bridge's firmware:
the bring-up checks, single-SM pad loopbacks, listen.py from a recording or --record to the
frames printed in each family of the learner, bridge commands, and explain.py. The recordings are
sigrok session files of the reference devices and the chip's programs, played on the model's
pins as a logic analyzer would have seen them.

    python3 board/test_board.py
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "test" / "learn")]
import bringup                                           # noqa: E402
import loopback                                          # noqa: E402
from board import Board, Model                           # noqa: E402
from chip import PC                                      # noqa: E402
from host import Host                                    # noqa: E402
from learn import Capture, write_sigrok                  # noqa: E402
from seeds import seeded                                 # noqa: E402
import test_learn as T                                   # noqa: E402


class BringUp(unittest.TestCase):

    def test_checks_pass_on_the_model(self):
        board = Board(Model())
        host = Host(board)
        for check in bringup.CHECKS:
            host.write(0, 0x20, 0x10)
            self.assertIsNone(check(board, host), check.__name__)


class Loopback(unittest.TestCase):

    def test_checks_pass_on_the_model(self):
        host = Host(Board(Model()))
        for check in loopback.CHECKS:
            loopback.release(host)
            self.assertIsNone(check(host), check.__name__)


class Listen(unittest.TestCase):
    """listen.py --model on a recording at 1 sample a clock."""

    def listen(self, levels: list[int], *args: str) -> list[str]:
        with tempfile.TemporaryDirectory() as d:
            write_sigrok(Path(d) / "rec.sr", levels, 1e6)
            out = subprocess.run([sys.executable, str(HERE / "listen.py"), str(Path(d) / "rec.sr"),
                                  "--model", "--clock-hz", "1e6", *args],
                                 capture_output=True, text=True, check=True).stdout
        return out.splitlines()

    def test_hdlc_frames_with_their_crc(self):
        """One frame of the recording corrupted on the line: the CRC is learned from the
        others, and that frame is printed with the CRC wrong."""
        rnd = seeded(1)
        frames = [[rnd.randrange(256) for _ in range(n)] for n in (4, 9, 2, 12, 6, 3, 7, 5)]
        levels = T.hdlc_trace(frames)
        edges = T.bursts(T.Capture.from_levels(levels), 80)[3][1]
        t = next(t for t in range(edges[0] + 8 * 50, edges[-1], 8) if t not in edges)
        levels[t:] = [lv ^ 1 for lv in levels[t:]]      # NRZI: a bit of the fourth frame flipped
        out = self.listen(levels, "--lsb")
        self.assertIn("learned frames: nrzi", out[0])
        self.assertIn("(one recorded frame wrong)", out[0])
        got = [line.split() for line in out[3:]]
        self.assertEqual(len(got), len(frames))
        for k, (words, f) in enumerate(zip(got, frames)):
            self.assertEqual(words[-2:], ["CRC", "WRONG" if k == 3 else "ok"])
            if k != 3:
                self.assertEqual(words[2:3 + len(f)], [f"{b:02x}" for b in [0x7E, *f]])

    def test_nec_remote(self):
        rnd = seeded(2)
        frames = [(rnd.randrange(256), rnd.randrange(256)) for _ in range(4)]
        bench = T.Bench()
        remote = bench.add(T.NecRemote(0, frames, us=0.2, start=100, gap=40000))
        bench.run(remote.end + 100)
        out = self.listen(bench.trace, "--lsb")
        self.assertIn("learned pulses: pulse distance", out[0])
        self.assertEqual(out[3:], [f"  32 bits  {a:02x} {a ^ 255:02x} {c:02x} {c ^ 255:02x}"
                                   for a, c in frames])

    def test_biphase_mark_is_not_pulse_widths(self):
        """Biphase mark has two pulse widths, and the pulses family explains it too, with a
        frame at every long space: the family that finds fewer frames is the one learned."""
        frames = T.bmc_frames(seeded(4), 5)
        bench = T.Bench()
        tx = bench.add(T.BmcTx(0, 40, frames, start=100, gap=20))
        bench.run(tx.end + 100)
        out = self.listen(bench.trace)
        self.assertIn("learned frames: bmc", out[0])
        self.assertEqual([int(line.split()[0]) for line in out[3:]], [len(f) for f in frames])

    def test_uart(self):
        text = b"Ticksplitter, from a recording"
        bench = T.Bench(pullups=1)
        tx = bench.add(T.UartTx(0, 40, list(text), start=300))
        bench.run(tx.end + 300)
        out = self.listen(bench.trace)
        self.assertIn("learned async: async serial 8N1", out[0])
        self.assertEqual("".join(eval(line.split(maxsplit=1)[1]) for line in out[3:]),
                         text.decode())

    def test_the_chip_records_its_line(self):
        """--record: edges.asm on SM 0 records an external 8E1 UART line on pin 0, the learner
        reads the chip's recording, and the generated receiver replaces edges.asm on SM 0."""
        import contextlib
        import io
        import listen
        first, then = b"a recording made by the chip", b"received by what it learned"

        def uart_capture(data: bytes) -> Capture:
            bench = T.Bench(pullups=1)
            tx = bench.add(T.UartTx(0, 40, list(data), start=200, parity="even"))
            bench.run(tx.end + 200)
            return Capture.from_levels(bench.trace)

        cap1, cap2 = uart_capture(first), uart_capture(then)

        class RecordModel(listen.Model):
            def __init__(self, play=None):
                super().__init__({0: cap1})
                self.stage = 0

            def ask(self, line):
                ans = super().ask(line)
                if self.stage == 0 and self.chip.en & 1:     # edges.asm started: play first burst
                    self.stage = 1
                    self.chip.t0 = self.chip.cycle
                elif self.stage == 1 and not (self.chip.en & 1):  # recording done: arm second burst
                    self.stage = 2
                    self.chip.play = {0: cap2}
                    self.chip.t0 = None
                return ans

        out = io.StringIO()
        argv, sys.argv = sys.argv, ["listen.py", "--record", "0.02", "--record-unit", "8",
                                    "--model", "--clock-hz", "1e6"]
        model, listen.Model = listen.Model, RecordModel
        try:
            with contextlib.redirect_stdout(out):
                listen.main()
        finally:
            sys.argv, listen.Model = argv, model
        lines = out.getvalue().splitlines()
        self.assertIn("learned async: async serial 8E1, 40.00 clocks a bit", lines[2])
        self.assertEqual("".join(eval(line.split(maxsplit=1)[1]) for line in lines[5:]),
                         then.decode())

    def test_ps2_keyboard_with_its_parity(self):
        rnd = seeded(3)
        keys = [rnd.randrange(256) for _ in range(56)]  # 41 different ones prove a parity
        bench = T.Bench(pullups=3)
        bench.add(T.Ps2Device(1, 0, keys))
        bench.run(50 + 1080 * len(keys) + 300)
        out = self.listen(bench.trace, "--channel", "D0", "--clock-channel", "D1", "--pin", "2")
        self.assertIn("learned clocked: data pin D0 on clock pin D1, mode 2", out[0])
        want = [f"  11 bits  {int(''.join(map(str, T.ps2_bits(k)[:8])), 2):02x} +" for k in keys]
        got = out[3:]
        self.assertEqual(len(got), len(keys))
        for line, w in zip(got, want):
            self.assertTrue(line.startswith(w) and line.endswith("CRC ok"), line)


class Pads(unittest.TestCase):

    def test_a_recording_on_an_input_only_pin(self):
        """Pins 11-15 read ui_in: a recording played there, whatever the chip drives."""
        m = Model({11: Capture(1, [])})
        m.chip.step(5)
        self.assertEqual(m.chip.pin_in >> 11 & 1, 1)

    def test_a_word_starting_with_e_is_no_error(self):
        """MISO words are hex: STATUS with a PC of 0xE0..0xEF starts with 'e', and is an answer."""
        host = Host(Board(Model()))
        host.write(0, PC, 0xE0)
        self.assertEqual(host.read(0, PC), [0xE0])


class Bridge(unittest.TestCase):

    def test_the_peripherals_commands(self):
        """pico/main.py: banner, a peripheral's command goes to it, its error is an e answer,
        and the chip's SPI lines are as before."""
        import main as bridge
        more = {"ut": lambda a: "r " + a[0], "ur": lambda a: 1 // 0}
        xfer = lambda out: bytes(b ^ 0xFF for b in out)              # noqa: E731
        self.assertEqual(bridge.reply("?\n", xfer, lambda: 0, None, more), "ticksplitter-bridge 1")
        self.assertEqual(bridge.reply("ut 00ff\n", xfer, lambda: 0, None, more), "r 00ff")
        self.assertTrue(bridge.reply("ur\n", xfer, lambda: 0, None, more).startswith("e ur "))
        self.assertEqual(bridge.reply("1234 00ff\n", xfer, lambda: 0, None, more), "edcb ff00")
        self.assertEqual(bridge.reply("ut 00\n", xfer, lambda: 0, None), "e ut 00")


class Explain(unittest.TestCase):

    def test_frames_decoded_are_the_ones_learned(self):
        """explain.py's trace of a real remote's recording: the frames it decodes by what was
        learned, each with its time, are the frames learn.py learned from; the repeat codes are
        not."""
        import explain
        from learn import Capture, infer_pulses
        for name, frames, codes in (("nec_remote.sr", 10, 9), ("midea_ac_remote.sr", 14, 10)):
            cap = Capture.from_sigrok(HERE / "captures" / name, 27e6)["D0"]
            p = infer_pulses(cap)
            lines: list[str] = []
            got = explain.explain_pulses(cap, p, 27e6, True, lines.append)
            self.assertEqual(sorted(got), sorted(map(list, {tuple(f) for f in p.frames})), name)
            self.assertEqual(sum(" bits " in line for line in lines), frames, name)
            self.assertIn(f"{codes} different codes in {frames} frames", lines[-1], name)


if __name__ == "__main__":
    unittest.main()
