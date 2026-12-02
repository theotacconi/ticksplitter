#!/usr/bin/env python3
"""Assembler (sim/model/asm.py) and Host.load (sim/model/host.py) tests for Ticksplitter ISA v1.

    python3 -m pytest test/model/test_asm.py -q
"""
import importlib
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
from asm import CONFIG_RESET, IMEM_WORDS, AssemblerError, assemble, condition, disassemble  # noqa: E402


class RoundTrip(unittest.TestCase):

    def test_every_word(self):
        """assemble(disassemble(w))[0] == w for every valid 16-bit encoding; reserved words
        disassemble to .word."""
        valid = 0
        for word in range(1 << 16):
            text = disassemble(word)
            if text.startswith(".word "):
                self.assertEqual(assemble(text)[0], word)
                continue
            valid += 1
            encoded = assemble(text)[0]
            if encoded != word:
                self.fail(f"0x{word:04x}: {text!r} -> 0x{encoded:04x} ({disassemble(encoded)!r})")
            self.assertEqual(disassemble(encoded), text)
        self.assertEqual(valid, 9500)

    def test_isa_examples(self):
        """All four complete examples from ISA.md Section 6 assemble cleanly."""
        uart_tx = assemble("""
            .unit 4
            .x 8.68us
            .out_pins 0
            .set_pins 0 1
            .timed_out 0
                    set pindirs, 1
                    set pins, 1
            loop:   pull block
                    time at least now + 64
                    set pins, 0 @t
                    set y, 7
            bit:    time + x
                    out pins, 1 @t
                    jmp y--, bit
                    time + x
                    set pins, 1 @t
                    time + x
                    jmp loop
        """)
        self.assertEqual(len(uart_tx), 13)
        self.assertEqual(uart_tx.config()["x"], 6944)

        uart_rx = assemble("""
            .unit 1.25ns
            .x 8.68us
            .y 4.34us
            .tick_a 1
            .push_thresh 8
            .cond0 event_level
            .cond1 !isr_full
            idle:   wait event a
                    jmp cond0, idle
                    time event + y
            bit:    time + x
                    in pins, 1 @t
                    flush a
                    jmp cond1, bit
                    push block
                    time + x
                    wait until t
                    flush a
                    jmp idle
        """)
        self.assertEqual(len(uart_rx), 12)
        self.assertEqual((uart_rx.config()["unit"], uart_rx.config()["x"], uart_rx.config()["y"]),
                         (4, 6944, 3472))

        ws2812 = assemble("""
            .unit 10ns
            .set_pins 0 1
            .timed_out 0
            .shift_out left
            .pull_thresh 8
                    set pindirs, 1
                    set pins, 0
            bit:    out x, 1 auto
                    time at least now + 60ns
                    set pins, 1 @t
                    jmp cond0, zero
                    time + 800ns
                    set pins, 0 @t
                    time + 450ns
                    jmp bit
            zero:   time + 400ns
                    set pins, 0 @t
                    time + 850ns
                    jmp bit
        """)
        self.assertEqual(len(ws2812), 14)
        self.assertEqual(ws2812[3], assemble("time at least now + 6")[0])
        self.assertEqual(ws2812[6], assemble("time + 80")[0])
        self.assertEqual(ws2812[10], assemble("time + 40")[0])

        measure = assemble("""
            .tick_a 0
            .cond0 !event_level
            r0:     wait event a
                    jmp cond0, r0
                    time event + 0
            next:   mov y, osr
            r1:     wait event a
                    jmp cond0, r1
                    jmp y--, r1
                    time x
                    mov isr, x
                    push block
                    time event + 0
                    jmp next
        """)
        self.assertEqual(len(measure), 12)


class PinLists(unittest.TestCase):

    def test_spaces_or_commas(self):
        """A pin list's pins by commas or spaces, never run together (pins 1 and 2, not 12)."""
        for pins in ("1, 2", "1 2", "1,2"):
            cfg = assemble(f".open_drain {pins}\n.pin_mask {pins}\n.pin_inv {pins}\nnop").cfg
            self.assertEqual((cfg["open_drain_mask"], cfg["pin_mask"], cfg["pin_inv"]), (6, 6, 6), pins)


