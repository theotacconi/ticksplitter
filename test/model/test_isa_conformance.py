#!/usr/bin/env python3
"""ISA conformance of the golden model (sim/model/emu.py, sim/model/chip.py): every instruction,
timing rule and field of sim/model/ISA.md (Ticksplitter ISA v1), with expected values worked out
from the specification, not from the model.

    python3 test/model/test_isa_conformance.py
"""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test" / "shared"))
from asm import AssemblerError, assemble, disassemble                # noqa: E402
from chip import CTRL, STATUS, TICK_CFG, Chip, TAP_TYP               # noqa: E402
from emu import StateMachine, ceil_clk, sdiff                        # noqa: E402
from host import Host                                                # noqa: E402
from seeds import seeded                                             # noqa: E402


def sm_of(src: str, **cfg) -> StateMachine:
    sm = StateMachine(assemble(src))
    for k, v in cfg.items():
        setattr(sm, k, v)
    return sm


def run(sm: StateMachine, n: int) -> StateMachine:
    for _ in range(n):
        sm.step()
    return sm


def chip_of(src: str, **cfg) -> Chip:
    chip = Chip(2)
    Host(chip).load(0, assemble(src), **cfg)
    chip.reg_write(0, CTRL, 1)
    return chip


HALT = "\nhalt:\n    jmp halt\n"


class Jmp(unittest.TestCase):

    def test_full_8bit_targets(self):
        prog = assemble("jmp 200\n" + "nop\n" * 199 + "set x, 42\n" + HALT)
        self.assertEqual(prog[0], 200)
        sm = run(StateMachine(prog), 2)
        self.assertEqual((sm.pc, sm.x), (201, 42))

    def test_reserved_cond_1_is_nop(self):
        word = (1 << 10) | 5                                         # JMP cond=001, target=5
        sm = run(sm_of(f".word {word:#x}\nset x, 1" + HALT), 2)
        self.assertEqual((sm.pc, sm.x), (2, 1))
        self.assertEqual(disassemble(word), f".word {word:#06x}")

    def test_x_and_y_post_decrement(self):
        for reg in "xy":
            sm = sm_of(f"jmp {reg}--, 2\nnop\nnop" + HALT)
            setattr(sm, reg, 0)
            run(sm, 1)
            self.assertEqual((sm.pc, getattr(sm, reg)), (1, 0xFFFF), f"{reg} = 0: not taken, wraps")
            sm = sm_of(f"jmp {reg}--, 2\nnop\nnop" + HALT)
            setattr(sm, reg, 1)
            run(sm, 1)
            self.assertEqual((sm.pc, getattr(sm, reg)), (2, 0), f"{reg} = 1: taken, then 0")

    def test_programmable_conditions(self):
        sm = sm_of("jmp cond2, 3\njmp cond0, 3\nnop\nnop")
        sm.cond = [0x60, 0x61, 0x85, 0xE4]                           # COND2 = NOT gpio 5
        sm.gpio_in = 1 << 5
        self.assertEqual(run(sm, 1).pc, 1, "gpio 5 high: NOT gpio 5 false")
        self.assertEqual(run(sm, 1).pc, 3, "X == 0 true")

    def test_jump_far_and_wait_on_x_bit(self):
        src = "jmp far\n" + "nop\n" * 100 + """
        far:
            set x, 4
            wait 1 x 2
            jmp !x, bad
            jmp x--, done
        bad:
            irq 1
        done:
            irq 0
        end:
            jmp end
        """
        sm = run(StateMachine(assemble(src)), 10)
        self.assertTrue(sm.irq_flags[0] and not sm.irq_flags[1])
        self.assertGreaterEqual(sm.pc, 100)


class Wrap(unittest.TestCase):

    def test_wrap_bottom_top(self):
        sm = sm_of("set x, 1\n.wrap_target\nset y, 2\nset y, 3\n.wrap\nset x, 9")
        pcs = [run(sm, 1).pc for _ in range(5)]
        self.assertEqual(pcs, [1, 2, 1, 2, 1])
        self.assertEqual(sm.x, 1, "instruction after wrap_top never runs")


class TimeOps(unittest.TestCase):

    def test_arithmetic_and_unit_scaling(self):
        sm = sm_of("""
            .unit 4
                time now + 10      ; T = 0 + (10 << 4) = 160
                time + 5           ; T = 240
                time - 3           ; T = 192
                time half x        ; H = X << 4
                time event + y     ; T = E + (Y << 4)
        """ + HALT)
        sm.x, sm.y, sm.E = 40, 2, 1000
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (160, False))
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (240, False))
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (192, False))
        run(sm, 1)
        self.assertEqual(sm.H, 640)
        self.assertTrue(sm.passed, "now = 768 >= 192 set passed; time half keeps passed")
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (1032, False))

    def test_osr_and_null_sources_do_not_shift_osr(self):
        sm = sm_of("time now + osr\ntime + null" + HALT)
        sm.osr, sm.osr_count = 100, 4
        run(sm, 2)
        self.assertEqual((sm.T, sm.osr, sm.osr_count), (100, 100, 4))

    def test_at_least_now_plus_d(self):
        sm = sm_of("""
                time at least now + 511     ; passed=1 -> sets T = 0 + 511
                time at least now + 100     ; now=256, cand=356 <= 511 -> keeps T=511
                time at least now + 400     ; now=512, passed=1 (512>=511) -> T = 512 + 400 = 912
                time at least now + 500     ; now=768, passed=0, cand=1268 > 912 -> T = 1268
        """ + HALT)
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (511, False))
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (511, False))
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (912, False))
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), (1268, False))

    def test_measure_scaling_and_clamp(self):
        sm = sm_of("""
            .unit 2
                time x             ; (E - T) >> 2
                time y, now        ; (now - T) >> 2
        """ + HALT)
        sm.T, sm.E, sm.now = 100, 503, 1000
        run(sm, 2)
        # clock 0: E - T = 403 -> 403 >> 2 = 100
        # clock 1: now = 1256, now - T = 1156 -> 1156 >> 2 = 289
        self.assertEqual((sm.x, sm.y), (100, 289))

        # Ref before T clamps to 0; large positive clamps to 65535
        sm = sm_of(".unit 1\ntime x\ntime y, now" + HALT)
        sm.T, sm.E, sm.now = 1000, 999, 200000
        run(sm, 2)
        self.assertEqual((sm.x, sm.y), (0, 65535))

    def test_passed_stale_beyond_half_range(self):
        """A T left stale for > 2^31 ticks still reads as past via sticky `passed`."""
        sm = sm_of("""
                time now + 256     ; T = 256
                wait until t       ; passes at now = 256 (sets passed=1)
                wait until t       ; run after advancing now by > 2^31 ticks
                time at least now + 256
        """ + HALT)
        run(sm, 2)
        self.assertEqual((sm.pc, sm.passed), (2, True))
        # Jump now past T + 2^31 + 1000: modularly (now - T) now has bit 31 = 1!
        sm.now = (sm.T + 0x80000000 + 2560) & 0xFFFFFFFF
        self.assertTrue(sm.passed)
        self.assertEqual(sm._sm_status(13), 1)
        run(sm, 1)
        self.assertEqual(sm.pc, 3, "wait until t sees sticky passed=1, not wrapped modular diff")
        now_at_4 = sm.now
        run(sm, 1)
        self.assertEqual((sm.T, sm.passed), ((now_at_4 + 256) & 0xFFFFFFFF, False))

    def test_time_step(self):
        sm = sm_of("""
            .unit 4
                time step 100
                time step x
                time step y
                time step osr
                time step null
        """ + HALT)
        sm.x, sm.y, sm.osr = 0x1234, 0xABCD, 0x5678
        self.assertEqual((sm.S, sm.passed), (0, True))
        for expected in (100, 0x1234, 0xABCD, 0x5678, 0):
            run(sm, 1)
            self.assertEqual((sm.S, sm.passed), (expected, True), "time step keeps passed")


