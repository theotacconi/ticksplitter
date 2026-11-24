#!/usr/bin/env python3
"""PAU checks of the golden model (sim/model/emu.py, sim/model/chip.py) for Ticksplitter ISA v1:
published CRC check values, waveforms from each line code's definition, exact tick-level TX timing
with non-integer H (timed outputs vs plain pins) and SET PAU_CTL @t, RX of every line code with
jittered edges up to +-H/8, run end-of-frame and RX idle, receive errors, TX abort, EXT (four SPI
modes) via channel B, monitor bit error, and line states.

    python3 test/model/test_pau.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test" / "shared"))
from asm import assemble                                             # noqa: E402
from chip import CTRL, GPIO, Chip                                    # noqa: E402
from emu import StateMachine, ceil_clk, sdiff                        # noqa: E402
from host import Host                                                # noqa: E402
from seeds import seeded                                             # noqa: E402

CHECK = b"123456789"


def rev(v: int, n: int) -> int:
    return int(f"{v:0{n}b}"[::-1], 2)


def run_sm(sm: StateMachine, words: list[int], cycles: int) -> list[int]:
    """Step standalone SM `cycles` clocks, keeping TX FIFO fed; returns pins per clock."""
    words, line = list(words), []
    for _ in range(cycles):
        if words and len(sm.tx_fifo) < sm.fifo_depth:
            sm.tx_fifo.append(words.pop(0))
        sm.step()
        line.append(sm.pins)
    return line


def wire_chips(tx: Chip, rx: Chip, cycles: int, tx_words: list[int] = (),
               pin_map: dict[int, int] | None = None, jitter_max: int = 0,
               seed: int = 1, idle_level: int = 0) -> None:
    """Step TX and RX chips in lockstep, forwarding TX `edges_out` to RX `edges_in` (with optional
    random jitter in [-jitter_max, +jitter_max] ticks). Syncs the two chips' `now` offsets."""
    pin_map = pin_map or {0: 0}
    rnd = seeded(seed)
    words = list(tx_words)
    # Align timebases (Host.load runs different SPI clock counts for different program sizes)
    offset = rx.now - tx.now
    pending: list[tuple[float, int, int]] = []                       # (rx_instant, rx_pin, level)
    rx_level = idle_level
    for _ in range(cycles):
        if words and tx.sms[0].tx_room():
            tx.tx_push(0, words.pop(0))
        tx.step()
        for inst, pin, val, oe in tx.edges_out:
            if pin in pin_map and oe:
                j = rnd.uniform(-jitter_max, jitter_max) if jitter_max else 0.0
                pending.append((inst + offset + j, pin_map[pin], val))
        rx_now = rx.now
        due, later = [], []
        for item in pending:
            if item[0] <= rx_now:
                due.append(item)
            else:
                later.append(item)
        pending = later
        due.sort(key=lambda x: x[0])
        for inst, rpin, val in due:
            rx.edges_in.append((inst, rpin, val))
            if val:
                rx_level |= 1 << rpin
            else:
                rx_level &= ~(1 << rpin)
        rx.pin_in = rx_level
        rx.step()


def halves(code: str, bits: list[int], level: int) -> list[int]:
    """The line in each half-bit, from the textbook definition of `code`, from idle `level`."""
    out, p = [], 0
    for b in bits:
        if code == "fm0":
            first = level ^ 1
            second = first ^ (b == 0)
        elif code == "diff_manchester":
            first = level ^ (b == 0)
            second = first ^ 1
        elif code == "miller":
            first = level ^ (b == 0 and p == 0)
            second = first ^ (b == 1)
        out += [first, second]
        level, p = second, b
    return out