class Encodings(unittest.TestCase):

    def check(self, src: str, expected: int):
        self.assertEqual(assemble(src)[0], expected, src)

    def test_jmp(self):
        self.check("jmp 0", 0x0000)
        self.check("jmp 255", 0x00FF)
        self.check("jmp x--, 42", 0x082A)
        self.check("jmp y--, 0xAB", 0x0CAB)
        self.check("jmp cond0, 1", 0x1001)
        self.check("jmp cond3, 255", 0x1CFF)
        prog = assemble("nop\n" * 255 + "end:\njmp end")
        self.assertEqual(len(prog), IMEM_WORDS)
        self.assertEqual(prog[255], 0x00FF)

    def test_time(self):
        # Ops 0..5, I=1 (immediate) and I=0 (register)
        self.check("time + 0", 0x2200)
        self.check("time + 511", 0x23FF)
        self.check("time + x", 0x2002)
        self.check("time + y", 0x2003)
        self.check("time + osr", 0x2005)
        self.check("time + null", 0x2006)
        self.check("time - 10", 0x260A)
        self.check("time - y", 0x2403)
        self.check("time now", 0x2A00)
        self.check("time now + 0", 0x2A00)
        self.check("time now + 123", 0x2A7B)
        self.check("time now + null", 0x2806)
        self.check("time event", 0x2E00)
        self.check("time event + 0", 0x2E00)
        self.check("time event + y", 0x2C03)
        self.check("time at least now + 64", 0x3240)
        self.check("time at least now + x", 0x3002)
        self.check("time half 511", 0x37FF)
        self.check("time half osr", 0x3405)
        # Op 7 (step)
        self.check("time step 0", 0x3E00)
        self.check("time step 511", 0x3FFF)
        self.check("time step x", 0x3C02)
        self.check("time step y", 0x3C03)
        self.check("time step osr", 0x3C05)
        self.check("time step null", 0x3C06)
        self.assertEqual(assemble(".unit 4\ntime step 16ticks")[0], 0x3E01)
        # Op 6 (measure)
        self.check("time x", 0x3800)
        self.check("time y", 0x3808)
        self.check("time x, now", 0x3880)
        self.check("time y, now", 0x3888)

    def test_in_out(self):
        self.check("in pins, 1", 0x4001)
        self.check("in pins, 16", 0x4000)
        self.check("in pins, 8 auto", 0x4018)
        self.check("in pins, 1 @t", 0x5001)
        self.check("in pins, 8 auto @t", 0x5018)
        self.check("in pins, 1 @t+", 0x5801)
        self.check("in pins, 8 auto @t+", 0x5818)
        self.check("in status, 16", 0x40E0)
        self.check("out pins, 1", 0x6001)
        self.check("out pins, 1 @t", 0x7001)
        self.check("out pins, 1 @t+", 0x7801)
        self.check("out pindirs, 4 auto @t", 0x7034)
        self.check("out pindirs, 4 auto @t+", 0x7834)
        self.check("out pc, 8", 0x60E8)

    def test_alu(self):
        self.check("nop", 0x80C6)
        self.check("mov null, null", 0x80C6)
        self.check("mov x, status", 0x8047)
        self.check("rev isr, x", 0x8482)
        self.check("and x, y", 0x8843)
        self.check("or pins, pindirs", 0x8C01)
        self.check("xor cond, osr", 0x90E5)
        self.check("xnor x, null", 0x9446)
        self.check("not x", 0x9446)
        self.check("add y, x", 0x9862)
        self.check("sub osr, pins", 0x9CA0)

    def test_wait(self):
        self.check("wait until t", 0xA000)
        self.check("wait event a", 0xA400)
        self.check("wait event b", 0xA500)
        self.check("wait event any", 0xA600)
        self.check("wait event a until t", 0xB400)
        self.check("wait event b after t", 0xA580)
        self.check("wait event any until t", 0xB600)
        self.check("wait event any after t", 0xA680)
        self.check("wait 0 cond0", 0xA800)
        self.check("wait 1 cond3", 0xA883)
        self.check("wait 1 cond2 until t", 0xB882)
        self.check("wait 0 cond1 until t", 0xB801)

    def test_ctrl(self):
        self.check("irq 3", 0xC003)
        self.check("irq clear wait peer 7", 0xC03F)
        self.check("push", 0xC050)
        self.check("push noblock iffull", 0xC048)
        self.check("pull", 0xC070)
        self.check("pull noblock ifempty", 0xC068)
        self.check("flush writes", 0xC081)
        self.check("flush a", 0xC082)
        self.check("flush b", 0xC084)
        self.check("flush writes, a", 0xC083)
        self.check("flush writes, a, b", 0xC087)
        self.check("flush b, a", 0xC086)
        self.check("pau crc_reset", 0xC0C0)
        self.check("pau crc_append", 0xC0D0)
        self.check("pau tx_abort", 0xC0E0)
        self.check("pau crc_feed, 1", 0xC0F1)
        self.check("pau crc_feed, 16", 0xC0F0)

    def test_set(self):
        self.check("set pins, 0", 0xE000)
        self.check("set pins, 255 @t", 0xF0FF)
        self.check("set pins, 255 @t+", 0xF8FF)
        self.check("set pindirs, 0x5A @t", 0xF15A)
        self.check("set pindirs, 0x5A @t+", 0xF95A)
        self.check("set x, 255", 0xE2FF)
        self.check("set y, 42", 0xE32A)
        self.check("set pau_ctl, tx | crc | monitor @t", 0xF419)
        self.check("set pau_ctl, tx | crc | monitor @t+", 0xFC19)
        self.check("set pau_ctl, 0", 0xE400)
        prog = assemble("nop\n" * 200 + "lbl:\nset x, lbl")
        self.assertEqual(prog[200], 0xE2C8)