class In(unittest.TestCase):

    def test_shift_right_and_left(self):
        sm = sm_of("in x, 4\nin y, 4" + HALT)
        sm.x, sm.y = 0xA, 0x5
        run(sm, 2)
        self.assertEqual((sm.isr, sm.isr_count), (0x5A00, 8))
        sm = sm_of("in x, 4\nin y, 4" + HALT, shift_in_right=False)
        sm.x, sm.y = 0xA, 0x5
        run(sm, 2)
        self.assertEqual((sm.isr, sm.isr_count), (0x00A5, 8))

    def test_count_saturates_at_16(self):
        sm = run(sm_of("in null, 12\nin null, 12" + HALT), 2)
        self.assertEqual(sm.isr_count, 16)

    def test_pins_from_in_base_and_status(self):
        sm = sm_of("in pins, 3\nin status, 16" + HALT, in_base=2, shift_in_right=False)
        sm.gpio_in = 0b10110100
        run(sm, 1)
        self.assertEqual(sm.isr, 0b101)
        status = sm.status_word()
        run(sm, 1)
        self.assertEqual(sm.isr, status)

    def test_reserved_pindirs_reads_zero(self):
        word = (0b010 << 13) | (1 << 5) | 4                          # IN PINDIRS, 4
        sm = sm_of(f".word {word:#x}" + HALT, shift_in_right=False)
        sm.pindirs = 0xFFFF
        sm.isr = 0x00FF
        run(sm, 1)
        self.assertEqual((sm.isr, sm.isr_count), (0x0FF0, 4))

    def test_autopush_stalls_on_full_rx_fifo(self):
        sm = sm_of(".push_thresh 4\nin x, 4 auto\nset y, 1" + HALT)
        sm.x = 0xC
        sm.rx_fifo.extend([1, 2, 3, 4])
        run(sm, 3)
        self.assertEqual((sm.pc, sm.isr_count, sm.y), (0, 4, 0), "shifted, waiting to push")
        sm.rx_fifo.popleft()
        run(sm, 1)
        self.assertEqual((sm.rx_fifo[-1], sm.isr_count), (0xC000, 0))
        self.assertEqual(run(sm, 1).y, 1)

    def test_autopush_bytes(self):
        sm = sm_of(".push_thresh 8\nloop:\nin pins, 4 auto\njmp loop")
        sm.gpio_in = 0x5
        run(sm, 12)
        self.assertEqual([w >> 8 for w in sm.rx_fifo], [0x55, 0x55, 0x55])


class Out(unittest.TestCase):

    def test_shift_right_and_left(self):
        sm = sm_of("out x, 4" + HALT)
        sm.osr, sm.osr_count = 0x1234, 0
        run(sm, 1)
        self.assertEqual((sm.x, sm.osr, sm.osr_count), (0x4, 0x0123, 4))
        sm = sm_of("out x, 4" + HALT, shift_out_right=False)
        sm.osr, sm.osr_count = 0x1234, 0
        run(sm, 1)
        self.assertEqual((sm.x, sm.osr, sm.osr_count), (0x1, 0x2340, 4))

    def test_destinations(self):
        sm = sm_of("out pins, 3\nout pindirs, 2\nout isr, 5\nout null, 2\nout pc, 4\nnop\nnop\nset x, 1" + HALT,
                   out_base=14)
        sm.osr, sm.osr_count = 0b0111_10_10101_01_111, 0             # pc 7, null, isr 0x15, dirs 01, pins 111
        run(sm, 6)
        self.assertEqual(sm.gpio_out, 0b11 << 14, "pins 14, 15; pin 16 does not exist")
        self.assertEqual(sm.pindirs, 0b01 << 14)
        self.assertEqual((sm.isr, sm.isr_count), (0x15, 5))
        self.assertEqual(sm.x, 1, "OUT PC jumped to 7")

    def test_out_pc_8bit(self):
        sm = sm_of("out pc, 8\n" + "nop\n" * 199 + "set x, 99" + HALT)
        sm.osr, sm.osr_count = 200, 0
        run(sm, 2)
        self.assertEqual((sm.pc, sm.x), (201, 99))

    def test_pin_groups_stop_at_pin_15_single_pins_wrap(self):
        sm = sm_of("set pins, 7\nwait 1 in_base 15\nset x, 1" + HALT, set_base=14, set_count=3, in_base=1)
        run(sm, 2)
        self.assertEqual((sm.gpio_out, sm.x), (0b11 << 14, 0), "SET stops at pin 15; in_base + 15 = pin 0")
        sm.gpio_in = 1
        run(sm, 2)
        self.assertEqual(sm.x, 1)

    def test_reserved_osr_destination_discards(self):
        sm = sm_of(".word 0x60A4" + HALT)                            # out osr, 4
        sm.osr, sm.osr_count = 0xABCD, 0
        run(sm, 1)
        self.assertEqual((sm.osr, sm.osr_count, sm.x), (0x0ABC, 4, 0))

    def test_autopull(self):
        sm = sm_of("loop:\nout x, 8 auto\njmp loop")                 # pull threshold 16: two bytes a word
        run(sm, 3)
        self.assertEqual((sm.pc, sm.x), (0, 0), "OSR and TX FIFO empty: waits")
        sm.tx_fifo.extend([0x2211, 0x4433])
        run(sm, 1)
        self.assertEqual((sm.pc, sm.osr_count), (0, 0), "loaded, issues again next clock")
        xs = []
        for _ in range(4):
            run(sm, 2)
            xs.append(sm.x)
        self.assertEqual(xs, [0x11, 0x22, 0x33, 0x44], "reloaded in the clock it empties: no gap")