class Crc(unittest.TestCase):
    """CRC engine against the catalogue check values of '123456789' (reveng.sourceforge.io)."""

    def crc_of(self, data: bytes, cfg: str, lsb_first: bool) -> StateMachine:
        sm = StateMachine(assemble(f"""
            .pau code=nrz half=256
            .crc {cfg}
            .pull_thresh 8
                pau crc_reset
                set pau_ctl, tx|crc
            loop:
                out pins, 8 auto
                jmp loop
        """))
        sm.shift_out_right = lsb_first
        run_sm(sm, [b if lsb_first else b << 8 for b in data], 400)
        return sm

    @staticmethod
    def value(sm: StateMachine, width: int) -> int:
        return sm.crc >> (32 - width)

    def test_usb_crc16(self):
        sm = self.crc_of(CHECK, "width=16 poly=0x8005 init=ones xorout=1", True)
        self.assertEqual(rev(self.value(sm, 16) ^ 0xFFFF, 16), 0xB4C8)

    def test_ethernet_crc32(self):
        sm = self.crc_of(CHECK, "width=32 poly=0x04C11DB7 init=ones xorout=1", True)
        self.assertEqual(rev(self.value(sm, 32) ^ 0xFFFFFFFF, 32), 0xCBF43926)

    def test_can_crc15(self):
        sm = self.crc_of(CHECK, "width=15 poly=0x4599", False)
        self.assertEqual(self.value(sm, 15), 0x059E)

    def test_onewire_crc8(self):
        sm = self.crc_of(CHECK, "width=8 poly=0x31", True)
        self.assertEqual(rev(self.value(sm, 8), 8), 0xA1)

    def test_parity(self):
        sm = self.crc_of(b"\x07", "width=1 poly=1", True)
        self.assertEqual(self.value(sm, 1), 1)


class LineCodes(unittest.TestCase):
    """TX waveforms from the line-code definitions (ISA.md, Transmitter), H = 512 (2 clocks)."""

    BITS = [1, 0, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0]

    def expected(self, enc: str) -> str:
        level, out = 0, []
        for b in self.BITS:
            if enc == "nrz":
                hv = [b, b]
            elif enc == "nrzi":
                level ^= 1 - b
                hv = [level, level]
            elif enc == "manchester":
                hv = [1 - b, b]
            else:
                level ^= 1
                first = level
                level ^= b
                hv = [first, level]
            out += [hv[0]] * 2 + [hv[1]] * 2
        return "".join(map(str, out))

    def test_waveforms(self):
        word = sum(b << i for i, b in enumerate(self.BITS))
        for enc in ("nrz", "nrzi", "manchester", "bmc"):
            with self.subTest(enc=enc):
                sm = StateMachine(assemble(f"""
                    .pau code={enc} half=512
                        set pindirs, 1
                        set pau_ctl, tx
                        pull block
                        out pins, 12
                    end:
                        jmp end
                """))
                line = "".join(str(p & 1) for p in run_sm(sm, [word], 80))
                self.assertIn(self.expected(enc), line)

    def test_usb_stuffing_takes_a_bit_time(self):
        sm = StateMachine(assemble("""
            .pau code=nrz half=256 stuff=6
                set pindirs, 1
                set pau_ctl, tx|stuff
                pull block
                out pins, 9
            end:
                jmp end
        """))
        line = "".join(str(p & 1) for p in run_sm(sm, [0b011111111], 60))
        self.assertIn("11" * 6 + "00" + "11" * 2 + "00", line)

    def test_can_stuffing_equal_bits(self):
        sm = StateMachine(assemble("""
            .pau code=nrz half=256 stuff=5 stuff_mode=equal
                set pins, 1
                set pindirs, 1
                set pau_ctl, tx|stuff
                pull block
                out pins, 11
            end:
                jmp end
        """))
        line = "".join(str(p & 1) for p in run_sm(sm, [0b11111100000], 60))
        self.assertIn("00" * 5 + "11" + "11" * 4 + "00" + "11" * 2, line)