class Durations(unittest.TestCase):

    def test_unit_and_clock(self):
        # Default 50 MHz: 1 tick = 78.125 ps, 2^4 = 1.25 ns, 2^7 = 10 ns, 2^8 = 20 ns, 2^11 = 160 ns
        for dur, expected_u in (("78.125ps", 0), ("1.25ns", 4), ("10ns", 7), ("20ns", 8),
                                ("160ns", 11), ("16ticks", 4), ("32768ticks", 15)):
            with self.subTest(dur):
                prog = assemble(f".unit {dur}\nnop")
                self.assertEqual(prog.config()["unit"], expected_u)

        # Custom clock: 100 MHz -> 1 tick = 39.0625 ps, 10ns = 256 ticks = 2^8
        prog = assemble(".clock 100MHz\n.unit 10ns\ntime + 1us")
        self.assertEqual(prog.config()["unit"], 8)
        self.assertNotIn("clock", prog.cfg)
        self.assertEqual(prog[0], assemble("time + 100")[0])

        # Hz and kHz and space before suffix
        prog = assemble(".clock 25000 kHz\n.unit 20ns\n.x 1ms\nnop")
        self.assertEqual(prog.config()["unit"], 7)   # 25 MHz: 20 ns = 128 ticks = 2^7
        self.assertEqual(prog.config()["x"], 50000)

    def test_ticks_and_rounding(self):
        prog = assemble(".unit 4\n.x 8.68us\n.y 256ticks\ntime + 16ticks\ntime + 24ticks")
        self.assertEqual(prog.config()["x"], 6944)
        self.assertEqual(prog.config()["y"], 16)
        self.assertEqual(prog[0], assemble("time + 1")[0])
        self.assertEqual(prog[1], assemble("time + 2")[0])  # 24/16 = 1.5 -> round-half-to-even = 2

    def test_pau_baud_and_half(self):
        # 10BASE-T: 10 Mbit/s at 50 MHz -> H = 640 ticks
        p = assemble(".pau code=manchester pin2=complement baud=10000000\nnop")
        self.assertEqual(p.config()["pau_half"], 640)
        self.assertEqual(p.config()["pau_cfg"], 0)
        # 115200 baud at 50 MHz -> round(256*50e6 / (2*115200)) = 55556
        p = assemble(".pau baud=115200 run=5\nnop")
        self.assertEqual(p.config()["pau_half"], 55556)
        self.assertEqual(p.config()["pau_cfg"], 3)
        # half= in ticks and as duration
        self.assertEqual(assemble(".pau half=640\nnop").config()["pau_half"], 640)
        self.assertEqual(assemble(".pau half=640ticks\nnop").config()["pau_half"], 640)
        self.assertEqual(assemble(".pau half=50ns\nnop").config()["pau_half"], 640)
        # With custom clock
        self.assertEqual(assemble(".clock 100MHz\n.pau baud=10000000\nnop").config()["pau_half"], 1280)