class Alu(unittest.TestCase):

    def op(self, mnem, d, s):
        sm = sm_of(f"{mnem} x, y" + HALT)
        sm.x, sm.y = d, s
        return run(sm, 1).x

    def test_operations(self):
        d, s = 0xF0F0, 0x1234
        expect = {"mov": s, "rev": 0x2C48, "and": d & s, "or": d | s, "xor": d ^ s,
                  "xnor": ~(d ^ s) & 0xFFFF, "add": (d + s) & 0xFFFF, "sub": (d - s) & 0xFFFF}
        for mnem, value in expect.items():
            self.assertEqual(self.op(mnem, d, s), value, mnem)
        self.assertEqual(self.op("sub", 1, 2), 0xFFFF, "no borrow")

    def test_isr_osr_counts(self):
        """Both counts 0: the ISR empty, the OSR full."""
        sm = sm_of("in null, 5\nmov isr, x\nmov osr, x\npush iffull noblock\npush noblock" + HALT)
        sm.x = 7
        run(sm, 3)
        self.assertEqual((sm.isr, sm.isr_count, sm.osr, sm.osr_count), (7, 0, 7, 0))
        run(sm, 2)
        self.assertEqual(list(sm.rx_fifo), [7], "IfCond: not full, not pushed; a plain PUSH sends it")

    def test_pins_pindirs_cond_null(self):
        sm = sm_of("mov pins, x\nmov pindirs, x\nmov y, pins\nmov cond, osr\nmov null, x" + HALT)
        sm.x, sm.osr, sm.gpio_in = 0x81A5, 0x0242, 0x903C
        run(sm, 5)
        self.assertEqual((sm.gpio_out, sm.pindirs, sm.y), (0x81A5, 0x81A5, 0x903C), "all 16 pins")
        self.assertEqual(sm.cond[2], 0x42, "slot from bits [9:8]")

    def test_status_source(self):
        sm = sm_of("mov x, status" + HALT)
        expected = sm.status_word()
        self.assertEqual(run(sm, 1).x, expected)

    def test_a_chain_of_operations(self):
        sm = run(sm_of("""
            set x, 12
            set y, 10
            and x, y        ; 8
            or y, x         ; 10
            sub y, x        ; 2
            not x           ; ~8
            mov isr, x
            add x, y        ; ~8 + 2
        end:
            jmp end
        """), 12)
        self.assertEqual((sm.y, sm.isr, sm.x), (2, 0xFFF7, 0xFFF9))

    def test_program_writes_a_condition(self):
        sm = sm_of("""
            pull block
            mov cond, osr        ; COND3 = gpio 5
            jmp cond3, high
            irq 1
        high:
            irq 0
        end:
            jmp end
        """)
        sm.gpio_in = 1 << 5
        sm.tx_fifo.append(0x0305)
        run(sm, 10)
        self.assertTrue(sm.irq_flags[0] and not sm.irq_flags[1])


class IrqFifo(unittest.TestCase):

    def test_irq_set_clear_wait(self):
        sm = run(sm_of("irq 3\nirq clear 3\nirq wait 5\nset x, 1" + HALT), 2)
        self.assertFalse(sm.irq_flags[3])
        run(sm, 3)
        self.assertTrue(sm.irq_flags[5] and sm.x == 0, "waits for the flag to be cleared")
        sm.irq_flags[5] = False
        run(sm, 2)
        self.assertEqual(sm.x, 1)

    def test_irq_peer(self):
        sm = run(sm_of("irq peer 2" + HALT), 1)
        self.assertEqual((sm.peer_irq_flags[2], sm.irq_flags[2]), (True, False))

    def test_push_pull_blocking(self):
        sm = sm_of("pull block\nset x, 1" + HALT)
        run(sm, 3)
        self.assertEqual(sm.x, 0)
        sm.tx_fifo.append(0xBEEF)
        run(sm, 2)
        self.assertEqual((sm.osr, sm.osr_count, sm.x), (0xBEEF, 0, 1))

    def test_nonblocking(self):
        sm = sm_of("pull noblock\npush noblock" + HALT)
        sm.x, sm.isr, sm.isr_count = 0x77, 0x55, 3
        sm.rx_fifo.extend([1, 2, 3, 4])
        run(sm, 2)
        self.assertEqual((sm.osr, sm.isr, sm.isr_count, list(sm.rx_fifo)), (0x77, 0, 0, [1, 2, 3, 4]),
                         "PULL copies X; PUSH drops but clears the ISR")

    def test_ifcond_thresholds(self):
        sm = sm_of(".push_thresh 8\npush iffull\nin null, 8\npush iffull" + HALT)
        run(sm, 1)
        self.assertEqual(len(sm.rx_fifo), 0)
        run(sm, 2)
        self.assertEqual(len(sm.rx_fifo), 1)


class CrcFeed(unittest.TestCase):

    def test_feeds_the_last_isr_bits_oldest_first(self):
        """A bit a clock: crc_feed 8 takes 8 clocks."""
        for right, isr in ((True, 0xA500), (False, 0x00A5)):
            sm = sm_of(".crc width=8 poly=0x31\npau crc_feed, 8" + HALT, shift_in_right=right)
            sm.isr = isr
            run(sm, 7)
            self.assertEqual((sm.pc, sm.stalled), (0, True))
            run(sm, 1)
            self.assertEqual((sm.pc, sm.stalled), (1, False))
            ref = 0
            bits = [0xA5 >> i & 1 for i in range(8)] if right else [0xA5 >> i & 1 for i in range(7, -1, -1)]
            for b in bits:
                fb = (ref >> 7 & 1) ^ b
                ref = (ref << 1) & 0xFF
                ref ^= 0x31 if fb else 0
            self.assertEqual(sm.crc >> 24, ref)