class TransitionCodes(unittest.TestCase):
    """PAU_CODE rows against the definitions of FM0, differential Manchester and Miller."""

    def test_waveforms(self):
        rnd = seeded(5)
        for code in ("fm0", "diff_manchester", "miller"):
            bits = [rnd.randrange(2) for _ in range(12)]
            h_clks = 4
            sm = StateMachine(assemble(f"""
                .pau code={code} half={h_clks * 256}
                    set pins, 0
                    set pindirs, 1
                    set pau_ctl, tx
                    pull block
                    out pins, {len(bits)}
                end:
                    jmp end
            """))
            sm.tx_fifo.append(sum(b << i for i, b in enumerate(bits)))
            line = []
            for _ in range(2 * h_clks * len(bits) + 40):
                sm.step()
                line.append(sm.pins & 1)
            got = None
            want = halves(code, bits, 0)
            for start in range(2, 16):
                seen = [line[start + k * h_clks + h_clks // 2] for k in range(2 * len(bits))]
                if seen == want:
                    got = seen
                    break
            self.assertEqual(got, want, f"{code}: {bits}")


class TxTiming(unittest.TestCase):
    """Exact tick-level TX phase accumulation with non-integer H and SET PAU_CTL @t."""

    def test_exact_h_over_many_bits_timed_vs_plain(self):
        """H = 640 ticks (2.5 clocks, 10BASE-T) with alternating NRZ bits (edge every 2H = 1280):
        timed output places edge n at t0 + 2*n*H exact; plain pin rounds up to s(t0 + 2*n*H)."""
        h = 333                                                      # non-integer clocks (1.30078 clks)
        for timed in (True, False):
            with self.subTest(timed=timed):
                dir_timed = ".timed_out 0\n" if timed else ""
                chip = Chip(2)
                Host(chip).load(0, assemble(f"""
                    {dir_timed}.pau code=nrz half={h}
                    .unit 4
                        set pindirs, 1
                        set pins, 0
                        pull block
                        time now + 55          ; fractional start T = now + 880 (> 2 clks lead at set @t)
                        set pau_ctl, tx @t
                        out pins, 16
                    end:
                        jmp end
                """))
                chip.tx_push(0, 0x5555)                              # 1, 0, 1, 0, ... -> edge every 2H
                chip.reg_write(0, CTRL, 1)
                edges = []
                for _ in range(120):
                    chip.step()
                    for inst, pin, val, oe in chip.edges_out:
                        if pin == 0 and oe == 1:
                            edges.append((inst, val))
                # First edge is pindirs enabling (val=0); subsequent 16 edges are the 16 alternating bits
                t0 = chip.sms[0].T
                bit_edges = [t for t, v in edges if t >= t0]
                self.assertEqual(len(bit_edges), 16)
                self.assertFalse(chip.sms[0].late)
                for n, got_t in enumerate(bit_edges):
                    exact = (t0 + 2 * n * h) & 0xFFFFFFFF
                    want = exact if timed else ceil_clk(exact)
                    self.assertEqual(got_t, want, f"edge {n} (timed={timed})")

    def test_set_pau_ctl_at_t_late(self):
        sm = StateMachine(assemble("""
            .pau code=nrz half=256
                time now + 200         ; < 512 -> late!
                set pau_ctl, tx @t
            end:
                jmp end
        """))
        sm.step()
        now_at_set = sm.now
        sm.step()
        self.assertTrue(sm.late)
        self.assertEqual(sm.tx_t, (now_at_set + 512) & 0xFFFFFFFF)


class Loopback(unittest.TestCase):
    """TX chip wired into RX chip for every named line code, with edges jittered up to +-H/8."""

    TX = """
        .timed_out 0
        .pau code={enc} half={h} {stuff}
        .crc width=16 poly=0x8005 init=ones xorout=1 res=0x800D
        .pull_thresh 8
            set pins, {idle}
            set pindirs, 1
            pau crc_reset
            set pau_ctl, tx|crc{tx_stuff}
            out pins, 8 auto
            out pins, 8 auto
            out pins, 8 auto
            out pins, 8 auto
            set pau_ctl, tx{tx_stuff}
            pau crc_append
        end:
            jmp end
    """
    RX = """
        .tick_a 0
        .pau code={enc} half={h} {stuff}
        .crc width=16 poly=0x8005 init=ones xorout=1 res=0x800D
        .push_thresh 8
            pau crc_reset
            set pau_ctl, rx|crc{rx_stuff}
            set x, 5
        byte:
            in pins, 8 auto
            jmp x--, byte
            jmp pau crc_ok, good
            irq 1
        good:
            irq 0
            set pau_ctl, 0
        end:
            jmp end
    """

    def check(self, enc: str, stuff: str, first: int, h: int = 640, jitter: int = 80):
        idle = 1 - first if enc in ("nrz", "nrzi") else 0
        cfg = dict(enc=enc, h=h, stuff=stuff, tx_stuff="|stuff" if stuff else "",
                   rx_stuff="|stuff" if stuff else "", idle=idle)
        tx, rx = Chip(2), Chip(2)
        Host(tx).load(0, assemble(self.TX.format(**cfg)))
        Host(rx).load(0, assemble(self.RX.format(**cfg)))
        tx.bus.out = idle
        rx.pin_in = idle
        rx.step(4)                                                   # bus already at idle before start
        tx.reg_write(0, CTRL, 1)
        rx.reg_write(0, CTRL, 1)
        data = [first | 0xF0, 0xFF, 0xFF, 0x3C]
        wire_chips(tx, rx, 900, tx_words=data, jitter_max=jitter, seed=11, idle_level=idle)
        got = [w >> 8 for w in Host(rx).drain(0)]
        self.assertEqual(got[:4], data, f"{enc}: bytes")
        self.assertTrue(rx.sms[0].irq_flags[0] and not rx.sms[0].irq_flags[1], f"{enc}: CRC")
        self.assertEqual(rx.sms[0]._pau_status(6), 0, f"{enc}: stuff error")

    def test_nrz(self):
        self.check("nrz", "", 0)

    def test_nrzi_usb_stuffing(self):
        self.check("nrzi", "stuff=6", 0)

    def test_manchester(self):
        self.check("manchester", "", 1)

    def test_biphase_mark(self):
        self.check("bmc", "", 1)


class LoopbackAfterAPreamble(unittest.TestCase):
    """FM0, differential Manchester and Miller (with software sync hunt), jittered up to H/8."""

    TX = """
        .timed_out 0
        .pau code={code} half=640
        .crc width=16 poly=0x1021 init=ones
        .pull_thresh 8
            set pins, 0
            set pindirs, 1
            set pau_ctl, tx
            set x, {pre}
        pre:
            pull block
            out pins, 8
            jmp x--, pre
            pau crc_reset
            set pau_ctl, tx|crc
            out pins, 8 auto
            out pins, 8 auto
            out pins, 8 auto
            set pau_ctl, tx
            pau crc_append
            set pau_ctl, 0
        end:
            jmp end
    """
    RX = """
        .tick_a 0
        .pau code={code} half=640
        .crc width=16 poly=0x1021 init=ones
        .push_thresh 8
{skip}            mov isr, null
            set x, 4
        byte:
            in pins, 8 auto
            jmp x--, byte
            jmp pau crc_ok, good
            irq 1
        good:
            irq 0
        end:
            jmp end
    """
    SKIP = """\
            set pau_ctl, rx
{take}            pau crc_reset
            set pau_ctl, rx|crc
"""
    HUNT = """\
            pull block
            mov y, osr
            pull block
            set pau_ctl, rx|crc
        hunt:
            in pins, 1
            pau crc_reset
            mov x, isr
            and x, osr
            jmp x!=y, hunt
"""

    def check(self, code: str, preamble: list[int], sync: int | None = None):
        tx, rx = Chip(2), Chip(2)
        Host(tx).load(0, assemble(self.TX.format(code=code, pre=len(preamble) - 1)))
        skip = (self.HUNT if sync is not None else self.SKIP.format(
            take="            in pins, 8\n" * len(preamble)))
        Host(rx).load(0, assemble(self.RX.format(code=code, skip=skip)))
        if sync is not None:
            Host(rx).push(0, [sync << 8, 0xFF00])
        tx.reg_write(0, CTRL, 1)
        rx.reg_write(0, CTRL, 1)
        data = [0xA7, 0x00, 0xFF]
        wire_chips(tx, rx, 1400, tx_words=[*preamble, *data], jitter_max=80, seed=17)
        got = [w >> 8 for w in Host(rx).drain(0)]
        self.assertEqual(got[:3], data, f"{code}: bytes")
        self.assertTrue(rx.sms[0].irq_flags[0] and not rx.sms[0].irq_flags[1], f"{code}: CRC")

    def test_fm0(self):
        self.check("fm0", [0x01])

    def test_diff_manchester(self):
        self.check("diff_manchester", [0x01])

    def test_miller_with_a_sync_word(self):
        self.check("miller", [0x00, 0x5A], 0x5A)


class RunEndOfFrame(unittest.TestCase):
    """Transition codes: > RUN + 2 half-bits at one level end the frame, drop a partial bit, and
    re-arm for the next frame; rx_idle becomes 1 after 4H ticks without a channel A edge."""

    def test_run_ends_frame_and_rearms(self):
        chip = Chip(2)
        Host(chip).load(0, assemble("""
            .tick_a 0
            .pau code=manchester half=512
                set pau_ctl, rx
            end:
                jmp end
        """))
        chip.reg_write(0, CTRL, 1)
        chip.step(4)
        self.assertEqual(chip.sms[0]._pau_status(1), 1, "rx_idle before first edge")

        # Frame 1: Manchester bit 1 (0->1 at t0), then idle high (> 2 half-bits = 1024 ticks)
        # Frame 2: Manchester bit 0 (1->0 at t0 + 4096) after re-arming!
        t0 = chip.now + 256
        edges = [(t0, 1), (t0 + 4096, 0)]
        lvl = 0
        for _ in range(35):
            due = [e for e in edges if chip.now - 256 < e[0] <= chip.now]
            for inst, lv in due:
                chip.edges_in.append((inst, 0, lv))
                lvl = lv
            chip.pin_in = lvl
            chip.step()
            if chip.now == t0 + 512 + 512:
                self.assertEqual(chip.sms[0]._pau_status(1), 0, "active after edge")
        self.assertEqual(list(chip.sms[0].rx_queue), [1, 0], "decoded bit 1, re-armed after run, decoded bit 0")
        self.assertTrue(chip.sms[0].rx_armed)
        self.assertEqual(chip.sms[0]._pau_status(1), 1, "rx_idle after 4H without edges")


class PauErrors(unittest.TestCase):
    """RX errors and TX abort."""

    TX = """
        .timed_out 0
        .pau code=nrz half=512
            set pins, 1
            set pindirs, 1
            set pau_ctl, tx
        loop:
            out pins, 16 auto
            jmp loop
    """

    def loop(self, rx_src: str, words: list[int], clocks: int = 400) -> Chip:
        tx, rx = Chip(2), Chip(2)
        Host(tx).load(0, assemble(self.TX))
        Host(rx).load(0, assemble(rx_src))
        tx.bus.out = 1
        rx.pin_in = 1
        rx.step(4)                                                   # bus idling high before start
        tx.reg_write(0, CTRL, 1)
        rx.reg_write(0, CTRL, 1)
        wire_chips(tx, rx, clocks, tx_words=words, idle_level=1)
        return rx

    def test_stuff_error(self):
        src = ".tick_a 0\n.pau code=nrz half=512 stuff=5\nset pau_ctl, rx|stuff\nend: jmp end"
        self.assertEqual(self.loop(src, [0x003E, 0], 120).sms[0]._pau_status(6), 0, "stuffed 0 found")
        self.assertEqual(self.loop(src, [0x007E, 0], 120).sms[0]._pau_status(6), 1, "sixth 1")

    def test_flag_arrives_whole_and_crc_reset_clears(self):
        rx = self.loop("""
            .tick_a 0
            .pau code=nrz half=512 stuff=5
            .push_thresh 8
                set pau_ctl, rx|stuff
                in pins, 8 auto
                in pins, 8 auto
                mov x, status
                pau crc_reset
                mov y, status
            end:
                jmp end
        """, [0x7E00, 0x0001], 300)
        got = [w >> 8 for w in Host(rx).drain(0)]
        self.assertEqual(got, [0x00, 0x7E])
        self.assertEqual((rx.sms[0].x >> 14 & 1, rx.sms[0].y >> 14 & 1), (1, 0))

    def test_overrun(self):
        src = ".tick_a 0\n.pau code=nrz half=512\nset pau_ctl, rx\nend: jmp end"
        rx = self.loop(src, [0xAAAA, 0xAAAA], 40)
        self.assertEqual((len(rx.sms[0].rx_queue) < 16, rx.sms[0]._pau_status(7)), (True, 0))
        rx = self.loop(src, [0xAAAA, 0xAAAA], 200)
        self.assertEqual((len(rx.sms[0].rx_queue), rx.sms[0]._pau_status(7)), (16, 1))

    def test_tx_abort(self):
        sm = StateMachine(assemble("""
            .pau code=nrz half=1024
            .unit 8
                set pins, 1
                set pindirs, 1
                set pau_ctl, tx
                out pins, 8
                out pins, 8
                time now + 8
                wait until t
                pau tx_abort
            end:
                jmp end
        """))
        sm.osr, sm.osr_count = 0, 0
        for _ in range(8):
            sm.step()
        self.assertEqual((sm.pins & 1, len(sm.tx_queue) > 8), (0, True), "sending")
        for _ in range(10):
            sm.step()
        self.assertEqual((sm.pins & 1, len(sm.tx_queue), sm.pau_ctl & 1, sm._pau_status(0)),
                         (1, 0, 0, 1), "queue gone, TX off, pin back to latch")


class HalfBits(unittest.TestCase):
    """Transition codes: interval between edges rounds to nearest whole half-bits, tie -> fewer."""

    def received(self, gaps: list[int], h: int = 512) -> list[int]:
        chip = Chip(2)
        Host(chip).load(0, assemble(f"""
            .tick_a 0
            .pau code=manchester half={h}
            .push_thresh 8
                set pau_ctl, rx
            .wrap_target
                in pins, 1 auto
            .wrap
        """))
        chip.reg_write(0, CTRL, 1)
        chip.step(4)
        t = chip.now + 256
        edges = [t]
        for g in gaps:
            t += g
            edges.append(t)
        lvl = 0
        end_t = t + 6 * h
        while chip.now <= end_t:
            due = [e for e in edges if chip.now - 256 < e <= chip.now]
            for e in due:
                lvl ^= 1
                chip.edges_in.append((e, 0, lvl))
            chip.pin_in = lvl
            chip.step()
        sm = chip.sms[0]
        bits = []
        for w in Host(chip).drain(0):
            b = w >> 8
            bits += [b >> i & 1 for i in range(8)]
        return bits + [sm.isr >> (16 - sm.isr_count + i) & 1 for i in range(sm.isr_count)]

    def test_nearest_whole_half_bits_and_exact_tie(self):
        h = 512
        # Manchester 1 1 0 0 1 0 from idle low: gaps H, H, 2H, H, H, 2H, 2H
        self.assertEqual(self.received([h, h, 2 * h, h, h, 2 * h, 2 * h], h), [1, 1, 0, 0, 1, 0])
        # Jittered by +-H/8
        j = h // 8
        self.assertEqual(self.received([h + j, h - j, 2 * h - j, h + j, h - j, 2 * h + j, 2 * h - j], h),
                         [1, 1, 0, 0, 1, 0])
        # Exact tie 1.5H (= 768) rounds to 1 half-bit (fewer); 1.5H + 2 rounds to 2 half-bits
        # Bit 1 (0->1), gap=768 (1 half -> bit 1 starts at 0, then mid-bit 0->1 -> bit 1)
        self.assertEqual(self.received([768, 512], h)[:2], [1, 1], "tie 1.5H -> 1 half-bit")
        # Bit 1 (0->1), gap=772 (2 halves -> bit 0 starts at 1, mid-bit 1->0 -> bit 0)
        self.assertEqual(self.received([772, 1024], h)[:2], [1, 0], "above 1.5H -> 2 half-bits")


class BitClock(unittest.TestCase):
    """Master PAU TX with PIN2=clock into slave PAU RX/TX with EXT=1 (channel B) in all 4 SPI modes."""

    TX = """
        .out_pins 0
        .timed_out 0, 1
        .pau code=nrz half=1280 pin2=clock cpol={cpol} cpha={cpha}
        .shift_out left
            set pins, {idle}
            set pindirs, 3
            set pau_ctl, tx
            pull block
            out pins, 16
        end:
            jmp end
    """
    RX = """
        .tick_a 0
        .tick_b 1
        .out_pins 4
        .set_pins 4 1
        .pau code=nrz ext cpol={cpol} cpha={cpha}
        .shift_in left
        .shift_out left
        .push_thresh 16
            set pindirs, 1
            pull block
            set pau_ctl, tx|rx
            out pins, 16
            in pins, 16 auto
        end:
            jmp end
    """

    def test_spi_modes(self):
        for mode in range(4):
            cpol, cpha = mode >> 1, mode & 1
            with self.subTest(mode=mode):
                tx, rx = Chip(2), Chip(2)
                Host(tx).load(0, assemble(self.TX.format(cpol=cpol, cpha=cpha, idle=cpol << 1)))
                Host(rx).load(0, assemble(self.RX.format(cpol=cpol, cpha=cpha)))
                tx.bus.out = cpol << 1
                rx.pin_in = cpol << 1
                rx.step(4)
                Host(tx).push(0, [0xC35A])
                Host(rx).push(0, [0x9E17])
                rx.reg_write(0, CTRL, 1)
                rx.step(10)                                          # slave queues its answer first
                tx.reg_write(0, CTRL, 1)
                clk_prev = cpol
                sampled = []
                rx_lvl = cpol << 1
                for _ in range(300):
                    tx.step()
                    for inst, pin, val, oe in tx.edges_out:
                        if pin in (0, 1) and oe:
                            if pin == 1 and val != clk_prev:
                                if val == (cpol == cpha):
                                    sampled.append(rx.pins[0] >> 4 & 1)
                                clk_prev = val
                            rx.edges_in.append((rx.now, pin, val))
                            if val:
                                rx_lvl |= 1 << pin
                            else:
                                rx_lvl &= ~(1 << pin)
                    rx.pin_in = rx_lvl
                    rx.step()
                self.assertEqual(Host(rx).drain(0), [0xC35A], "data in on channel B clock")
                self.assertEqual(sum(b << (15 - i) for i, b in enumerate(sampled[:16])), 0x9E17,
                                 "answer out on channel B clock")
                self.assertEqual(tx.pins[0] >> 1 & 1, cpol, "clock idles at CPOL")


class Monitor(unittest.TestCase):
    """PAU line monitor: compares TX bit at end of first half (or EXT sampling edge) against
    channel A; mismatch sets sticky bit_err (PAU status 12), releases pins and discards queue."""

    def test_monitor_bit_error_and_recovery(self):
        chip = Chip(2)
        Host(chip).load(0, assemble("""
            .tick_a 0
            .out_pins 0
            .set_pins 0 1
            .open_drain 0
            .pau code=nrz half=512
                set pins, 1
                set pindirs, 1
                pull block
                set pau_ctl, tx|monitor
                out pins, 8
            end:
                jmp end
        """))
        chip.tx_push(0, 0xFF)                                        # sends 1s (open-drain releases)
        chip.reg_write(0, CTRL, 1)
        # Bus pulled low externally (wired-AND collision with dominant 0!)
        chip.pin_in = 0
        chip.step(30)
        sm = chip.sms[0]
        self.assertTrue(sm.tx_bit_err)
        self.assertEqual(sm._pau_status(12), 1, "PAU status 12 = bit_err")
        self.assertFalse(sm.tx_drives, "PAU went quiet")
        self.assertEqual(len(sm.tx_queue), 0, "queued bits discarded")

        # Turning TX off then back on clears bit_err
        sm._set_pau_ctl(0)
        sm._set_pau_ctl(1)
        self.assertFalse(sm.tx_bit_err)

    def test_monitor_passes_when_bus_matches(self):
        chip = Chip(2)
        Host(chip).load(0, assemble("""
            .tick_a 0
            .out_pins 0
            .set_pins 0 1
            .pau code=nrz half=512
                set pins, 0
                set pindirs, 1
                pull block
                set pau_ctl, tx|monitor
                out pins, 8
            end:
                jmp end
        """))
        chip.tx_push(0, 0xA5)
        chip.reg_write(0, CTRL, 1)
        for _ in range(60):
            chip.pin_in = chip.pins[0] & 1
            chip.step()
        self.assertFalse(chip.sms[0].tx_bit_err)


class LineStates(unittest.TestCase):

    def test_four_values_of_two_pins(self):
        sm = StateMachine(assemble("jmp 0\n"), in_base=6)
        for v in range(4):
            sm.gpio_in = (v & 1) << 6 | (v >> 1) << 7
            self.assertEqual([sm._pau_status(8 + k) for k in range(4)],
                             [int(k == v) for k in range(4)], f"in_base + 1, in_base = {v:02b}")

    def test_complement_on_pin2(self):
        sm = StateMachine(assemble("""
            .out_pins 2
            .set_pins 2 2
            .pau code=nrz half=512 pin2=complement
                set pindirs, 3
                set pau_ctl, tx
                pull block
                out pins, 8
            end:
                jmp end
        """))
        sm.tx_fifo.append(0b10110010)
        for _ in range(40):
            sm.step()
            if sm.tx_drives:
                self.assertEqual(sm.pins >> 3 & 1, 1 - (sm.pins >> 2 & 1))


if __name__ == "__main__":
    unittest.main()