class Conditions(unittest.TestCase):

    def test_status_names(self):
        expected = {
            "pin_changed": 0x68, "pins_changed": 0x68,
            "event_level": 0x69, "!event_level": 0xE9,
            "event_b": 0x6A, "!event_b": 0xEA,
            "late": 0x6B, "!late": 0xEB,
            "overrun": 0x6C, "!overrun": 0xEC,
            "passed": 0x6D, "!passed": 0xED,
            "status event_level": 0x69, "!status late": 0xEB,
            "timeout": 0x63, "!timeout": 0xE3,
            "x_zero": 0x60, "!gpio 12": 0x8C, "irq 2": 0x22, "pau crc_ok": 0x74,
        }
        for name, byte in expected.items():
            with self.subTest(name):
                self.assertEqual(condition(name), byte)
        with self.assertRaises(AssemblerError):
            condition("cond2")

    def test_names_in_directives_jmp_wait(self):
        prog = assemble("""
            .cond0 event_level
            .cond1 !late
            jmp passed, 0
            wait 1 !overrun until t
        """)
        self.assertEqual(prog.cfg["cond_cfg"], [0x69, 0xEB, 0x6D, 0x6C])
        self.assertEqual(prog[1], 0xB803)   # wait 0 cond3 until t (since !overrun inverts pol 1->0)
        prog2 = assemble("jmp event_b, 0\nwait 1 pin_changed")
        self.assertEqual(prog2.cfg["cond_cfg"][:2], [0x6A, 0x68])

    def test_jmp_conditions_take_slots_first(self):
        """WAIT reuses a JMP's condition slot with inverted polarity."""
        prog = assemble("wait 0 pau line_00\njmp pau rx_ready, 0\njmp pau line_11, 0\n"
                        "jmp !pau line_00, 0\njmp pau crc_ok, 0")
        self.assertEqual(prog.cfg["cond_cfg"], [0x73, 0x7B, 0xF8, 0x74])
        self.assertEqual(prog[0], 0xA882)   # wait 1 cond2