class CrcOfTheWire(unittest.TestCase):
    """The PAU CRC is fed with the data bits on the wire: a TX bit when it starts (if queued with
    CRC on), an RX bit when decoded (CRC on, PAU TX not driving)."""

    PAU = ".pau code=nrz half=256\n.crc width=8 poly=0x07\n"

    @staticmethod
    def crc8(bits):
        ref = 0
        for b in bits:
            fb = (ref >> 7 & 1) ^ b
            ref = (ref << 1) & 0xFF ^ (0x07 if fb else 0)
        return ref

    def test_tx_bits_feed_when_sent(self):
        sm = sm_of(self.PAU + "set pau_ctl, tx|crc\nout pins, 8" + HALT)
        sm.osr = 0xA5
        run(sm, 1)                                                   # set pau_ctl, tx|crc (tx_t = 512)
        self.assertEqual(sm.crc, 0)
        run(sm, 1)                                                   # out pins, 8; bit 0 starts at tx_t=512
        self.assertEqual((len(sm.tx_queue), sm.crc >> 24), (7, self.crc8([1])))
        run(sm, 14)                                                  # bits 1..7 start every 2 clocks
        self.assertEqual(sm.crc >> 24, self.crc8([0xA5 >> i & 1 for i in range(8)]))

    def test_append_after_the_data_bits(self):
        sm = sm_of(self.PAU + "set pau_ctl, tx|crc\nout pins, 8\npau crc_append" + HALT)
        sm.osr = 0xA5
        run(sm, 16)                                                  # bit 7 started in clock 16
        self.assertEqual((sm.pc, len(sm.tx_queue)), (2, 0), "crc_append stalled while bit 7 was in queue")
        run(sm, 1)                                                   # clock 17: crc_append succeeds
        ref = self.crc8([0xA5 >> i & 1 for i in range(8)])
        self.assertEqual((sm.pc, sm.crc >> 24), (3, ref))
        self.assertEqual(sm.tx_append, 8)
        sent = []
        while sm.tx_append or sm.tx_active:
            left = sm.tx_append
            run(sm, 1)
            if sm.tx_append < left:
                sent.append(sm.tx_bit)
        self.assertEqual(sent, [ref >> i & 1 for i in range(7, -1, -1)], "MSB first")
        self.assertEqual(sm.crc, 0, "shifted out: CRC reads 0 once sent")

    def test_the_flag_of_a_bit_is_taken_when_queued(self):
        sm = sm_of(self.PAU + "set pau_ctl, tx\nout pins, 8\nset pau_ctl, tx|crc" + HALT)
        sm.osr = 0xA5
        run(sm, 30)
        self.assertEqual((len(sm.tx_queue), sm.crc), (0, 0))

    def test_rx_does_not_feed_while_tx_drives(self):
        chip = chip_of("""
            .tick_a 0
            .pau code=nrz half=256
            .crc width=8 poly=0x07
                set pindirs, 1
                set pau_ctl, tx
                pull block
                out pins, 8
                set pau_ctl, rx|crc
            end:
                jmp end
        """)
        chip.tx_push(0, 0xA5)
        sm = chip.sms[0]
        for _ in range(40):
            chip.pin_in = chip.pins[0] & 1
            if sm.tx_drives:
                self.assertEqual(sm.crc, 0)
            chip.step()
        self.assertGreater(len(sm.rx_queue), 4, "RX decoded bits TX sent, without feeding CRC")


class Wait(unittest.TestCase):

    def test_level_and_until_t_timeout(self):
        sm = sm_of("""
            .unit 8
                time now + 4
                wait 1 gpio 0 until t
                jmp timeout, timed_out
                set x, 1
                jmp done
            timed_out:
                set x, 2
            done:
                jmp done
        """)
        run(sm, 4)
        self.assertEqual((sm.pc, sm.timeout_flag), (1, False), "clock 1..3: now < T")
        run(sm, 3)
        self.assertEqual((sm.timeout_flag, sm.x), (True, 2), "clock 4: timeout, clock 5: jmp, clock 6: set x")

    def test_condition_wins_on_tie_with_passed(self):
        sm = sm_of(".unit 8\ntime now + 2\nwait 1 gpio 0 until t\nset x, 1" + HALT)
        run(sm, 2)
        sm.gpio_in = 1
        run(sm, 2)
        self.assertEqual((sm.timeout_flag, sm.x), (False, 1))

    def test_wait_until_t_does_not_touch_timeout_flag(self):
        sm = sm_of(".unit 8\ntime now + 2\nwait until t\nset x, 1" + HALT)
        sm.timeout_flag = True
        run(sm, 4)
        self.assertEqual((sm.x, sm.timeout_flag), (1, True))

    def test_a_pin_changed(self):
        sm = sm_of("wait 1 status pins_changed\nset x, 1\njmp status pins_changed, 0\nset y, 1" + HALT)
        run(sm, 3)
        self.assertEqual(sm.x, 0)
        sm.gpio_in = 1 << 12
        run(sm, 4)
        self.assertEqual((sm.x, sm.y), (1, 1))

    def test_polarity_on_an_inverted_condition(self):
        sm = sm_of(".cond1 !gpio 2\njmp cond1, 3\nwait 1 gpio 2\nset x, 1" + HALT)
        sm.gpio_in = 1 << 2
        run(sm, 3)
        self.assertEqual(sm.x, 1)


class Set(unittest.TestCase):

    def test_pins_pindirs_window_and_8bit_xy(self):
        sm = run(sm_of("set pins, 0x7F\nset pindirs, 0x55\nset x, 255\nset y, 170" + HALT,
                       set_base=4, set_count=7), 4)
        self.assertEqual((sm.gpio_out, sm.pindirs, sm.x, sm.y), (0x7F0, 0x550, 255, 170))


