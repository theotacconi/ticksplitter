#!/usr/bin/env python3
"""Tests for sim/model/cert.py (static lead certificate for Ticksplitter ISA v1).

    python3 test/model/test_cert.py
    python3 test/model/test_cert.py -v
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "model"))

import asm   # noqa: E402
import cert  # noqa: E402
from chip import Chip  # noqa: E402
from emu import StateMachine  # noqa: E402


def _run_sm(src: str, clocks: int = 200, sched: int = 0xF, tx_words: list[int] | None = None) -> StateMachine:
    """Run assembled program on Chip with issue schedule `sched` and return SM 0."""
    prog = asm.assemble(src)
    cfg = prog.config()
    chip = Chip(n_sm=1)
    sm = chip.sms[0]
    sm.load_program(prog)
    for k, v in cfg.items():
        if hasattr(sm, k):
            setattr(sm, k, v)
    sm.reset()
    sm.pc = cfg["start"]
    sm.x = cfg["x"]
    sm.y = cfg["y"]
    for w in tx_words or ():
        sm.tx_fifo.append(w)
    chip.share[0] = (chip.share[0] & ~0xF) | sched
    chip._resolve_share()
    chip.en = 1
    for _ in range(clocks):
        chip.step()
    return sm


class TestCertSmallPrograms(unittest.TestCase):

    def test_certified_program(self):
        src = """
            .unit 2
            .set_pins 0 1
                time now + 256
                set pins, 1 @t
                time + 128
                set pins, 0 @t
            done:
                jmp done
        """
        prog = asm.assemble(src)
        c = cert.certify(prog, slots=4, source=src)
        self.assertTrue(c.ok)
        self.assertEqual(c.min_lead, 768)
        self.assertEqual(c.failures, [])
        sm = _run_sm(src, clocks=30, sched=0xF)
        self.assertFalse(sm.late)
        self.assertGreaterEqual(sm.min_lead, c.min_lead)

    def test_too_small_at_slots_2_fine_at_4(self):
        src = """
            .unit 2
            .set_pins 0 1
                time now + 192
                set pins, 1 @t
            done:
                jmp done
        """
        prog = asm.assemble(src)
        c4 = cert.certify(prog, slots=4, source=src)
        self.assertTrue(c4.ok)
        self.assertEqual(c4.min_lead, 512)
        self.assertFalse(_run_sm(src, clocks=20, sched=0xF).late)

        c2 = cert.certify(prog, slots=2, source=src)
        self.assertFalse(c2.ok)
        self.assertEqual(c2.min_lead, 256)
        self.assertEqual(len(c2.failures), 1)
        pc, lno, text, bound = c2.failures[0]
        self.assertEqual((pc, lno, bound), (1, 5, 256))
        self.assertIn("set pins, 1 @t", text)
        self.assertTrue(_run_sm(src, clocks=20, sched=0x5).late)

    def test_loop_loses_lead_rejected(self):
        src = """
            .unit 4
            .set_pins 0 1
                time now + 128
            loop:
                set pins, 1 @t
                time + 16
                jmp loop
        """
        prog = asm.assemble(src)
        c = cert.certify(prog, slots=4, source=src)
        self.assertFalse(c.ok)
        self.assertEqual(c.min_lead, float("-inf"))
        self.assertEqual(c.failures[0][1], 6)
        self.assertTrue(_run_sm(src, clocks=60, sched=0xF).late)

    def test_loop_keeps_lead_certified(self):
        src = """
            .unit 2
            .set_pins 0 1
                time now + 256
            loop:
                set pins, 1 @t
                time + 192
                jmp loop
        """
        prog = asm.assemble(src)
        # 2 instructions per turn = 512 ticks at slots=4, +768 ticks -> +256 net/turn
        c4 = cert.certify(prog, slots=4, source=src)
        self.assertTrue(c4.ok)
        self.assertEqual(c4.min_lead, 768)
        self.assertFalse(_run_sm(src, clocks=100, sched=0xF).late)

        # At slots=2 (P=512): 2 instructions = 1024 ticks > 768 -> loses 256/turn -> rejected
        c2 = cert.certify(prog, slots=2, source=src)
        self.assertFalse(c2.ok)
        self.assertEqual(c2.min_lead, float("-inf"))
        self.assertTrue(_run_sm(src, clocks=100, sched=0x5).late)

    def test_wait_until_t_then_timed_write_rejected(self):
        src = """
            .unit 2
            .set_pins 0 1
                time now + 256
                wait until t
                set pins, 1 @t
            done:
                jmp done
        """
        prog = asm.assemble(src)
        c = cert.certify(prog, slots=4, source=src)
        self.assertFalse(c.ok)
        self.assertEqual(c.min_lead, float("-inf"))
        self.assertEqual(c.failures[0][1], 6)
        self.assertTrue(_run_sm(src, clocks=30, sched=0xF).late)


class TestCertFeatures(unittest.TestCase):

    def test_no_timed_writes(self):
        prog = asm.assemble("nop\nwait 1 gpio 0\njmp 0")
        c = cert.certify(prog, slots=1)
        self.assertTrue(c.ok)
        self.assertIsNone(c.min_lead)
        self.assertEqual(c.failures, [])

    def test_at_t_plus_cadence(self):
        src = """
            .unit 4
            .x 100
            .set_pins 0 1
                time step x
                time now + 100
            loop:
                set pins, 1 @t+
                set pins, 0 @t+
                jmp loop
        """
        prog = asm.assemble(src)
        c = cert.certify(prog, slots=4, source=src)
        self.assertTrue(c.ok)
        self.assertGreaterEqual(c.min_lead, 512)
        self.assertTrue(any("X >= 100" in a for a in c.assumptions))
        self.assertFalse(_run_sm(src, clocks=100, sched=0xF).late)

    def test_set_pau_ctl_at_t(self):
        src = """
            .unit 2
            .out_pins 0
                time now + 192
                set pau_ctl, tx @t
            done:
                jmp done
        """
        prog = asm.assemble(src)
        self.assertTrue(cert.certify(prog, slots=4, source=src).ok)
        self.assertFalse(cert.certify(prog, slots=2, source=src).ok)

    def test_tw_queue_full_stall_rejected(self):
        # 5 writes at the same instant T: 5th stalls until T-256 and issues late!
        src = """
            .unit 4
            .set_pins 0 1
                time now + 128
                set pins, 1 @t
                set pins, 0 @t
                set pins, 1 @t
                set pins, 0 @t
                set pins, 1 @t
            done:
                jmp done
        """
        prog = asm.assemble(src)
        c = cert.certify(prog, slots=4, source=src)
        self.assertFalse(c.ok)
        self.assertEqual(len(c.failures), 1)
        self.assertEqual(c.failures[0][1], 9)
        self.assertLess(c.failures[0][3], 512)
        self.assertTrue(_run_sm(src, clocks=30, sched=0xF).late)

    def test_time_event_bound(self):
        # wait event a -> time event + d -> set pins, 1 @t
        # At slots=4 (P=256): at wait event, age_E <= 640; at time event, age_E <= 896;
        # at set pins, -256 -> need d >= 640 + 2*256 + 512 = 1664 ticks.
        src_bad = """
            .unit 4
            .set_pins 0 1
                wait event a
                time event + 100
                set pins, 1 @t
            done:
                jmp done
        """
        # 100 << 4 = 1600 -> 1600 - 896 - 256 = 448 < 512 -> fail
        c_bad = cert.certify(asm.assemble(src_bad), slots=4, source=src_bad)
        self.assertFalse(c_bad.ok)
        self.assertEqual(c_bad.min_lead, 448)

        src_ok = """
            .unit 4
            .set_pins 0 1
                wait event a
                time event + 104
                set pins, 1 @t
            done:
                jmp done
        """
        # 104 << 4 = 1664 -> 1664 - 896 - 256 = 512 >= 512 -> pass
        c_ok = cert.certify(asm.assemble(src_ok), slots=4, source=src_ok)
        self.assertTrue(c_ok.ok)
        self.assertEqual(c_ok.min_lead, 512)

    def test_wait_event_until_t_timeout_guard(self):
        # Without checking timeout, E might be stale -> rejected
        src_unguarded = """
            .unit 4
            .set_pins 0 1
                time now + 200
                wait event a until t
                time event + 200
                set pins, 1 @t
        """
        self.assertFalse(cert.certify(asm.assemble(src_unguarded), slots=4).ok)

        # Guarded by jmp timeout -> !timeout path has fresh E
        src_guarded = """
            .unit 4
            .set_pins 0 1
                time now + 200
                wait event a until t
                jmp timeout, timed_out
                time event + 200
                set pins, 1 @t
            timed_out:
                jmp timed_out
        """
        c = cert.certify(asm.assemble(src_guarded), slots=4, source=src_guarded)
        self.assertTrue(c.ok)
        self.assertGreaterEqual(c.min_lead, 512)

    def test_out_pc_rejected(self):
        src = """
            .set_pins 0 1
                out pc, 4
        """
        c = cert.certify(asm.assemble(src), slots=4, source=src)
        self.assertFalse(c.ok)
        self.assertEqual(len(c.failures), 1)
        self.assertIsNone(c.failures[0][3])

    def test_register_presets_overwritten_and_regs_override(self):
        # .x preset is ignored if X is written on a path before use
        src_written = """
            .unit 0
            .x 2000
            .set_pins 0 1
                set x, 100
                time now + x
                set pins, 1 @t
        """
        c = cert.certify(asm.assemble(src_written), slots=4, source=src_written)
        self.assertFalse(c.ok)
        self.assertEqual(c.assumptions, [])

        # regs overrides and records assumption
        src_pull = """
            .unit 2
            .set_pins 0 1
                pull block
                time now + 1024ticks
                time + x
                set pins, 1 @t
            done:
                jmp done
        """
        c_no_reg = cert.certify(asm.assemble(src_pull), slots=4, source=src_pull)
        self.assertTrue(c_no_reg.ok)
        self.assertEqual(c_no_reg.min_lead, 512)
        self.assertEqual(c_no_reg.assumptions, [])

        c_with_reg = cert.certify(asm.assemble(src_pull), slots=4, regs={"x": 1000}, source=src_pull)
        self.assertTrue(c_with_reg.ok)
        self.assertEqual(c_with_reg.min_lead, 4512)
        self.assertEqual(c_with_reg.assumptions, ["X >= 1000 at every time + x"])

    def test_diamond_dag_no_false_widening(self):
        src = """
            .unit 3
            .set_pins 0 1
                time now + 160
                jmp cond0, fast
                nop
            fast:
                set pins, 1 @t
            done:
                jmp done
        """
        c = cert.certify(asm.assemble(src), slots=4, source=src)
        self.assertTrue(c.ok)
        self.assertEqual(c.min_lead, 512)

    def test_cli(self):
        uart_tx = ROOT / "programs" / "uart" / "uart_tx.asm"
        cert_py = ROOT / "sim" / "model" / "cert.py"
        r4 = subprocess.run([sys.executable, str(cert_py), str(uart_tx), "--slots", "4"],
                            capture_output=True, text=True)
        self.assertEqual(r4.returncode, 0)
        self.assertIn("OK:", r4.stdout)

        r2 = subprocess.run([sys.executable, str(cert_py), str(uart_tx), "--slots", "2"],
                            capture_output=True, text=True)
        self.assertEqual(r2.returncode, 1)
        self.assertIn("FAIL:", r2.stdout)


class TestAssembler(unittest.TestCase):
    """The assembler's `.certify N` and `--certify N`: a program not proved on time is refused,
    at the line of the first timed write the certificate cannot bound."""

    def test_directive(self):
        src = (ROOT / "programs" / "uart" / "uart_tx.asm").read_text()
        self.assertTrue(asm.assemble(".certify 4\n" + src))
        with self.assertRaises(asm.AssemblerError) as e:
            asm.assemble(".certify 2\n" + src)
        line = next(i for i, t in enumerate(src.splitlines(), 2) if t.strip().startswith("set pins, 0 @t"))
        self.assertEqual(e.exception.line_num, line)
        self.assertIn("2 slot(s) of 4", e.exception.message)
        with self.assertRaises(asm.AssemblerError):
            asm.assemble(".certify 3\n" + src)

    def test_lines_kept(self):
        prog = asm.assemble("nop\n; a comment\nloop:\n  jmp loop\n")
        self.assertEqual(prog.lines, [(1, "nop"), (4, "jmp loop")])

    def test_cli(self):
        uart_tx = ROOT / "programs" / "uart" / "uart_tx.asm"
        asm_py = ROOT / "sim" / "model" / "asm.py"
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / "u.bin")
            ok = subprocess.run([sys.executable, str(asm_py), str(uart_tx), "-o", out, "--certify", "4"],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            bad = subprocess.run([sys.executable, str(asm_py), str(uart_tx), "-o", out, "--certify", "2"],
                                 capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)
            self.assertIn("not certified", bad.stderr)


class TestAllPrograms(unittest.TestCase):

    def test_all_programs(self):
        asm_files = sorted((ROOT / "programs").glob("*/*.asm"))
        self.assertGreater(len(asm_files), 0)
        rows: list[str] = []
        for path in asm_files:
            src = path.read_text(encoding="utf-8")
            prog = asm.assemble(src)
            cols: list[str] = []
            prev_lead = None
            for slots in (4, 2, 1):
                c = cert.certify(prog, slots=slots, source=src)
                self.assertEqual(c.ok, not c.failures)
                if c.ok:
                    if c.min_lead is not None:
                        self.assertGreaterEqual(c.min_lead, 512)
                        if prev_lead is not None:
                            self.assertLessEqual(c.min_lead, prev_lead)
                        prev_lead = c.min_lead
                    cols.append("ok (no @t)" if c.min_lead is None else f"ok ({c.min_lead})")
                else:
                    self.assertTrue(c.failures)
                    _, lno, _, bound = c.failures[0]
                    b_str = "out pc" if bound is None else ("-inf" if bound == float("-inf") else str(bound))
                    cols.append(f"L{lno} ({b_str})")
                    prev_lead = None
            rel = path.relative_to(ROOT / "programs")
            rows.append(f"| {str(rel):32s} | {cols[0]:12s} | {cols[1]:12s} | {cols[2]:12s} |")

        if any(a in ("-v", "--verbose") for a in sys.argv[1:]):
            print("\n| Program                          | slots=4      | slots=2      | slots=1      |")
            print("|----------------------------------|--------------|--------------|--------------|")
            print("\n".join(rows))


if __name__ == "__main__":
    unittest.main()