class DirectivesAndHost(unittest.TestCase):

    def test_config_directives(self):
        prog = assemble("""
            .unit 4
            .tick_a 3
            .tick_b 7
            .timed_out 2, 5
            .set_pins 2 6
            .pin_mask 2, 3, 15
            .in_pins 15
            .out_pins 4
            .open_drain 3
            .pin_inv 2, 10
            .shift_out left
            .push_thresh 8
            .pull_thresh 16
            .fifo_split 12
            .x 0xBEEF
            .y 256ticks
            .start loop
                nop
            loop:
                jmp loop
        """)
        cfg = prog.config()
        self.assertEqual(cfg["unit"], 4)
        self.assertEqual(cfg["tick_pins"], 0x1713)
        self.assertEqual(cfg["out_timed"], 0x1512)
        self.assertEqual((cfg["set_base"], cfg["set_count"], cfg["in_base"], cfg["out_base"]),
                         (2, 6, 15, 4))
        self.assertEqual((cfg["pin_mask"], cfg["open_drain_mask"], cfg["pin_inv"]),
                         (1 << 15 | 0b1100, 0b1000, 1 << 2 | 1 << 10))
        self.assertEqual((cfg["shift_out_right"], cfg["shift_in_right"]), (False, True))
        self.assertEqual((cfg["push_thresh"], cfg["pull_thresh"], cfg["fifo_split"]), (8, 0, 12))
        self.assertEqual((cfg["x"], cfg["y"], cfg["start"]), (0xBEEF, 16, 1))
        self.assertEqual((cfg["wrap_bottom"], cfg["wrap_top"]), (0, 1))
        # Single-pin .timed_out and single .tick_b
        self.assertEqual(assemble(".timed_out 6\nnop").config()["out_timed"], 0x0016)
        self.assertEqual(assemble(".tick_b 9\nnop").config()["tick_pins"], 0x1900)
        unset = set(CONFIG_RESET) - set(prog.cfg)
        self.assertEqual({k: cfg[k] for k in unset}, {k: CONFIG_RESET[k] for k in unset})

    def test_host_load(self):
        """Host.load writes IMEM from 0 and all HOST.md registers (no page arg, no SIDESET/CLKDIV)."""
        # Stub `chip` (emu.py/chip.py are ported separately) with HOST.md v1 register constants
        WRAP, PINBASE, COND_CFG, PAU_MODE, IRQ, PC = 0x01, 0x03, 0x07, 0x0A, 0x10, 0x11
        FIFO_LEVEL, PAU_CODE = 0x1C, 0x30
        CTRL, GPIO, PADS_BIDIR, PIN_INV = 0x20, 0x21, 0x29, 0x2F
        OP_REG_WR, OP_REG_RD, OP_TX_PUSH, OP_RX_POP, OP_IMEM_WR = 2, 3, 4, 5, 6

        stub_chip = types.ModuleType("chip")
        stub_chip.__dict__.update(
            WRAP=WRAP, PINBASE=PINBASE, COND_CFG=COND_CFG, PAU_MODE=PAU_MODE, IRQ=IRQ, PC=PC,
            FIFO_LEVEL=FIFO_LEVEL, PAU_CODE=PAU_CODE, CTRL=CTRL, GPIO=GPIO, PADS_BIDIR=PADS_BIDIR,
            PIN_INV=PIN_INV, SHARE=0x3C,
            OP_REG_WR=OP_REG_WR, OP_REG_RD=OP_REG_RD, OP_TX_PUSH=OP_TX_PUSH, OP_RX_POP=OP_RX_POP,
            OP_IMEM_WR=OP_IMEM_WR, Chip=object,
            header=lambda op, sm=0, addr=0: (op & 7) << 13 | (sm & 3) << 11 | (addr & 0x3F),
        )

        class FakeChip:
            def __init__(self):
                self.regs = {}
                self.cond_writes = []
                self.imem = None
                self.ctrl_writes = []

            def spi(self, hdr, data):
                op, sm, addr = (hdr >> 13) & 7, (hdr >> 11) & 3, hdr & 0x3F
                if op == OP_REG_RD:
                    vals = []
                    for i in range(len(data)):
                        a = addr + i
                        if a == PADS_BIDIR:
                            vals.append(0x00FF)
                        else:
                            vals.append(self.regs.get((sm, a), self.regs.get((0, a), 0)))
                    return [0, *vals]
                if op == OP_REG_WR:
                    for i, w in enumerate(data):
                        a = addr + i
                        if a == COND_CFG:
                            self.cond_writes.append((sm, w))
                        elif a == CTRL:
                            self.ctrl_writes.append(w)
                            self.regs[(0, CTRL)] = w & 0xF
                        else:
                            self.regs[(sm, a)] = w & 0xFFFF
                elif op == OP_IMEM_WR:
                    self.imem = (sm, data[0], list(data[1:]))
                return [0] * (len(data) + 1)

        prog = assemble("""
            .unit 7
            .tick_a 1
            .tick_b 2
            .timed_out 3, 4
            .in_pins 1
            .out_pins 3
            .set_pins 3 2
            .open_drain 5
            .pin_inv 5, 10
            .pau code=manchester baud=10000000 run=4
            .crc width=16 poly=0x8005 init=ones xorout=1 res=0x1234
            .x 100
            .y 200
            .start entry
                nop
            entry:
                jmp pin, entry
        """)
        with patch.dict(sys.modules, {"chip": stub_chip}):
            sys.modules.pop("host", None)
            host_mod = importlib.import_module("host")
            chip = FakeChip()
            chip.regs[(0, PIN_INV)] = 1 << 1
            host = host_mod.Host(chip)
            with self.assertRaises(TypeError):
                host.load(0, prog, page=1)
            with self.assertRaises(TypeError):
                host.load(0, prog, clkdiv_int=2)
            host.load(1, prog, jmp_pin=6)
        sys.modules.pop("host", None)

        self.assertEqual(chip.imem, (1, 0, list(prog)))
        # Reserved v3 addresses 0x02 (SIDESET) and 0x06 (CLKDIV) must not be written
        self.assertNotIn((1, 0x02), chip.regs)
        self.assertNotIn((1, 0x06), chip.regs)
        self.assertEqual(chip.regs[(1, WRAP)], 0x0100)
        self.assertEqual(chip.regs[(1, PINBASE)], (2 << 12) | (3 << 8) | (3 << 4) | 1)
        self.assertEqual(chip.regs[(1, PAU_CODE)], 0xFAAF)
        self.assertEqual(chip.regs[(1, PAU_CODE + 1)], 2)      # PAU_CFG: RUN = 4 - 2
        self.assertEqual(chip.regs[(1, PAU_CODE + 2)], 0)      # FIFO_SPLIT
        self.assertEqual(chip.regs[(1, PAU_CODE + 3)], 7)      # UNIT
        self.assertEqual(chip.regs[(1, PAU_CODE + 4)], 0x1211) # TICK_PINS
        self.assertEqual(chip.regs[(1, PAU_CODE + 5)], 0x1413) # OUT_TIMED
        self.assertEqual(chip.regs[(1, PAU_CODE + 6)], 640)    # PAU_HALF_LO
        self.assertEqual(chip.regs[(1, PAU_CODE + 7)], 0)      # PAU_HALF_HI
        self.assertEqual(chip.regs[(0, GPIO)], 1 << 5)
        self.assertEqual(chip.regs[(0, PIN_INV)], 1 << 1 | 1 << 5 | 1 << 10)
        self.assertEqual(chip.regs[(1, PC)], 1)
        self.assertEqual(chip.regs[(1, PC + 1)], 100)
        self.assertEqual(chip.regs[(1, PC + 2)], 200)
        # jmp_pin moved pin_slot's pin to 6
        self.assertIn((1, (prog.pin_slot << 8) | 6), chip.cond_writes)
        # Stopped SM 1, then reset SM 1
        self.assertEqual(chip.ctrl_writes, [0, 1 << 5])