class TimedWrites(unittest.TestCase):

    def test_on_time_timed_output_exact_instant(self):
        """Timed output changes at exact T (including sub-clock ticks), not early at `now`."""
        chip = chip_of("""
            .timed_out 0
            .set_pins 0 1
            .unit 4
                set pindirs, 1
                time now + 60      ; T = now + 960 (3.75 clocks -> 2.75 clocks lead at set @t)
                set pins, 1 @t
            end:
                jmp end
        """)
        edges = []
        pin0_at_now = {}
        for _ in range(10):
            chip.step()
            pin0_at_now[chip.now] = chip.pins[0] & 1
            for inst, pin, val, oe in chip.edges_out:
                if pin == 0:
                    edges.append((inst, val, oe))
        sm = chip.sms[0]
        self.assertFalse(sm.late)
        # First edge is pindirs becoming 1 (val=0, oe=1); second is pin 0 rising at exact T
        self.assertEqual(edges[-1], (sm.T, 1, 1))
        # At the clock edge T & ~255, pin 0 was still 0 because T[7:0] > 0
        self.assertEqual(pin0_at_now[sm.T & ~255], 0)
        self.assertEqual(pin0_at_now[((sm.T & ~255) + 256) & 0xFFFFFFFF], 1)

    def test_plain_pin_and_pindirs_round_up_to_ceil_clk(self):
        """Non-timed PINS and all PINDIRS update at first rising clock edge >= T: s(T)."""
        chip = chip_of("""
            .timed_out 0
            .set_pins 0 2
            .unit 4
                set pindirs, 0b10  ; pin 1 output enabled (plain pin), pin 0 disabled
                time now + 80      ; fractional T (+1280 + ... wait: 80*16=1280, use 85 -> 1360)
                time + 5           ; T = now_prev + 1360 (offset 80, > 3 clocks ahead at both writes)
                set pins, 0b10 @t  ; plain pin 1
                set pindirs, 0b11 @t ; PINDIRS on timed pin 0 still rounds up
            end:
                jmp end
        """)
        edges = []
        for _ in range(12):
            chip.step()
            edges.extend(chip.edges_out)
        t_target = chip.sms[0].T
        expected = ceil_clk(t_target)
        self.assertFalse(chip.sms[0].late)
        self.assertIn((expected, 1, 1, 1), edges, "plain pin rounded up to s(T)")
        self.assertIn((expected, 0, 0, 1), edges, "PINDIRS rounded up to s(T)")

    def test_late_empty_queue_and_behind_entries(self):
        # Empty queue, T - now = 511 (< 512): late, applies at now + 256
        sm = sm_of(".set_pins 0 1\nset pindirs, 1\ntime now + 511\nset pins, 1 @t" + HALT)
        run(sm, 3)                                                   # set pins @t runs at now = 512 (T = 767)
        self.assertTrue(sm.late)
        self.assertEqual(sm.gpio_out & 1, 1, "applied at now + 256 immediately")

        # Exact 512 ahead IS on time
        sm = sm_of(".set_pins 0 1\n.unit 8\ntime now + 3\nset pins, 1 @t" + HALT)
        run(sm, 2)                                                   # clock 0: T=768; clock 1: now=256, T-now=512
        self.assertFalse(sm.late)
        self.assertEqual(len(sm.tw_queue), 1)

        # Late write behind an earlier queued entry applies strictly after the earlier entry's clock
        chip = chip_of("""
            .set_pins 0 2
            .unit 8
                set pindirs, 3
                time now + 6       ; 6 clocks ahead
                set pins, 1 @t     ; entry 0 (on time)
                time now + 1       ; < 2 clocks ahead -> late!
                set pins, 2 @t     ; entry 1 (queued behind entry 0)
            end:
                jmp end
        """)
        pin_edges = []
        for _ in range(12):
            chip.step()
            for inst, pin, val, oe in chip.edges_out:
                if pin in (0, 1) and val == 1:
                    pin_edges.append((inst, pin))
        self.assertTrue(chip.sms[0].late)
        t0 = next(t for t, p in pin_edges if p == 0)
        t1 = next(t for t, p in pin_edges if p == 1)
        self.assertEqual(t1, (t0 + 256) & 0xFFFFFFFF, "late entry applies strictly after preceding clock")

    def test_queue_full_stalls_without_consuming_osr(self):
        sm = sm_of("""
            .unit 8
                time now + 20
                out pins, 1 @t
                time + 2
                out pins, 1 @t
                time + 2
                out pins, 1 @t
                time + 2
                out pins, 1 @t     ; fills 4th slot
                time + 2
                out pins, 1 @t     ; must stall without consuming OSR bit 4
        """ + HALT)
        sm.osr, sm.osr_count = 0b10101, 0
        run(sm, 10)                                                  # stalled on 5th out
        self.assertEqual((len(sm.tw_queue), sm.stalled, sm.osr_count, sm.late), (4, True, 4, False))
        run(sm, 20)                                                  # drains and completes 5th out
        self.assertEqual((sm.osr_count, sm.late), (5, False))

    def test_same_clock_writes_coalesce_and_conflict(self):
        # Two writes to same pin at exact same T -> coalesce, later wins, not late
        chip = chip_of("""
            .timed_out 0
            .set_pins 0 2
            .unit 4
                set pindirs, 3
                time now + 85      ; T = now + 1360 (> 3 clocks ahead for both writes)
                set pins, 0b01 @t
                set pins, 0b10 @t  ; same T: pin 0 -> 0 (overwrites 1), pin 1 -> 1
            end:
                jmp end
        """)
        for _ in range(12):
            chip.step()
        self.assertFalse(chip.sms[0].late)
        self.assertEqual(chip.pins[0] & 3, 0b10)

        # Two writes to SAME timed output at DIFFERENT instants in same clock -> second sets late, next clock
        chip = chip_of("""
            .timed_out 0
            .set_pins 0 1
            .unit 4
                set pindirs, 1
                time now + 100     ; 1600 ticks = 6.25 clocks (offset 64)
                set pins, 1 @t
                time + 4           ; +64 ticks (offset 128, same clock!)
                set pins, 0 @t
            end:
                jmp end
        """)
        pin0_edges = []
        for _ in range(15):
            chip.step()
            for inst, pin, val, oe in chip.edges_out:
                if pin == 0 and oe == 1:
                    pin0_edges.append((inst, val))
        self.assertTrue(chip.sms[0].late)
        # First rising edge at exact T1, falling edge pushed to next rising clock edge
        t1 = next(t for t, v in pin0_edges if v == 1)
        t2 = next(t for t, v in pin0_edges if t > t1 and v == 0)
        self.assertEqual(t1 & 0xFF, 64)
        self.assertEqual(t2, ((t1 & ~255) + 256) & 0xFFFFFFFF)

    def test_untimed_write_waits_for_empty_queue_and_flush(self):
        # Untimed write waits until timed write has launched
        sm = sm_of(".set_pins 0 1\n.unit 8\ntime now + 5\nset pins, 1 @t\nset pins, 0" + HALT)
        run(sm, 3)                                                   # stalled on untimed set pins, 0
        self.assertEqual((sm.pc, sm.stalled), (2, True))
        run(sm, 6)
        self.assertEqual((sm.stalled, sm.gpio_out & 1), (False, 0))

        # FLUSH writes drops queued entries without clearing sticky late
        sm = sm_of("""
            .set_pins 0 1
            .unit 8
                time now + 1
                set pins, 0 @t     ; sets late=1
                time now + 10
                set pins, 1 @t     ; queued
                flush writes
        """ + HALT)
        run(sm, 6)
        self.assertEqual((len(sm.tw_queue), sm.late, sm.gpio_out & 1), (0, True, 0))

    def test_at_t_plus_cadence_timed_and_plain(self):
        """`out pins, 1 @t+` places edges exactly S << U apart on a timed output and rounded up
        on a plain pin; `set ... @t+` (including late) advances T and clears passed."""
        # Alternating 6-bit stream on timed output pin 0: step = 50 << 4 = 800 ticks (3.125 clocks)
        chip = chip_of("""
            .timed_out 0
            .out_pins 0
            .set_pins 0 1
            .unit 4
                set pindirs, 1
                time step 50
                set y, 5
                time now + 60      ; T0 = now + 960 (3.75 clocks -> 2.75 clocks lead at bit 0)
            bit:
                out pins, 1 @t+
                jmp y--, bit
            end:
                jmp end
        """)
        chip.sms[0].osr, chip.sms[0].osr_count = 0b010101, 0
        edges = []
        t0 = None
        for _ in range(35):
            chip.step()
            if t0 is None and chip.sms[0].pc == 4:
                t0 = chip.sms[0].T
            for inst, pin, val, oe in chip.edges_out:
                if pin == 0 and oe == 1:
                    edges.append((inst, val))
        sm = chip.sms[0]
        self.assertFalse(sm.late)
        self.assertEqual(sm.T, (t0 + 6 * 800) & 0xFFFFFFFF)
        # First edge is pindirs 0->1 (val=0); subsequent 6 edges are bit 0..5 alternating 1,0,1,0,1,0
        bit_edges = edges[1:]
        self.assertEqual(bit_edges, [((t0 + k * 800) & 0xFFFFFFFF, (k + 1) & 1) for k in range(6)])

        # Same stream on plain pin 1 (not in .timed_out): every edge rounded up to ceil_clk(T0 + k*800)
        chip = chip_of("""
            .out_pins 1
            .set_pins 1 1
            .unit 4
                set pindirs, 1
                time step 50
                set y, 5
                time now + 60
            bit:
                out pins, 1 @t+
                jmp y--, bit
            end:
                jmp end
        """)
        chip.sms[0].osr, chip.sms[0].osr_count = 0b010101, 0
        edges = []
        t0 = None
        for _ in range(35):
            chip.step()
            if t0 is None and chip.sms[0].pc == 4:
                t0 = chip.sms[0].T
            for inst, pin, val, oe in chip.edges_out:
                if pin == 1 and oe == 1:
                    edges.append((inst, val))
        self.assertFalse(chip.sms[0].late)
        self.assertEqual(edges[1:], [(ceil_clk(t0 + k * 800), (k + 1) & 1) for k in range(6)])

        # set pins/pindirs/pau_ctl @t+ and late @t+ write advance T and clear passed
        sm = sm_of("""
            .unit 4
            .set_pins 0 1
                time step 40       ; 640 ticks
                time now + 10      ; 160 ticks (< 512 -> late)
                set pins, 1 @t+    ; late write, still advances T by 640 and clears passed
                set pindirs, 1 @t+ ; T = 800 -> on time at now=512? wait: now=512, 800-512=288 < 512
                set pau_ctl, 0 @t+
        """ + HALT)
        run(sm, 2)                                                   # T = 160 + 256 = 416
        t_start = sm.T
        run(sm, 1)                                                   # set pins @t+
        self.assertEqual((sm.late, sm.T, sm.passed), (True, (t_start + 640) & 0xFFFFFFFF, False))
        run(sm, 1)                                                   # set pindirs @t+
        self.assertEqual((sm.T, sm.passed), ((t_start + 1280) & 0xFFFFFFFF, False))
        run(sm, 1)                                                   # set pau_ctl @t+
        self.assertEqual((sm.T, sm.passed), ((t_start + 1920) & 0xFFFFFFFF, False))

    def test_at_t_plus_stall_does_not_advance_t_twice(self):
        """Queue-full and autopull stalls do not advance T until the write actually issues."""
        # Queue-full stall: 6 writes back-to-back into 4-entry queue with step = 512 (2 clocks)
        sm = sm_of("""
            .timed_out 0
            .out_pins 0
            .set_pins 0 1
            .unit 8
                set pindirs, 1
                time step 2
                time now + 10      ; T0 = 512 + 2560 = 3072
                out pins, 1 @t+
                out pins, 1 @t+
                out pins, 1 @t+
                out pins, 1 @t+    ; fills 4th slot
                out pins, 1 @t+    ; stalls until queue frees a slot
                out pins, 1 @t+
        """ + HALT)
        sm.osr, sm.osr_count = 0b010101, 0
        run(sm, 8)                                                   # stalled on 5th out
        self.assertEqual((sm.stalled, len(sm.tw_queue), sm.osr_count, sm.T),
                         (True, 4, 4, 3072 + 4 * 512))
        run(sm, 3)                                                   # still stalled: T must not change
        self.assertEqual((sm.stalled, sm.T), (True, 3072 + 4 * 512))
        edges = []
        for _ in range(25):
            sm.step()
            edges.extend((t, v) for t, p, v, oe in sm.edges_out if p == 0 and oe == 1)
        self.assertEqual((sm.late, sm.osr_count, sm.T), (False, 6, 3072 + 6 * 512))
        self.assertEqual(edges, [(3072 + k * 512, (k + 1) & 1) for k in range(6)])

        # Autopull stall on out pins, 1 auto @t+
        sm = sm_of(".unit 8\ntime step 3\ntime now + 20\nout pins, 1 auto @t+" + HALT)
        run(sm, 5)                                                   # stalled waiting for TX FIFO
        t_before = sm.T
        self.assertEqual((sm.stalled, t_before), (True, 256 + 20 * 256))
        run(sm, 3)
        self.assertEqual((sm.stalled, sm.T), (True, t_before))
        sm.tx_fifo.append(1)
        run(sm, 2)                                                   # clock 1 loads OSR, clock 2 issues
        self.assertEqual((sm.stalled, sm.late, sm.T), (False, False, t_before + 3 * 256))


