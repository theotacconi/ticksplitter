#!/usr/bin/env python3
"""Chip model (sim/model/chip.py): host interface of HOST.md and multi-SM rules of ISA.md
(Ticksplitter ISA v1).

    python3 test/model/test_chip.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test" / "shared"))
from asm import assemble                                             # noqa: E402
from chip import (                                                   # noqa: E402
    COND_CFG01, COND_CFG23, CRC_HI, CTRL, E_HI, E_LO, FIFO_LEVEL, FIFO_SPLIT,
    GPIO, ID, IRQ, IRQ_MASK, IRQ_SUM, NOW_HI, NOW_LO, OP_IMEM_RD, OP_IMEM_WR,
    LEAD, MISC, OP_REG_RD, OP_RX_POP, QMAX, OP_TX_PUSH, OUT_TIMED, PADS_BIDIR, PADS_IN, PADS_OUT,
    PAU_CFG, PAU_CODE, PAU_HALF_HI, PAU_HALF_LO, PC, PIN_INV, PIN_MASK, PINS, PINS_IN,
    PINS_OE, REF_FALL, REF_RISE, SHARE, SM_STATUS, STATUS, T_HI, T_LO, TICK_CFG,
    TICK_PINS, UNIT, WRAP, X, Chip, TAP_TYP, header, placer_factor, placer_sel,
)
from host import Host                                                # noqa: E402
from seeds import seeded                                             # noqa: E402


def load(chip, n, program, **cfg):
    Host(chip, deal=False).load(n, program, **cfg)              # the tests set SHARE


def two_contexts(chip):
    """SM 0 issues in slots 0 and 2 with the PAU, line 0 and placer 0; SM 1 in slots 1 and 3
    with line 1 and placer 1, its channel A and timed output 0 (HOST.md, SHARE)."""
    chip.reg_write(0, SHARE, 0x0B5)
    chip.reg_write(1, SHARE, 0x14A)


class HostInterface(unittest.TestCase):

    def test_reset_values_and_id(self):
        chip = Chip(2)
        regs = chip.spi(header(OP_REG_RD, 1, WRAP), [0] * 6)[1:]
        self.assertEqual(regs, [0xFF00, 0, 0x5000, 0xFFFF, 0x0003, 0])   # WRAP, rsv, PINBASE, PIN_MASK, MISC, rsv
        self.assertEqual(chip.reg_read(0, STATUS), 0x0005)
        self.assertEqual(chip.reg_read(0, COND_CFG01), 0x6160)
        self.assertEqual(chip.reg_read(0, COND_CFG23), 0xE400)
        self.assertEqual(chip.reg_read(0, PAU_CODE), 0x00FA)
        self.assertEqual(chip.reg_read(0, PAU_CFG), 0x0000)
        self.assertEqual(chip.reg_read(0, PAU_HALF_LO), 0x0100)
        self.assertEqual(chip.reg_read(0, PAU_HALF_HI), 0x0000)
        self.assertEqual(chip.reg_read(0, UNIT), 0x0000)
        self.assertEqual(chip.reg_read(0, TICK_PINS), 0x0000)
        self.assertEqual(chip.reg_read(0, OUT_TIMED), 0x0000)
        self.assertEqual(chip.reg_read(0, TICK_CFG), 0xC080)          # gain 770
        self.assertEqual(chip.reg_read(0, REF_RISE), 0x9100)
        self.assertEqual(chip.reg_read(0, REF_FALL), 0x9100)
        self.assertEqual(chip.reg_read(0, PIN_INV), 0x0000)
        self.assertEqual(chip.reg_read(0, ID), 0x1254)

    def test_new_v1_registers_and_now_snapshot(self):
        chip = Chip(2)
        # UNIT, TICK_PINS, OUT_TIMED, PAU_HALF_LO/HI, TICK_CFG masking
        chip.reg_write(0, UNIT, 0xFFFF)
        chip.reg_write(0, TICK_PINS, 0xFFFF)
        chip.reg_write(0, OUT_TIMED, 0xFFFF)
        chip.reg_write(0, PAU_HALF_LO, 0x1234)
        chip.reg_write(0, PAU_HALF_HI, 0x5678)
        chip.reg_write(0, PAU_CFG, 0xFFFF)
        chip.reg_write(0, TICK_CFG, 0xFFFF)
        self.assertEqual(chip.reg_read(0, UNIT), 0x000F)
        self.assertEqual(chip.reg_read(0, TICK_PINS), 0x1F1F)
        self.assertEqual(chip.reg_read(0, OUT_TIMED), 0x1F1F)
        self.assertEqual((chip.reg_read(0, PAU_HALF_LO), chip.reg_read(0, PAU_HALF_HI)), (0x1234, 0x5678))
        self.assertEqual(chip.sms[0].H, 0x56781234)
        self.assertEqual(chip.reg_read(0, PAU_CFG), 0x0003)
        self.assertEqual(chip.reg_read(0, TICK_CFG), 0xFFC1)

        # T_LO / T_HI: RW* while stopped, clears passed; ignored while running
        self.assertTrue(chip.sms[0].passed)
        chip.reg_write(0, T_LO, 0xABCD)
        chip.reg_write(0, T_HI, 0x0012)
        self.assertEqual((chip.sms[0].T, chip.sms[0].passed), (0x0012ABCD, False))
        self.assertEqual((chip.reg_read(0, T_LO), chip.reg_read(0, T_HI)), (0xABCD, 0x0012))
        chip.reg_write(0, CTRL, 1)
        chip.reg_write(0, T_LO, 0x0000)
        self.assertEqual(chip.sms[0].T, 0x0012ABCD, "running: T_LO write ignored")

        # E_LO / E_HI read-only
        chip.sms[0].E = 0xCAFEBABE
        chip.reg_write(0, E_LO, 0)
        self.assertEqual((chip.reg_read(0, E_LO), chip.reg_read(0, E_HI)), (0xBABE, 0xCAFE))

        # NOW_LO / NOW_HI atomic snapshot across 16-bit boundary
        chip = Chip(2)
        chip.step(255)                                               # now = 0x0000FF00
        lo, hi = chip.spi(header(OP_REG_RD, 0, NOW_LO), [0, 0])[1:]
        # During the header (96 clocks), now crossed 0x00010000; reading NOW_LO snapshots NOW_HI
        self.assertEqual(lo & 0xFF, 0)
        chip.now = 0x0001FF00
        lo = chip.reg_read(0, NOW_LO)
        chip.step(2)                                                 # now rolls over to 0x00020100
        hi = chip.reg_read(0, NOW_HI)
        self.assertEqual((lo, hi), (0xFF00, 0x0001), "NOW_HI came from NOW_LO snapshot")

    def test_ref_windows_update_ref_rise_fall(self):
        chip = Chip(2, tap=TAP_TYP * 1.1)                            # different tap -> REF != 0x9100
        self.assertEqual((chip.ref_rise, chip.ref_fall), (0x9100, 0x9100))
        chip.step(255)
        self.assertEqual(chip.reg_read(0, REF_RISE), 0x9100, "not yet at window end")
        chip.step(1)                                                 # clock 255 (now=0xFF00) completes
        expected = (int(128.0 / (TAP_TYP * 1.1)) - 1) * 256
        self.assertEqual((chip.ref_rise, chip.ref_fall), (expected, expected))
        self.assertEqual((chip.reg_read(0, REF_RISE), chip.reg_read(0, REF_FALL)), (expected, expected))

    def test_placer_factor_follows_ref_and_gain(self):
        """G of the window's REF and of the gain during its last clock, in use with the factors
        R (from 32 clocks after the window); the select's fine part is (4 i + 2) / 5."""
        chip = Chip(2, tap=TAP_TYP * 1.1)
        self.assertEqual(chip.placer_g, placer_factor(0x9100, 0x9100, 770))
        self.assertEqual(chip.placer_g, 3525)
        chip.step(255)
        chip.reg_write(0, TICK_CFG, 600 << 6)                        # before its last clock
        chip.step(1)
        ref = (int(128.0 / (TAP_TYP * 1.1)) - 1) * 256
        chip.step(31)
        self.assertEqual(chip.placer_g, 3525, "not yet in use")
        r_rise = chip._r_rise
        chip.step(1)
        self.assertEqual(chip.placer_g, ((2 * ref + 768) * 600 + 8192) >> 14)
        self.assertNotEqual(chip._r_rise, r_rise, "with the factors")
        self.assertEqual([placer_sel(f, 2048) & 15 for f in range(16)],
                         [0, 1, 2, 2, 3, 4, 5, 6, 6, 7, 8, 9, 10, 10, 11, 12])
        self.assertEqual(placer_sel(255, 8191), 511 & ~15 | 12)
        self.assertEqual(placer_sel(0, 8191), 0)

    def test_status_late_and_overrun_bits(self):
        chip = Chip(2)
        load(chip, 0, assemble(".tick_a 0\ntime now + 10\nset pins, 1 @t\nend: jmp end"))
        chip.reg_write(0, CTRL, 1)
        chip.step(3)
        self.assertEqual(chip.reg_read(0, STATUS) >> 6 & 3, 0b01, "late set, overrun clear")
        for k in range(5):
            chip.pin_in = (k + 1) & 1
            chip.step()
        chip.step(4)
        self.assertEqual(chip.reg_read(0, STATUS) >> 6 & 3, 0b11, "late and overrun set")
        chip.reg_write(0, CTRL, 1 << 4)                              # RESET clears both
        self.assertEqual(chip.reg_read(0, STATUS) >> 6 & 3, 0b00)

    def test_burst_imem_and_fifos(self):
        chip = Chip(2)
        prog = assemble("pull block\nmov isr, osr\npush block")
        chip.spi(header(OP_IMEM_WR, 1), [0, *prog])
        self.assertEqual(chip.spi(header(OP_IMEM_RD, 1), [0] * 4)[2:], list(prog))
        chip.spi(header(OP_IMEM_WR, 1), [0x0128, 0x1234])            # address 40: its low 8 bits
        self.assertEqual(chip.spi(header(OP_IMEM_RD, 1), [39, 0, 0])[2:], [0, 0x1234])
        chip.reg_write(1, WRAP, 2 << 8)
        chip.reg_write(1, SHARE, 0xF)                                   # SM 1 takes every slot
        chip.spi(header(OP_TX_PUSH, 1), [0x1111, 0x2222, 0x3333, 0x4444, 0x5555])
        chip.reg_write(1, CTRL, 0b10)
        chip.step(40)
        self.assertEqual(chip.spi(header(OP_RX_POP, 1, 6), [0] * 6)[1:],
                         [0x1111, 0x2222, 0x3333, 0x4444, 0x5555, 0])
        chip.spi(header(OP_TX_PUSH, 1), [0x6666, 0x7777])
        chip.step(40)
        self.assertEqual(chip.spi(header(OP_RX_POP, 1, 1), [0] * 3)[1:], [0x6666, 0, 0])
        self.assertEqual(chip.spi(header(OP_RX_POP, 1, 1), [0])[1:], [0x7777])

    def test_header_miso_is_the_previous_transactions_sm(self):
        chip = Chip(2)
        chip.reg_write(0, CTRL, 0b10)
        self.assertEqual(chip.spi(header(OP_REG_RD, 1, PC), [0])[0] >> 5 & 1, 0, "SM 0's")
        self.assertEqual(chip.spi(header(OP_REG_RD, 0, PC), [0])[0] >> 5 & 1, 1, "SM 1's")

    def test_fifo_depth_through_the_sram(self):
        chip = Chip(2)
        load(chip, 0, assemble("loop:\npull block\nmov isr, osr\npush block\njmp loop"))
        accepted = []
        for w in range(135):
            accepted.append(chip.tx_push(0, w))
            chip.step(4)
        self.assertEqual(accepted, [True] * 133 + [False] * 2, "4 front + 128 SRAM + IN")
        self.assertEqual(chip.reg_read(0, FIFO_LEVEL), 133)
        chip.reg_write(0, CTRL, 1)
        out = []
        for _ in range(3000):
            chip.step()
            if (word := chip.sms[0].rx_read()) is not None:
                out.append(word)
        self.assertEqual(out, list(range(133)))

    @staticmethod
    def fill(chip) -> list[bool]:
        out = []
        for w in range(260):
            out.append(chip.tx_push(0, w))
            chip.step(4)
        return out

    def test_fifo_split(self):
        for n, tx, rx in ((1, 13, 253), (31, 253, 13), (0, 133, 133), (16, 133, 133)):
            chip = Chip(2)
            load(chip, 0, assemble(".y 1\n.wrap_target\nadd x, y\nmov isr, x\npush block\n.wrap"))
            chip.reg_write(0, FIFO_SPLIT, n | 0xFFE0)
            self.assertEqual(chip.reg_read(0, FIFO_SPLIT), n)
            self.assertEqual(self.fill(chip), [True] * 133 + [False] * 127, "on RESET only")
            chip.reg_write(0, CTRL, 1 << 4)
            chip.reg_write(0, X, 0)
            chip.reg_write(0, 0x13, 1)                               # Y = 1
            self.assertEqual(self.fill(chip), [True] * tx + [False] * (260 - tx), f"TX {n}")
            chip.reg_write(0, CTRL, 1)
            chip.step(5 * (rx + 20))
            self.assertEqual(chip.sms[0].rx_level, rx, f"RX of FIFO_SPLIT {n}")
            self.assertEqual(chip.reg_read(0, STATUS) >> 3 & 1, 1, "RX full")
            self.assertEqual(chip.reg_read(0, FIFO_LEVEL), rx << 8 | tx)
            chip.reg_write(0, CTRL, 0)
            words = Host(chip).pop(0, rx)
            self.assertEqual(words, list(range(1, rx + 1)), "in order")
            self.assertEqual(chip.sms[0].rx_level, 0)

    def test_random_traffic_keeps_order(self):
        for seed in (1, 2):
            rnd = seeded(seed)
            chip = Chip(2)
            load(chip, 0, assemble(".y 1\n.wrap_target\npull block\nmov x, osr\nadd x, y\n"
                                   "mov isr, x\npush block\n.wrap"))
            chip.reg_write(0, CTRL, 0b01)
            sent, got, levels = 0, [], set()
            for _ in range(6000):
                if rnd.random() < 0.5 and sent < 3000 and chip.tx_push(0, sent):
                    sent += 1
                if rnd.random() < 0.05 and (w := chip.sms[0].rx_read()) is not None:
                    got.append(w)
                chip.step()
                levels.add((chip.sms[0].tx_level, chip.sms[0].rx_level))
            self.assertEqual(got, list(range(1, len(got) + 1)), f"seed {seed}")
            self.assertGreater(len(got), 200)
            self.assertEqual([max(x) for x in zip(*levels)], [133] * 2)

    def test_sram_port_serves_every_request_within_4_clocks(self):
        sm = Chip(2).sms[0]
        sm.tx_back.extend(range(10, 20))
        sm.tx_in = 99
        sm.rx_fifo.extend([1, 2])
        sm.rx_back.extend([5, 6])
        for _ in range(4):
            sm.buffer_clock()
        self.assertEqual((sm.tx_in, sm.tx_back[-1], len(sm.rx_fifo), sm.rx_out is not None
                          or sm.rx_flight is not None, len(sm.tx_fifo) + (sm.tx_flight is not None)),
                         (None, 99, 1, True, 1))

    def test_imem_read_only_while_stopped(self):
        chip = Chip(2)
        load(chip, 0, assemble("nop\nend: jmp end"))
        self.assertEqual(chip.spi(header(OP_IMEM_RD, 0), [1, 0])[2:], [0x0001])
        chip.reg_write(0, CTRL, 1)
        self.assertEqual(chip.spi(header(OP_IMEM_RD, 0), [1, 0])[2:], [0])

    def test_writes_faster_than_the_sram_wait(self):
        chip = Chip(2)
        self.assertTrue(chip.tx_push(0, 0))
        self.assertFalse(chip.tx_push(0, 1))
        chip.step()
        self.assertTrue(chip.tx_push(0, 1))

    def test_host_sets_a_flag_and_masks_the_irq_pin(self):
        chip = Chip(2)
        load(chip, 0, assemble("wait 1 irq 0\nirq clear 0\nirq 3\nend: jmp end"))
        chip.reg_write(0, IRQ_MASK, 1 << 3)
        chip.reg_write(0, CTRL, 1)
        chip.step(5)
        self.assertEqual(chip.reg_read(0, PC), 0)
        chip.reg_write(0, IRQ, 1 << 8)
        self.assertEqual(chip.host_irq, 0)
        chip.step(5)
        self.assertEqual((chip.reg_read(0, IRQ), chip.host_irq), (1 << 3, 1))

    def test_host_load_configures_through_registers(self):
        chip = Chip(2)
        chip.reg_write(0, CTRL, 0b11)
        load(chip, 1, assemble("""
            .in_pins 6
            .out_pins 2
            .set_pins 3 2
            .pin_mask 2, 3, 4, 5
            .open_drain 3
            .shift_in left
            .push_thresh 8
            .unit 4
            .tick_a 5
            .tick_b 6
            .timed_out 2, 4
            .pau code=manchester half=640
            .x 0x1234
            .y 7
            .start go
                nop
            go:
            .wrap_target
                jmp go
            .wrap
        """), out_base=1)
        self.assertEqual(chip.reg_read(0, CTRL), 0b01)
        regs = chip.spi(header(OP_REG_RD, 1, WRAP), [0] * 6)[1:]
        self.assertEqual(regs, [0x0101, 0, 0x2316, 0x3C, 0x0802, 0])
        self.assertEqual(chip.reg_read(1, UNIT), 4)
        self.assertEqual(chip.reg_read(1, TICK_PINS), (0x16 << 8) | 0x15)
        self.assertEqual(chip.reg_read(1, OUT_TIMED), (0x14 << 8) | 0x12)
        self.assertEqual((chip.reg_read(1, PAU_HALF_LO), chip.reg_read(1, PAU_HALF_HI)), (640, 0))
        self.assertEqual(chip.spi(header(OP_REG_RD, 1, PC), [0] * 3)[1:], [1, 0x1234, 7])
        self.assertEqual(chip.reg_read(0, GPIO), 1 << 3)
        with self.assertRaises(TypeError):
            load(chip, 1, assemble("nop"), in_bsae=1)

    def test_jmp_pin_moved_by_the_host(self):
        chip = Chip(2)
        prog = assemble("wait 1 pin\njmp pin, high\nirq 0\nend: jmp end\nhigh: irq 1\njmp end")
        load(chip, 0, prog, jmp_pin=6)
        slot = prog.pin_slot
        self.assertEqual(chip.reg_read(0, COND_CFG01 + slot // 2) >> 8 * (slot % 2) & 0xFF, 0x06)
        chip.pin_in = 1 << 0
        chip.reg_write(0, CTRL, 1)
        chip.step(8)
        self.assertEqual(chip.reg_read(0, PC), 0)
        chip.pin_in = 1 << 6
        chip.step(8)
        self.assertEqual(chip.sms[0].irq_flags[:2], [False, True])

    def test_fifo_requests_on_the_irq_pin(self):
        chip = Chip(2)
        load(chip, 0, assemble("end: jmp end"))
        chip.reg_write(0, IRQ_MASK, 1 << 9)
        self.assertEqual(chip.host_irq, 1)
        chip.spi(header(OP_TX_PUSH, 0), list(range(65)))
        self.assertEqual(chip.host_irq, 0)
        chip.reg_write(0, IRQ_MASK, 1 << 8)
        self.assertEqual(chip.host_irq, 0)
        chip.sms[0].rx_fifo.append(7)
        self.assertEqual((chip.host_irq, chip.reg_read(0, IRQ_SUM)), (1, 1))
        chip.step(4)
        self.assertEqual(chip.rx_pop(0), 7)
        self.assertEqual(chip.host_irq, 0)

    def test_reset_clears_flags_and_loads_the_crc_init(self):
        chip = Chip(2)
        load(chip, 0, assemble(".crc width=16 poly=0x8005 init=ones\nend: jmp end"))
        self.assertEqual(chip.reg_read(0, CRC_HI), 0xFFFF)
        chip.reg_write(0, IRQ, 0x81 << 8)
        chip.step()
        self.assertEqual(chip.sms[1].peer_irq_flags[7], True)
        chip.reg_write(0, CTRL, 1 << 4)
        chip.step()
        self.assertEqual((chip.reg_read(0, IRQ), chip.sms[1].peer_irq_flags[7]), (0, False))

    def test_peers_take_turns(self):
        """SM 0 issues in clocks 0, 2, SM 1 in 1, 3: a peer's flag written in its slot is seen in
        the other's next slot."""
        setter = "irq peer 0\nh: jmp h"
        tester = "jmp irq 0, 3\njmp irq 0, 5\nh: jmp h\nset x, 1\nh1: jmp h1\nset x, 2\nh2: jmp h2"
        for n, x in ((0, 1), (1, 2)):
            chip = Chip(2)
            two_contexts(chip)
            load(chip, n, assemble(setter))
            load(chip, 1 - n, assemble(tester))
            chip.reg_write(0, CTRL, 0b11)
            chip.step(8)
            self.assertEqual(chip.sms[1 - n].x, x)

    def test_host_access_in_one_clock(self):
        chip = Chip(2)
        load(chip, 0, assemble("set x, 5\npull noblock\nmov y, osr\npull block\nh: jmp h"))
        chip.reg_write(0, CTRL, 1)
        chip.step()
        chip.host(OP_TX_PUSH, 0, word=0xABCD)
        chip.step(3)
        self.assertEqual((chip.sms[0].y, chip.sms[0].stalled), (5, True))
        chip.step()
        self.assertEqual((chip.sms[0].osr, chip.sms[0].stalled), (0xABCD, False))
        load(chip, 1, assemble("set x, 9\nmov isr, x\npush\nh: jmp h"))
        chip.reg_write(1, SHARE, 0xF)
        chip.reg_write(0, CTRL, 0b10)
        chip.step(4)
        self.assertEqual(chip.host(OP_RX_POP, 1), 0)
        self.assertEqual(chip.host(OP_RX_POP, 1), 9)

    def test_registers_written_only_while_stopped(self):
        chip = Chip(2)
        chip.reg_write(0, X, 0x1234)
        chip.reg_write(0, CTRL, 1)
        chip.reg_write(0, X, 0x5678)
        self.assertEqual(chip.reg_read(0, X), 0x1234)


class Contexts(unittest.TestCase):
    """Several SMs on one core: issue slots, owned resources, strict timing, monitors."""

    def test_share_reset_and_slots(self):
        chip = Chip(2)
        self.assertEqual([chip.reg_read(n, SHARE) for n in (0, 1)], [0x1FF, 0])
        prog = assemble("loop:\njmp x--, loop\nh: jmp h")
        for n in (0, 1):
            load(chip, n, prog, x=0)
            chip.reg_write(n, X, 100)
        two_contexts(chip)
        chip.reg_write(1, SHARE, 0x148)                     # SM 1: slot 3 only
        chip.reg_write(0, CTRL, 0b11)
        chip.step(40)
        self.assertEqual((100 - chip.sms[0].x, 100 - chip.sms[1].x), (20, 10))

    def test_step_waits_for_a_slot(self):
        chip = Chip(2)
        load(chip, 1, assemble("set x, 7\nh: jmp h"))
        chip.reg_write(1, SHARE, 0x8)                       # slot 3
        chip.reg_write(0, CTRL, 0b10 << 8)
        while chip.now >> 8 & 3 != 3:
            self.assertEqual((chip.sms[1].x, chip.stepping), (0, 0b10))
            chip.step()
        chip.step()
        self.assertEqual((chip.sms[1].x, chip.stepping), (7, 0))

    def test_resources_go_to_their_owner(self):
        """Without a line a channel gives no events, without a placer a timed write rounds up to
        the clock, without the PAU SET PAU_CTL is a NOP."""
        src = """
            .tick_a 3
            .timed_out 1
            .set_pins 1 1
            .unit 4
                set pindirs, 1
                time now + 60
                set pins, 1 @t
                set pau_ctl, 1
                wait event a
                set x, 1
            h:  jmp h
        """
        for owner in (0, 1):
            chip = Chip(2)
            chip.reg_write(1, SHARE, 0xF | (0x1F0 if owner else 0))
            load(chip, 1, assemble(src))
            chip.reg_write(0, CTRL, 0b10)
            edges = []
            for _ in range(8):
                chip.pin_in ^= 1 << 3
                chip.edges_in = [((chip.now - 100) & 0xFFFFFFFF, 3, chip.pin_in >> 3 & 1)]
                chip.step()
                edges.extend(e for e in chip.edges_out if e[1] == 1 and e[2] == 1)
            sm = chip.sms[1]
            self.assertEqual(sm.x, owner, "an event only on an owned line")
            self.assertEqual(sm.pau_ctl, owner, "SET PAU_CTL only with the PAU")
            self.assertEqual(edges[0][0] & 0xFF != 0, bool(owner), "placed only with a placer")

    def test_strict_drops_a_late_write(self):
        src = ".set_pins 0 1\n{}set pindirs, 1\ntime now + 1\nset pins, 1 @t\nh: jmp h"
        for strict in (0, 1):
            chip = Chip(1)
            load(chip, 0, assemble(src.format(".strict\n" if strict else "")))
            self.assertEqual(chip.reg_read(0, MISC) >> 2 & 1, strict)
            chip.reg_write(0, CTRL, 1)
            chip.step(10)
            self.assertTrue(chip.sms[0].late)
            self.assertEqual(chip.bus.out & 1, 1 - strict)

    def test_lead_and_queue_monitors(self):
        chip = Chip(1)
        load(chip, 0, assemble("""
            .set_pins 0 1
            .unit 4
                time now + 500
                set pins, 1 @t      ; lead 8000 - 256 ticks
                time + 100
                set pins, 0 @t
                time now + 60
                set pins, 1 @t      ; lead 960 - 256 = 704 ticks: 2 clocks
            h:  jmp h
        """))
        self.assertEqual((chip.reg_read(0, LEAD), chip.reg_read(0, QMAX)), (0xFFFF, 0))
        chip.reg_write(0, CTRL, 1)
        chip.step(8)
        self.assertEqual(chip.reg_read(0, LEAD), 2)
        self.assertEqual(chip.reg_read(0, QMAX) & 7, 3)
        chip.reg_write(0, CTRL, 1 << 4)                     # RESET restores them
        self.assertEqual((chip.reg_read(0, LEAD), chip.reg_read(0, QMAX)), (0xFFFF, 0))


class MultiSm(unittest.TestCase):

    def test_synchronized_start_and_shared_timebase(self):
        chip = Chip(2)
        two_contexts(chip)
        load(chip, 0, assemble(".timed_out 0\n.set_pins 0 1\nset pindirs, 1\nset pins, 1 @t\nend: jmp end"))
        load(chip, 1, assemble(".timed_out 1\n.set_pins 1 1\nset pindirs, 1\nset pins, 1 @t\nend: jmp end"))
        t = chip.now + 2000
        for n in (0, 1):                                                # one instant for both
            chip.reg_write(n, T_LO, t & 0xFFFF)
            chip.reg_write(n, T_HI, t >> 16)
        chip.reg_write(0, CTRL, 0b11)
        edges = []
        for _ in range(10):
            chip.step()
            edges.extend(chip.edges_out)
        t0 = next(t for t, p, v, oe in edges if p == 0 and v == 1)
        t1 = next(t for t, p, v, oe in edges if p == 1 and v == 1)
        self.assertEqual(t0, t1, "both SMs share `now` and hit the exact same tick")

    def test_highest_sm_wins_and_pin_mask(self):
        chip = Chip(2)
        two_contexts(chip)
        load(chip, 0, assemble("set pins, 1 @t\nend: jmp end"), set_count=1)
        load(chip, 1, assemble("set pins, 0 @t\nend: jmp end"), set_count=1)

        def run():                                  # both write pin 0 at one instant
            t = chip.now + 2000
            for n in (0, 1):
                chip.reg_write(n, T_LO, t & 0xFFFF)
                chip.reg_write(n, T_HI, t >> 16)
            chip.reg_write(0, CTRL, 0b11)
            chip.step(12)
        run()
        self.assertEqual(chip.bus.out & 1, 0, "SM 1 wins pin 0")
        chip.reg_write(0, CTRL, 0b110000)
        chip.reg_write(1, PIN_MASK, 0xFE)
        run()
        self.assertEqual(chip.bus.out & 1, 1, "PIN_MASK keeps SM 1 off pin 0")

    def test_peer_irq(self):
        chip = Chip(2)
        two_contexts(chip)
        load(chip, 0, assemble("irq peer 2\nend: jmp end"))
        load(chip, 1, assemble("wait 1 irq 2\nirq 0\nend: jmp end"))
        chip.reg_write(0, CTRL, 0b11)
        chip.step(20)
        self.assertTrue(chip.sms[1].irq_flags[0])
        self.assertEqual(chip.reg_read(0, IRQ_SUM), 0b10)

    def test_wait_on_a_peer_flag(self):
        chip = Chip(2)
        load(chip, 0, assemble("wait 1 peer_irq 5\nirq 0\nend: jmp end"))
        chip.reg_write(0, CTRL, 0b01)
        chip.step(5)
        self.assertEqual(chip.reg_read(0, PC), 0)
        chip.reg_write(1, IRQ, 1 << 13)
        chip.step(3)
        self.assertTrue(chip.sms[0].irq_flags[0])

    def test_pull_ifempty_waits_for_the_threshold(self):
        chip = Chip(2)
        load(chip, 0, assemble("""
            .pull_thresh 8
                pull block
                out x, 4
                pull ifempty
                out y, 4
                pull ifempty
                out isr, 16
            end:
                jmp end
        """))
        chip.spi(header(OP_TX_PUSH, 0), [0x0021, 0xBEEF])
        chip.reg_write(0, CTRL, 1)
        chip.step(10)
        self.assertEqual((chip.sms[0].x, chip.sms[0].y, chip.sms[0].isr), (1, 2, 0xBEEF))

    def test_debug_write_and_step(self):
        chip = Chip(2)
        load(chip, 0, assemble("start:\njmp x--, start\nirq 0\nend: jmp end"))
        chip.reg_write(0, X, 2)
        chip.reg_write(0, PC, 0)
        for _ in range(3):
            chip.reg_write(0, CTRL, 1 << 8)                          # STEP: 1 clock
            chip.step()
        self.assertEqual(chip.reg_read(0, PC), 1)
        chip.reg_write(0, CTRL, 1 << 8)
        chip.step()
        self.assertTrue(chip.sms[0].irq_flags[0])

    def test_no_imem_access_during_pending_step(self):
        chip = Chip(2)
        load(chip, 0, assemble("nop\nend: jmp end"))
        chip.reg_write(0, CTRL, 1 << 8)
        with self.assertRaises(RuntimeError):
            chip.imem_read(0, 0)
        with self.assertRaises(RuntimeError):
            chip.imem_write(0, 0, 0)
        chip.step()
        self.assertEqual(chip.stepping, 0)
        self.assertEqual(chip.imem_read(0, 1), assemble("nop\nend: jmp end")[1])

    def test_open_drain_is_per_pin_and_timed_open_drain(self):
        chip = Chip(2)
        load(chip, 0, assemble("""
            .timed_out 0
            .open_drain 0, 1, 2
            .set_pins 0 2
            .unit 4
                set pins, 3
                set pindirs, 3
                time now + 60      ; T = now + 960 (3.75 clocks -> 2.75 clocks lead at set @t)
                set pins, 2 @t     ; pin 0 pulls low at exact T (oe 0->1), pin 1 stays floating
            end:
                jmp end
        """))
        chip.reg_write(0, CTRL, 1)
        edges = []
        for _ in range(10):
            chip.step()
            edges.extend(chip.edges_out)
        t_fall = chip.sms[0].T
        self.assertIn((t_fall, 0, 0, 1), edges, "open-drain falling edge placed to a tick")
        out, oe = chip.pins
        self.assertEqual((out & 7, oe & 7), (0, 0b001))

    def test_pads_of_the_tiny_tapeout_chip(self):
        chip = Chip(2)
        self.assertEqual([chip.reg_read(0, r) for r in (PADS_OUT, PADS_IN, PADS_BIDIR)],
                         [0xFCFF, 0xF8FF, 0x00FF])
        load(chip, 0, assemble("mov pins, x\nend: jmp end"), x=0xFFFF)
        chip.reg_write(0, GPIO, 0xFFFF)
        chip.reg_write(0, CTRL, 1)
        chip.step()
        out, oe = chip.pins
        self.assertEqual((out, oe), (0xFC00, 0xFC00))
        self.assertEqual((chip.reg_read(0, PINS), chip.reg_read(0, PINS_OE)), (out, oe))
        self.assertEqual(chip.uo_out, 0xFC)
        chip.pin_in = 0xFFFF
        chip.step(2)
        self.assertEqual(chip.reg_read(0, PINS_IN), 0xF8FF)

    def test_host_refuses_open_drain_without_a_bidirectional_pad(self):
        with self.assertRaises(ValueError):
            load(Chip(2), 0, assemble(".open_drain 11\nend: jmp end"))
        load(Chip(2, pads=(0xFFFF,) * 3), 0, assemble(".open_drain 11\nend: jmp end"))

    def test_status_word(self):
        chip = Chip(2)
        load(chip, 0, assemble("mov x, status\nend: jmp end"))
        chip.reg_write(0, CTRL, 1)
        chip.step()
        self.assertEqual(chip.sms[0].x, 0x1757)
        self.assertEqual(chip.reg_read(0, SM_STATUS), 0x1752)

    def test_edges_out_chain_continuity(self):
        """Applying edges_out sequentially produces the exact state the next step starts from."""
        chip = Chip(2)
        load(chip, 0, assemble("""
            .timed_out 0
            .set_pins 0 2
            .unit 4
                set pindirs, 3
                time now + 40
                set pins, 0b01 @t
                time + 40
                set pins, 0b10 @t
                time + 40
                set pins, 0b00 @t
            end:
                jmp end
        """))
        chip.reg_write(0, CTRL, 1)
        val, oe = chip.pins
        for _ in range(15):
            chip.step()
            # At rising edge `chip.now`, latch edges in edges_out with inst == chip.now bring (val, oe) to chip.pins
            for inst, pin, v, e in chip.edges_out:
                self.assertTrue(chip.now <= inst < chip.now + 256)
                if inst == chip.now:
                    val = (val & ~(1 << pin)) | (v << pin)
                    oe = (oe & ~(1 << pin)) | (e << pin)
            self.assertEqual((val, oe), chip.pins)
            for inst, pin, v, e in chip.edges_out:
                if inst > chip.now:
                    val = (val & ~(1 << pin)) | (v << pin)
                    oe = (oe & ~(1 << pin)) | (e << pin)
        self.assertEqual((val, oe), chip._end_pins)

    def test_pin_inv_latch_timed_open_drain_and_pau(self):
        """PIN_INV (0x2F) inverts outputs before open drain for latches, timed outputs and PAU,
        does not invert inputs, and Host.load ORs .pin_inv into PIN_INV."""
        # 1. Host.load ORs .pin_inv across SMs (including output-only pins); untimed latch & inputs
        chip = Chip(2)
        load(chip, 0, assemble(".pin_inv 0, 10\n.set_pins 0 2\nset pindirs, 3\nset pins, 1\nend: jmp end"))
        load(chip, 1, assemble(".pin_inv 1\nend: jmp end"))
        self.assertEqual(chip.reg_read(0, PIN_INV), (1 << 0) | (1 << 1) | (1 << 10))
        chip.reg_write(0, CTRL, 1)
        edges = []
        for _ in range(4):
            chip.step()
            edges.extend(chip.edges_out)
        # Latch: pin 0 = 1 (inverted -> 0), pin 1 = 0 (inverted -> 1), pin 10 = 0 (inverted -> 1)
        out, oe = chip.pins
        self.assertEqual((out & 3, oe & 3, out >> 10 & 1), (0b10, 0b11, 1))
        self.assertEqual(chip.reg_read(0, PINS), out)
        self.assertIn((chip.now - 256 * 2, 0, 0, 1), edges, "pin 0 latch 0->1 drove 1->0 edge")
        # Inputs are not inverted
        chip.pin_in = 0b01
        chip.step(2)
        self.assertEqual(chip.reg_read(0, PINS_IN) & 3, 0b01)

        # 2. Timed output edges with PIN_INV
        chip = Chip(2)
        load(chip, 0, assemble("""
            .timed_out 0
            .pin_inv 0
            .set_pins 0 1
            .unit 4
                set pindirs, 1
                time now + 60      ; T = now + 960 (sub-clock offset)
                set pins, 1 @t     ; logical 0->1 becomes pad 1->0 at exact T
            end:
                jmp end
        """))
        chip.reg_write(0, CTRL, 1)
        edges = []
        for _ in range(10):
            chip.step()
            edges.extend((t, v, oe) for t, p, v, oe in chip.edges_out if p == 0)
        t_edge = chip.sms[0].T
        self.assertIn((t_edge, 0, 1), edges, "timed edge inverted at exact T")
        self.assertEqual(chip.pins[0] & 1, 0)
        self.assertEqual(chip.reg_read(0, PINS) & 1, 0)

        # 3. PIN_INV before open drain (untimed and timed): logical 0 -> inv 1 -> floats; logical 1 -> inv 0 -> pulls low
        chip = Chip(2)
        load(chip, 0, assemble("""
            .timed_out 0
            .open_drain 0, 1
            .pin_inv 0, 1
            .set_pins 0 2
            .unit 4
                set pindirs, 3     ; logical pins=0 -> inv=1 -> both float (oe=0)
                set pins, 0b10     ; pin 1 logical 1 -> inv 0 -> pulls low (oe=1)
                time now + 60
                set pins, 0b11 @t  ; pin 0 logical 1 -> inv 0 -> pulls low at exact T (oe 0->1)
            end:
                jmp end
        """))
        chip.reg_write(0, CTRL, 1)
        edges = []
        for _ in range(12):
            chip.step()
            edges.extend(chip.edges_out)
        t_pull = chip.sms[0].T
        self.assertIn((t_pull, 0, 0, 1), edges, "open-drain pull-low placed at exact T via PIN_INV")
        out, oe = chip.pins
        self.assertEqual((out & 3, oe & 3), (0, 0b11))

        # 4. PAU TX with PIN_INV on a timed output
        chip = Chip(2)
        load(chip, 0, assemble("""
            .timed_out 0
            .pin_inv 0
            .out_pins 0
            .set_pins 0 1
            .pau code=nrz half=300
                set pindirs, 1
                set pau_ctl, tx
                out pins, 4
            end:
                jmp end
        """))
        chip.sms[0].osr, chip.sms[0].osr_count = 0b0101, 0
        chip.reg_write(0, CTRL, 1)
        edges = []
        for _ in range(25):
            chip.step()
            edges.extend((t, v) for t, p, v, oe in chip.edges_out if p == 0 and oe == 1)
        # Logical bits 1, 0, 1, 0 (LSB first) after idle 0 -> inverted pad levels: idle 1, then 0, 1, 0, 1
        self.assertEqual([v for _, v in edges[1:]], [0, 1, 0, 1])
        self.assertEqual([edges[i + 1][0] - edges[i][0] for i in range(1, 4)], [600, 600, 600])


if __name__ == "__main__":
    unittest.main()