class Errors(unittest.TestCase):

    BAD = {
        # General
        "unknown mnemonic": "foo x",
        "unknown directive": ".foo 1",
        "unknown label": "jmp nowhere",
        "duplicate label": "a:\nnop\na:\nnop",
        "too long": "nop\n" * 257,
        "five conditions": "jmp !x 1, 0\njmp !x 2, 0\njmp !x 3, 0\njmp !x 4, 0\njmp !x 5, 0",
        "start label": ".start nowhere\nnop",
        # Ranges
        "jmp target": "jmp 256",
        "set value": "set x, 256",
        "time imm high": "time + 512",
        "time imm neg": "time + -1",
        "time bad reg": "time + pins",
        "time at least without offset": "time at least now",
        "time now minus": "time now - 5",
        "pin out of range": ".pin_mask 1, 16",
        "base out of range": ".in_pins 16",
        "condition pin out of range": "jmp !gpio 16, 0",
        "set count": ".set_pins 0 8",
        "shift direction": ".shift_in up",
        "threshold": ".push_thresh 17",
        "tick_a pin": ".tick_a 16",
        "tick_b pin": ".tick_b 16",
        "timed_out empty": ".timed_out",
        "timed_out three": ".timed_out 0, 1, 2",
        "timed_out pin": ".timed_out 16",
        "pau code": ".pau code=fm",
        "pau run": ".pau run=6",
        "pau both baud and half": ".pau baud=115200 half=500",
        "pau baud zero": ".pau baud=0",
        "pau baud too fast": ".pau baud=100000000",
        "pau half too small": ".pau half=255",
        "crc width": ".crc width=33 poly=1",
        "flush empty": "flush",
        "flush bad target": "flush c",
        "wait event bad ch": "wait event c",
        "wait event until and after": "wait event a until t after t",
        # Bad @t placement
        "@t on set x": "set x, 1 @t",
        "@t on set y": "set y, 1 @t",
        "@t on in x": "in x, 1 @t",
        "@t on out x": "out x, 1 @t",
        "@t on out pc": "out pc, 8 @t",
        "@t on nop": "nop @t",
        "@t on alu": "mov pins, x @t",
        "@t on jmp": "jmp 0 @t",
        "@t on time": "time + 1 @t",
        "@t on wait": "wait until t @t",
        "@t not final on in": "in pins, 1 @t auto",
        "@t not final on set": "set pins, @t 1",
        "@t duplicated": "set pins, 1 @t @t",
        "@t+ on set x": "set x, 1 @t+",
        "@t+ on set y": "set y, 1 @t+",
        "@t+ on in x": "in x, 1 @t+",
        "@t+ on out x": "out x, 1 @t+",
        "@t+ on nop": "nop @t+",
        "@t+ on jmp": "jmp 0 @t+",
        "@t+ not final": "in pins, 1 @t+ auto",
        "@t+ duplicated": "set pins, 1 @t+ @t+",
        "@t then @t+": "set pins, 1 @t @t+",
        "time step imm high": "time step 512",
        "time step bad reg": "time step pins",
        "pin_inv empty": ".pin_inv",
        "pin_inv out of range": ".pin_inv 16",
        # Durations / .unit / .clock errors
        "time duration overflow": ".unit 0\ntime + 1us",
        "x duration overflow": ".unit 0\n.x 1ms\nnop",
        "unit int range": ".unit 16",
        "unit not power of 2 ns": ".unit 1ns",
        "unit not power of 2 ticks": ".unit 15ticks",
        "unit too big ticks": ".unit 65536ticks",
        "unit after x duration": ".x 100ns\n.unit 4\nnop",
        "unit after time duration": "time + 100ns\n.unit 4",
        "unit changed after time duration": ".unit 4\ntime + 100ns\n.unit 7",
        "clock zero": ".clock 0MHz",
        "clock after x duration": ".x 100ns\n.clock 100MHz\nnop",
        "clock after unit duration": ".unit 1.25ns\n.clock 100MHz\nnop",
        "clock after pau baud": ".pau baud=115200\n.clock 100MHz\nnop",
        "clock after time duration": "time + 10ns\n.clock 100MHz",
        # v3 syntax rejected
        "v3 delay": "nop [1]",
        "v3 side": "nop side 1",
        "v3 .side_set": ".side_set 1\nnop",
        "v3 .sideset_pins": ".sideset_pins 0\nnop",
        "v3 .clkdiv": ".clkdiv 2\nnop",
        "v3 in time": "in time, 8",
        "v3 out pau_baud": "out pau_baud, 5",
        "v3 set dlymul": "set dlymul, 1",
        "v3 set timeout": "set timeout, 1",
        "v3 set pau_baud": "set pau_baud, 1",
        "v3 cfg": "cfg pau_ctl, 1",
        "v3 wait edge": "wait 1 gpio 0 edge",
        "v3 wait rise": "wait rise gpio 0",
        "v3 wait timeout": "wait 1 gpio 0 timeout",
    }

    def test_rejected(self):
        for what, src in self.BAD.items():
            with self.subTest(what), self.assertRaises(AssemblerError):
                assemble(src)


if __name__ == "__main__":
    unittest.main()