class SamplingAtT(unittest.TestCase):

    def test_sample_at_s_of_t_on_time_and_late(self):
        """IN PINS @t samples the pin level as it was at s(T) (delivered via 2-FF sync at s(T)+512)."""
        chip = chip_of("""
            .in_pins 0
            .unit 4
                time now + 70      ; T = now + 1120 -> s(T) = now + 1280 (5 clocks ahead)
                in pins, 1 @t
            end:
                jmp end
        """)
        # Wait until time now + 70 has executed (1 clock)
        chip.step()
        t_sample = ceil_clk(chip.sms[0].T)
        # Pulse pin 0 HIGH exclusively at clock edge t_sample
        while chip.now < t_sample + 1024:
            chip.pin_in = 1 if chip.now == t_sample else 0
            chip.step()
        sm = chip.sms[0]
        self.assertFalse(sm.late)
        self.assertEqual((sm.isr >> 15, sm.isr_count), (1, 1), "captured the single-clock pulse at s(T)")

    def test_late_when_past_target_or_autopush_stalls(self):
        sm = sm_of("in pins, 1 @t" + HALT)
        sm.now = 10000                                               # T=0, passed=1, now >> target=512
        sm.gpio_in = 1
        run(sm, 1)
        self.assertEqual((sm.late, sm.isr >> 15), (True, 1))

        # Autopush with full RX FIFO delays past target -> sets late
        sm = sm_of(".push_thresh 1\n.unit 8\ntime now + 1\nin pins, 1 auto @t" + HALT)
        sm.rx_fifo.extend([1, 2, 3, 4])
        run(sm, 6)                                                   # stalled past target
        self.assertEqual((sm.pc, sm.stalled), (1, True))
        sm.rx_fifo.popleft()
        sm.gpio_in = 1
        run(sm, 1)
        self.assertTrue(sm.late)
        self.assertEqual(sm.rx_fifo[-1], 0x8000)

    def test_in_at_t_plus_cadence_and_stall(self):
        """`in pins, 1 @t+` samples on a cadence without advancing T while waiting or stalled."""
        chip = chip_of("""
            .in_pins 0
            .shift_in left
            .unit 4
                time step 50       ; 800 ticks (3.125 clocks)
                time now + 70      ; T0 = now + 1120
                set y, 3
            sample:
                in pins, 1 @t+
                jmp y--, sample
            end:
                jmp end
        """)
        chip.step(2)                                                 # time step, time now + 70
        t0 = chip.sms[0].T
        pattern = [1, 0, 1, 1]
        sample_clks = {ceil_clk(t0 + k * 800): pattern[k] for k in range(4)}
        while chip.now <= max(sample_clks) + 1024:
            chip.pin_in = sample_clks.get(chip.now, 0)
            chip.step()
        sm = chip.sms[0]
        self.assertFalse(sm.late)
        self.assertEqual((sm.isr, sm.isr_count, sm.T),
                         (0b1011, 4, (t0 + 4 * 800) & 0xFFFFFFFF))

        # Autopush stall with full RX FIFO must not advance T until the sample is taken
        sm = sm_of(".push_thresh 1\n.unit 8\ntime step 5\ntime now + 1\nin pins, 1 auto @t+" + HALT)
        sm.rx_fifo.extend([1, 2, 3, 4])
        run(sm, 5)
        t_before = sm.T
        self.assertTrue(sm.stalled)
        run(sm, 3)
        self.assertEqual((sm.stalled, sm.T), (True, t_before))
        sm.rx_fifo.popleft()
        sm.gpio_in = 1
        run(sm, 1)
        self.assertEqual((sm.stalled, sm.late, sm.T, sm.passed),
                         (False, True, (t_before + 5 * 256) & 0xFFFFFFFF, False))


class Events(unittest.TestCase):

    def test_latency_both_halves_and_boundaries(self):
        """An edge in (256n, 256n+128] (with d >= TAP) is visible at clock n+2;
        an edge in (256n+128, 256n+256] (with d >= TAP) is visible at clock n+3;
        an edge with d < TAP defers to the next half."""
        cases = [
            # (edge_instant_offset_from_clk_base, expected_delivery_clocks_after_base)
            (0, 2),          # d=0 before clk0 -> deferred to high half of clk0 -> delivered clk2
            (1, 2),          # high half of clk0 (d=127 >= TAP) -> clk2
            (64, 2),         # middle of high half -> clk2
            (127, 2),        # d=1 >= TAP before falling edge -> clk2
            (127.5, 3),      # d=0.5 < TAP before falling edge -> deferred to low half -> clk3!
            (128, 3),        # exact falling edge (d=0 < TAP) -> deferred to low half -> clk3!
            (129, 3),        # low half (d=127 >= TAP) -> clk3
            (200, 3),        # middle of low half -> clk3
            (255, 3),        # d=1 >= TAP before rising edge -> clk3
            (255.5, 3),      # d=0.5 < TAP before rising edge -> deferred to high half of clk1 -> clk3!
        ]
        for off, exp_clks in cases:
            with self.subTest(offset=off):
                chip = chip_of(".tick_a 0\nwait event a\nend: jmp end")
                chip.step(2)
                base_now = chip.now
                e = base_now + off
                delivered_at = None
                for k in range(6):
                    # At iteration k, chip.now == base_now + k*256; edges_in takes (now - 256, now]
                    if off == 0 and k == 0:
                        chip.pin_in = 1                              # no edges_in -> assumed at base_now
                    elif k == 1 and 0 < off <= 256:
                        chip.pin_in = 1
                        chip.edges_in.append((e, 0, 1))
                    chip.step()
                    if chip.sms[0].pc == 1 and delivered_at is None:
                        delivered_at = k
                self.assertEqual(delivered_at, exp_clks, f"offset={off}")
                self.assertLessEqual(abs(sdiff(chip.sms[0].E, round(e))), 1)

    def test_two_edges_in_one_half_not_seen_three_sees_newest(self):
        chip = chip_of(".tick_a 0\nend: jmp end")
        chip.step(2)
        base = chip.now
        # Two edges in high half of base (0 -> 1 -> 0): even count -> not seen
        chip.pin_in = 0
        chip.edges_in.extend([(base + 20, 0, 1), (base + 60, 0, 0)])
        chip.step(4)
        self.assertEqual(len(chip.sms[0].ev_a), 0)
        # Three edges in next high half (0 -> 1 -> 0 -> 1): odd count -> newest (base2 + 90, lvl=1)
        base2 = chip.now
        chip.step()
        chip.pin_in = 1
        chip.edges_in.extend([(base2 + 20, 0, 1), (base2 + 50, 0, 0), (base2 + 90, 0, 1)])
        chip.step(4)
        self.assertEqual(len(chip.sms[0].ev_a), 1)
        ev_t, ev_lvl = chip.sms[0].ev_a[0]
        self.assertEqual(ev_lvl, 1)
        self.assertLessEqual(abs(sdiff(ev_t, base2 + 90)), 1)

    def test_overrun_and_flush(self):
        chip = chip_of(".tick_a 0\nend: jmp end")
        chip.step(2)
        # Feed 5 edges across 5 clocks without popping
        for k in range(5):
            chip.pin_in = (k + 1) & 1
            chip.step()
        chip.step(4)
        sm = chip.sms[0]
        self.assertEqual(len(sm.ev_a), 4)
        self.assertTrue(sm.overrun)
        self.assertEqual(sm._sm_status(12), 1)
        self.assertEqual(chip.reg_read(0, STATUS) >> 7 & 1, 1)

    def test_wait_event_any_after_until_and_conditions(self):
        # any: earliest wins, A wins on tie; event_level & event_b conditions
        sm = sm_of("""
                wait event any
                jmp status event_b, is_b
                set x, 1
                jmp next
            is_b:
                set x, 2
            next:
                wait event any
                jmp status event_level, high
                set y, 1
                jmp done
            high:
                set y, 2
            done:
                jmp done
        """)
        sm.ev_a.append((1000, 1))
        sm.ev_b.append((900, 0))                                     # B is earlier -> popped first
        run(sm, 6)
        self.assertEqual((sm.x, sm.y, sm.E, sm.event_level, sm.event_channel), (2, 2, 1000, 1, 0))

        # Tie goes to A
        sm = sm_of("wait event any" + HALT)
        sm.ev_a.append((500, 1))
        sm.ev_b.append((500, 0))
        run(sm, 1)
        self.assertEqual((sm.E, sm.event_level, sm.event_channel), (500, 1, 0))

        # after t discards one stale head (<= T) per clock, stalling whenever a head drops
        sm = sm_of("time now + 500\nwait event a after t" + HALT)
        sm.ev_a.extend([(100, 1), (500, 0), (501, 1)])
        run(sm, 3)                                                   # time + 2 drop clocks (100, 500)
        self.assertEqual((sm.pc, sm.stalled, len(sm.ev_a)), (1, True, 1))
        run(sm, 1)                                                   # takes (501, 1)
        self.assertEqual((sm.pc, sm.stalled, sm.E, sm.event_level, len(sm.ev_a)), (2, False, 501, 1, 0))

        # any + after t: B's stale head hides an earlier fresh B event while A's head is fresh ->
        # clock 1 drops B's stale head and stalls (does not take A); clock 2 takes B's earlier event
        sm = sm_of("time now + 500\nwait event any after t" + HALT)
        sm.ev_a.append((600, 1))
        sm.ev_b.extend([(400, 0), (550, 1)])
        run(sm, 2)                                                   # time + drop B's stale head (400)
        self.assertEqual((sm.pc, sm.stalled, list(sm.ev_a), list(sm.ev_b)), (1, True, [(600, 1)], [(550, 1)]))
        run(sm, 1)                                                   # takes B's earlier fresh event (550)
        self.assertEqual((sm.pc, sm.stalled, sm.E, sm.event_level, sm.event_channel,
                          list(sm.ev_a), list(sm.ev_b)),
                         (2, False, 550, 1, 1, [(600, 1)], []))

        # any + after t: both stale heads drop in one clock
        sm = sm_of("time now + 500\nwait event any after t" + HALT)
        sm.ev_a.extend([(450, 0), (600, 1)])
        sm.ev_b.extend([(400, 1), (550, 0)])
        run(sm, 2)                                                   # time + drop both heads in 1 clock
        self.assertEqual((sm.pc, sm.stalled, list(sm.ev_a), list(sm.ev_b)), (1, True, [(600, 1)], [(550, 0)]))
        run(sm, 1)
        self.assertEqual((sm.pc, sm.stalled, sm.E, sm.event_level, sm.event_channel), (2, False, 550, 0, 1))

        # until t timeout leaves E/level/channel unchanged
        sm = sm_of(".unit 8\ntime now + 2\nwait event a until t" + HALT)
        sm.E, sm.event_level, sm.event_channel = 777, 1, 1
        run(sm, 4)
        self.assertEqual((sm.timeout_flag, sm.E, sm.event_level, sm.event_channel), (True, 777, 1, 1))

        # Flush a / b
        sm = sm_of("flush a, b" + HALT)
        sm.ev_a.append((1, 1))
        sm.ev_b.append((2, 0))
        sm.overrun = True
        run(sm, 1)
        self.assertEqual((len(sm.ev_a), len(sm.ev_b), sm.overrun), (0, 0, True))

    def test_calibration_error_within_one_tick(self):
        """Calibration error <= 1 tick over random sub-tick instants with TAP_TYP and after REF
        windows elapse (including a shifted process corner tap)."""
        rnd = seeded(42)
        for tap, warmup in ((TAP_TYP, 0), (TAP_TYP, 300), (TAP_TYP * 1.15, 300)):
            with self.subTest(tap=round(tap, 4), warmup=warmup):
                chip = Chip(2, tap=tap)
                Host(chip).load(0, assemble(".tick_a 0\nend: jmp end"))
                chip.reg_write(0, CTRL, 1)
                chip.step(warmup)
                lvl = 0
                for _ in range(40):
                    chip.step()
                    base = chip.now
                    chip.step()
                    off = rnd.uniform(1.5, 254.5)
                    lvl ^= 1
                    chip.pin_in = lvl
                    chip.edges_in.append((base + off, 0, lvl))
                    chip.step(4)
                    self.assertEqual(len(chip.sms[0].ev_a), 1)
                    got_t, got_lvl = chip.sms[0].ev_a.popleft()
                    self.assertEqual(got_lvl, lvl)
                    err = abs(sdiff(got_t, round(base + off)))
                    self.assertLessEqual(err, 1, f"tap={tap} off={off} got={got_t} exp={base + off}")

    def test_raw_mode_codes(self):
        """TICK_CFG[0] = 1 stores {23'b0, bank, k[7:0]} with k = floor(d / TAP) - 1."""
        chip = chip_of(".tick_a 0\nend: jmp end")
        chip.reg_write(0, TICK_CFG, 1)
        chip.step(2)
        base = chip.now
        chip.step()
        # High half (bank 1, close = base + 128): d = 40.0
        # Low half  (bank 0, close = base + 256): d = 75.0
        chip.pin_in = 0
        chip.edges_in.extend([(base + 128 - 40.0, 0, 1), (base + 256 - 75.0, 0, 0)])
        chip.step(4)
        k1 = math.floor(40.0 / TAP_TYP) - 1
        k0 = math.floor(75.0 / TAP_TYP) - 1
        self.assertEqual(list(chip.sms[0].ev_a), [((1 << 8) | k1, 1), ((0 << 8) | k0, 0)])


class Reserved(unittest.TestCase):

    def test_reserved_encodings_are_nops(self):
        words = [
            0x0100,                      # JMP non-zero [9:8]
            0x0405,                      # JMP cond=001
            0x3C00,                      # TIME op=111, I=0, src=PINS (reserved)
            0x2000,                      # TIME op=0, I=0, src=PINS (reserved)
            0x3900,                      # TIME measure ref=10 (reserved)
            0x4801,                      # IN pins, 1 with +=1, @t=0
            0x5041,                      # IN X @t (@t invalid on X)
            0x5841,                      # IN X @t+
            0x6801,                      # OUT pins, 1 with +=1, @t=0
            0x7041,                      # OUT X @t (@t invalid on X)
            0x7841,                      # OUT X @t+
            0x8100,                      # ALU non-zero [9:8]
            0xAC00,                      # WAIT kind=11
            0xB480,                      # WAIT event with U=1 and After=1
            0xA700,                      # WAIT event ch=11
            0xC0C1,                      # CTRL PAU crc_reset with count != 0
            0xC041,                      # CTRL FIFO non-zero [2:0]
            0xC090,                      # CTRL FLUSH non-zero [5:3]
            0xF201,                      # SET X @t
            0xFA01,                      # SET X @t+
            0xE800,                      # SET +=1, @t=0
            0xE500,                      # SET dest=5
        ]
        for word in words:
            with self.subTest(word=hex(word)):
                sm = sm_of(f".word {word:#x}" + HALT)
                sm.x, sm.isr, sm.osr, sm.T, sm.S = 1, 2, 3, 100, 7
                run(sm, 1)
                self.assertEqual((sm.pc, sm.x, sm.isr, sm.osr, sm.T, sm.S, sm.stalled),
                                 (1, 1, 2, 3, 100, 7, False))
                self.assertEqual((list(sm.rx_fifo), any(sm.irq_flags)), ([], False))


class Reset(unittest.TestCase):

    def test_reset_state(self):
        sm = StateMachine(assemble(".unit 3\n.pau half=640\nnop"))
        sm.T, sm.S, sm.E, sm.passed, sm.late, sm.overrun = 123, 789, 456, False, True, True
        sm.now = 4096
        sm.reset()
        self.assertEqual((sm.pc, sm.isr_count, sm.osr_count, sm.T, sm.S, sm.E, sm.H),
                         (0, 0, 16, 0, 0, 0, 640))
        self.assertEqual((sm.passed, sm.late, sm.overrun, sm.now), (True, False, False, 4096))
        self.assertEqual((sm.cond, sm.pau_ctl, sm.unit), ([0x60, 0x61, 0x00, 0xE4], 0, 3))


if __name__ == "__main__":
    unittest.main()
