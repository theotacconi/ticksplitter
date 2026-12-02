"""chip.py - Reference model of the whole Ticksplitter chip (ISA v1, HOST.md): N state machines
sharing the pins, chip-wide timebase `now`, timed inputs (two-bank capture, reference line,
calibration and raw mode), timed outputs, and the host SPI interface.

    chip = Chip(n_sm=2)
    chip.spi(header(OP_REG_WR, 0, CTRL), [0b01])    # run SM 0 (host.Host loads programs)
    chip.step()                                     # one clock (256 ticks)
"""

from __future__ import annotations

import collections
import math
from typing import Sequence

from asm import IMEM_WORDS
from emu import (
    CLK_TICKS, PIN_ALL, PIN_BITS, TICK_MASK,
    PinBus, StateMachine, pad_outputs,
)

# Registers of an SM (HOST.md)
STATUS, WRAP, _RSV02, PINBASE, PIN_MASK, MISC, _RSV06, COND_CFG = range(8)
COND_CFG01, COND_CFG23, PAU_MODE, CRC_CFG, CRC_POLY_LO, CRC_POLY_HI, CRC_RES_LO, CRC_RES_HI = range(8, 16)
(IRQ, PC, X, Y, ISR, OSR, COUNTS, COND01, COND23, CRC_LO, CRC_HI, SM_STATUS, FIFO_LEVEL,
 IRQ_MASK) = range(16, 30)
(PAU_CODE, PAU_CFG, FIFO_SPLIT, UNIT, TICK_PINS, OUT_TIMED,
 PAU_HALF_LO, PAU_HALF_HI, T_LO, T_HI, E_LO, E_HI, SHARE, LEAD, QMAX) = range(0x30, 0x3F)

# Chip registers (HOST.md)
(CTRL, GPIO, PINS, PINS_OE, PINS_IN, IRQ_SUM, ID, PADS_OUT, PADS_IN, PADS_BIDIR,
 TICK_CFG, REF_RISE, REF_FALL, NOW_LO, NOW_HI, PIN_INV) = range(0x20, 0x30)

# SPI commands
OP_NOP, OP_REG_WR, OP_REG_RD, OP_TX_PUSH, OP_RX_POP, OP_IMEM_WR, OP_IMEM_RD = 0, 2, 3, 4, 5, 6, 7

ISA_VERSION = 1
PAU_MODE_BITS, PAU_CFG_BITS, CRC_CFG_BITS = 0x0FFF, 0x0003, 0x007F
TICK_PINS_BITS, OUT_TIMED_BITS = 0x1F1F, 0x1F1F
SHARE_BITS, SHARE_SM0 = 0x01FF, 0x01FF  # SHARE: [3:0] issue slots, [8:4] PAU, lines 0, 1, placers 0, 1
TAP_TYP = 68.3e-12 * 256 * 50e6         # typical tap delay in ticks (68.3 ps at 50 MHz)
REF_RESET = 0x9100                      # 145 taps in Q8.8 (ISA.md, Timed inputs)
GAIN_RESET = 770                        # TICK_CFG[15:6]: placer taps per reference tap * 512

# Pads of the 16 pin positions (HOST.md, Pins), Tiny Tapeout chip: pin k = uio[k] (k < 8), pin 8 + k
# = uo_out[k] out, ui_in[k] in; uo_out[1:0] and ui_in[2:0] belong to the host.
TT_PADS = (0xFCFF, 0xF8FF, 0x00FF)      # pins with an output pad, with an input pad, bidirectional


def _cal_factor(ref: int) -> int:
    """Calibration factor R = min(floor(2^26 / (REF + 384)), 4095) (ISA.md, Timed inputs)."""
    return min((1 << 26) // (ref + 384), 4095)


def placer_factor(ref_rise: int, ref_fall: int, gain: int) -> int:
    """G = ((REF_RISE + REF_FALL + 768) * gain + 2^13) >> 14 (ISA.md, Timed outputs)."""
    return ((ref_rise + ref_fall + 768) * gain + (1 << 13)) >> 14


def placer_sel(f: int, g: int) -> int:
    """The select of an edge placer for an edge f = T[7:0] ticks into its clock (ISA.md, Timed
    outputs): n = min((f * G + 2^10) >> 11, 511) taps, n >> 4 coarse groups of 16 and
    (4 (n & 15) + 2) // 5 fine taps (each 5/4 of a coarse one)."""
    n = min((f * g + (1 << 10)) >> 11, 511)
    return (n & ~15) | (4 * (n & 15) + 2) // 5


def sm_register(sm: StateMachine, addr: int, irq_mask: int) -> int:
    """Register `addr` (0x01..0x1F, 0x30..0x3F, HOST.md) of an SM; reserved ones and COND_CFG
    read 0."""
    c = sm.cond_cfg
    regs = {
        WRAP: lambda: sm.wrap_top << 8 | sm.wrap_bottom,
        PINBASE: lambda: sm.set_count << 12 | sm.set_base << 8 | sm.out_base << 4 | sm.in_base,
        PIN_MASK: lambda: sm.pin_mask,
        MISC: lambda: (sm.pull_thresh << 12 | sm.push_thresh << 8 | sm.strict << 2
                       | sm.shift_out_right << 1 | sm.shift_in_right),
        COND_CFG01: lambda: c[1] << 8 | c[0],
        COND_CFG23: lambda: c[3] << 8 | c[2],
        PAU_MODE: lambda: sm.pau_mode,
        PAU_CODE: lambda: sm.pau_code,
        PAU_CFG: lambda: sm.pau_cfg,
        FIFO_SPLIT: lambda: sm.fifo_split_cfg,
        UNIT: lambda: sm.unit,
        TICK_PINS: lambda: sm.tick_pins,
        OUT_TIMED: lambda: sm.out_timed,
        PAU_HALF_LO: lambda: sm.H & 0xFFFF,
        PAU_HALF_HI: lambda: sm.H >> 16,
        T_LO: lambda: sm.T & 0xFFFF,
        T_HI: lambda: sm.T >> 16,
        E_LO: lambda: sm.E & 0xFFFF,
        E_HI: lambda: sm.E >> 16,
        LEAD: lambda: sm.lead,
        QMAX: lambda: sm.qmax,
        CRC_CFG: lambda: sm.crc_cfg,
        CRC_POLY_LO: lambda: sm.crc_poly & 0xFFFF,
        CRC_POLY_HI: lambda: sm.crc_poly >> 16,
        CRC_RES_LO: lambda: sm.crc_res & 0xFFFF,
        CRC_RES_HI: lambda: sm.crc_res >> 16,
        IRQ: lambda: sum(int(f) << i for i, f in enumerate(sm.irq_flags)),
        PC: lambda: sm.pc,
        X: lambda: sm.x,
        Y: lambda: sm.y,
        ISR: lambda: sm.isr,
        OSR: lambda: sm.osr,
        COUNTS: lambda: sm.osr_count << 8 | sm.isr_count,
        COND01: lambda: sm.cond[1] << 8 | sm.cond[0],
        COND23: lambda: sm.cond[3] << 8 | sm.cond[2],
        CRC_LO: lambda: sm.crc & 0xFFFF if sm.owned & 1 else 0,     # no PAU: 0
        CRC_HI: lambda: sm.crc >> 16 if sm.owned & 1 else 0,
        SM_STATUS: lambda: sm.status_word(),
        FIFO_LEVEL: lambda: sm.rx_level << 8 | sm.tx_level,
        IRQ_MASK: lambda: irq_mask,
    }
    return regs[addr]() & 0xFFFF if addr in regs else 0


def header(op: int, sm: int = 0, addr: int = 0) -> int:
    """16-bit SPI header (HOST.md)."""
    return (op & 7) << 13 | (sm & 3) << 11 | (addr & 0x3F)


class Chip:
    """Ticksplitter chip: SMs, shared pins, timed I/O, reference line, host registers."""

    # What the placers do not do as the model does, counted over every chip (WRITEUP.md, Limits);
    # programs/report.py requires none of them:
    #   "back to back": placed edges (1..255 ticks into a clock) on one pin in two consecutive
    #       clocks: the select changes between two non-zero values while the line still holds
    #       the level before last, and the mux can glitch;
    #   "held": a change on the clock, untimed, the clock after a placed edge on that pin: the
    #       select is held for that clock (src/ticksplitter.v), so the change lands up to a
    #       clock late;
    #   "enable": a timed pin's direction turns on as its level changes on the clock: the enable
    #       is on the clock, the level comes through the line, so the old level shows for the
    #       line's delay (open drain: only when the level rises, a release); and on an open-drain
    #       pin without a placer, direction and level turning on together or off together (its
    #       enable is two flip-flops' AND: the one that moves first can pull the line low);
    #   "shared": a timed write and a PAU edge on one pin in one clock at different delays: the
    #       placer has one select, the timed write's (src/ticksplitter.v), while the pin shows the
    #       PAU's level.
    hazards: collections.Counter = collections.Counter()

    def __init__(self, n_sm: int = 2, fifo_depth: int = 4, spi_word_clocks: int = 96,
                 pads: tuple[int, int, int] = TT_PADS, tap: float = TAP_TYP) -> None:
        """spi_word_clocks: clocks a 16-bit SPI word takes (SCLK = clk / 6: 96). pads: masks of
        the pins with an output pad, an input pad, and both on one bidirectional line. tap: tap
        delay of the ideal delay lines in ticks."""
        self._placed_last: set[int] = set()     # pins with a placed edge last clock
        self._levels_last = (0, 0)               # (latch value ^ PIN_INV, direction) last clock
        assert n_sm in (1, 2, 4), "1, 2 or 4 SMs (CTRL has 4 bits per field)"
        self.bus = PinBus()
        self.sms = [StateMachine(bus=self.bus, index=i, fifo_depth=fifo_depth, buffer=True)
                    for i in range(n_sm)]
        for sm in self.sms:
            sm.peer = self.sms[sm.index ^ 1] if sm.index ^ 1 < n_sm else None
        self.irq_mask = [0xFF] * n_sm
        self.spi_word_clocks = spi_word_clocks
        self.pads_out, self.pads_in, self.pads_bidir = pads
        self.tap = tap
        self.share = [SHARE_SM0 if i == 0 else 0 for i in range(n_sm)]
        self._resolve_share()
        self.en = 0
        self.stepping = 0               # CTRL STEP: SM i runs for one clock
        self.spi_sm = 0                 # the SM of the last SPI transaction (the header's MISO)
        self.now = 0                    # 32-bit ticks (256 * clocks since chip reset, mod 2^32)
        self.cycle = 0
        self._now_hi_snap = 0

        # Timed input capture and reference line (ISA.md, Timed inputs)
        self.tick_cfg = GAIN_RESET << 6  # bit 0: raw mode; 15:6 the placers' gain
        self.ref_rise = REF_RESET
        self.ref_fall = REF_RESET
        self._ref_rise_sum = 0
        self._ref_fall_sum = 0
        self._r_rise = _cal_factor(REF_RESET)
        self._r_fall = _cal_factor(REF_RESET)
        self.placer_g = placer_factor(REF_RESET, REF_RESET, GAIN_RESET)
        self._r_pending: tuple[int, int, int, int] | None = None   # (activate, r_rise, r_fall, g)

        self.pin_in = 0                 # levels at the input pads at `now`, bit = pin
        self.edges_in: list[tuple[float | int, int, int]] = []  # (instant, pin, level) in (now-256, now]
        self.launches: dict[int, tuple[int, int | None]] = {}
        self.delivered: list = []
        self.edges_out: list[tuple[int, int, int, int]] = []    # (instant, pin, value, oe) in [now, now+256)
        self._prev_pin_in = 0
        self._pad_level = [0] * PIN_BITS
        self._deliv_level = [0] * PIN_BITS
        self._deferred: list[list[tuple[float | int, int]]] = [[] for _ in range(PIN_BITS)]
        # Pending captured bank events keyed by delivery `now`: list of (bank, pin, close, k, level)
        self._pipe: dict[int, list[tuple[int, int, int, int, int]]] = {}
        self._sync = [0, 0]             # 2-flip-flop input synchronizer: gpio_in of 2 clocks ago

        # Pad state tracking for chip.pins (at `now`) and chip.edges_out (over [now, now + 256))
        self._timed_pre_mask = 0
        self._timed_pre_val = 0
        self._end_pins = self.pins

    # ------------------------------------------------------------------ clock and pins

    @property
    def gpio_in(self) -> int:
        """What the SMs see: the input pins two clocks ago (synchronizer)."""
        return self._sync[0]

    def _capture_inputs(self) -> None:
        """Capture input pad edges in (now - 256, now] into the two-bank delay lines."""
        now = self.now
        tap = self.tap
        cur_in = self.pin_in & self.pads_in
        prev_in = self._prev_pin_in
        self._prev_pin_in = cur_in

        by_pin: list[list[tuple[float, float | int, int]]] = [[] for _ in range(PIN_BITS)]
        has_entry = 0
        for instant, pin, level in self.edges_in:
            if not (0 <= pin < PIN_BITS and (self.pads_in >> pin & 1)):
                continue
            has_entry |= 1 << pin
            age = (now - instant) % 0x100000000
            by_pin[pin].append((256.0 - age, instant, level & 1))
        self.edges_in.clear()

        changed = (cur_in ^ prev_in) & ~has_entry
        for pin in range(PIN_BITS):
            if changed >> pin & 1:
                by_pin[pin].append((256.0, now, cur_in >> pin & 1))

        close1 = (now - 128) & TICK_MASK        # high half of clock n - 1: delivered at now + 256
        close0 = now                            # low half of clock n:      delivered at now + 512
        deliv1 = (now + CLK_TICKS) & TICK_MASK
        deliv0 = (now + 2 * CLK_TICKS) & TICK_MASK

        for pin in range(PIN_BITS):
            if not (self.pads_in >> pin & 1):
                continue
            raw_edges = sorted(by_pin[pin], key=lambda item: item[0])
            # Partition real level transitions into bank 1 (age in [128+tap, 256)),
            # bank 0 (age in [tap, 128+tap)), and deferred to next bank 1 (age in [0, tap)).
            b1: list[tuple[float, int]] = []
            for def_inst, def_lvl in self._deferred[pin]:
                d1 = (close1 - def_inst) % 0x100000000
                b1.append((d1, def_lvl))
            self._deferred[pin].clear()
            b0: list[tuple[float, int]] = []
            lvl = self._pad_level[pin]
            for pos, inst, new_lvl in raw_edges:
                if new_lvl == lvl:
                    continue
                lvl = new_lvl
                age = 256.0 - pos
                if age >= 128.0 + tap:
                    b1.append((age - 128.0, lvl))
                elif age >= tap:
                    b0.append((age, lvl))
                else:
                    self._deferred[pin].append((inst, lvl))
            self._pad_level[pin] = lvl

            if len(b1) & 1:
                d, ev_lvl = b1[-1]
                k = max(0, min(255, int(math.floor(d / tap)) - 1))
                self._pipe.setdefault(deliv1, []).append((1, pin, close1, k, ev_lvl))
            if len(b0) & 1:
                d, ev_lvl = b0[-1]
                k = max(0, min(255, int(math.floor(d / tap)) - 1))
                self._pipe.setdefault(deliv0, []).append((0, pin, close0, k, ev_lvl))

    def _deliver_inputs(self, active: int) -> None:
        """Step 1.2: deliver captured events due at `now` (chip.delivered: what the front ends
        handed over, read-only)."""
        if self._r_pending is not None and self.now == self._r_pending[0]:
            _, self._r_rise, self._r_fall, self.placer_g = self._r_pending
            self._r_pending = None

        # Sync each active SM's channel A base level if it just started or changed channel A pin/enable
        for sm in self.sms:
            if not (active >> sm.index & 1):
                sm._ch_a_pin_tracked = None
                continue
            ch_a = sm.tick_pins & 0xF | (sm.tick_pins >> 4 & (sm.lines > 0)) << 4
            if sm._ch_a_pin_tracked != ch_a:
                sm._ch_a_base_level = self._deliv_level[ch_a & 0xF] if (ch_a >> 4) else 0
                sm._ch_a_pin_tracked = ch_a

        raw_mode = bool(self.tick_cfg & 1)
        events = self._pipe.pop(self.now, ())
        self.delivered = events
        # Bank 0 (low half of clock n-2) before Bank 1 (high half of clock n-2)
        events_sorted = sorted(events, key=lambda e: e[0])
        for bank, pin, close, k, level in events_sorted:
            self._deliv_level[pin] = level
            if raw_mode:
                instant = (bank << 8) | (k & 0xFF)
            else:
                r = self._r_rise if level else self._r_fall
                offset = min(((2 * k + 3) * r + (1 << 11)) >> 12, 128)
                instant = (close - offset) & TICK_MASK
            for sm in self.sms:
                if not (active >> sm.index & 1):
                    continue
                if (sm.tick_pins >> 4 & (sm.lines > 0)) and (sm.tick_pins & 0xF) == pin:
                    sm.deliver_event(0, instant, level)
                if (sm.tick_pins >> 12 & (sm.lines > 1)) and (sm.tick_pins >> 8 & 0xF) == pin:
                    sm.deliver_event(1, instant, level)

    def _advance_reference(self) -> None:
        """End of the clock: the reference line measures a rising and a falling edge 128 ticks
        old; after a window's last clock the sums become REF and the factors follow."""
        kr = self.ref_code
        self._ref_rise_sum += kr
        self._ref_fall_sum += kr
        if (self.now & 0xFFFF) == 0xFF00:
            self.ref_rise = self._ref_rise_sum & 0xFFFF
            self.ref_fall = self._ref_fall_sum & 0xFFFF
            self._ref_rise_sum = 0
            self._ref_fall_sum = 0
            activate = (self.now + 33 * CLK_TICKS) & TICK_MASK   # 32 clocks after the window ends
            self._r_pending = (activate, _cal_factor(self.ref_rise), _cal_factor(self.ref_fall),
                               placer_factor(self.ref_rise, self.ref_fall, self.tick_cfg >> 6))

    @property
    def ref_code(self) -> int:
        """The reference line's code for an edge 128 ticks old (both polarities)."""
        return max(0, min(255, int(math.floor(128.0 / self.tap)) - 1))

    def _update_timed_masks(self) -> None:
        """If multiple SMs target the same pin in OUT_TIMED, the highest-numbered SM wins."""
        claimed = 0
        for sm in reversed(self.sms):
            sm._timed_mask_out = claimed
            for shift in (0, 8):
                if sm.out_timed >> (shift + 4) & (shift // 8 < sm.placers):
                    p = sm.out_timed >> shift & 15
                    if sm.pin_mask >> p & 1:
                        claimed |= 1 << p

    def _commit_outputs(self) -> None:
        """Step 3: commit latch updates at now + 256 and timed-output edges in [now + 256, now + 512)."""
        t_next = (self.now + CLK_TICKS) & TICK_MASK
        self.edges_out = []
        prev_val, prev_oe = self._end_pins

        # Commit clock-edge latches in SM order, program order within each SM
        for sm in self.sms:
            for latch, mask, val in sm._latch_now:
                self.bus.apply(latch, mask, val)
            sm._latch_now.clear()

        # Apply d == 0 timed outputs and PAU TX updates; record pre-edge values for d > 0
        self._timed_pre_mask = 0
        self._timed_pre_val = 0
        delays: set[int] = set()
        self.launches = {}                       # pin -> (delay, level) of its timed edge this
        for sm in self.sms:                      # clock (d = 0: on it) or PAU's placed change
            self.launches.update(sm._timed_edges)  # (level None: released); read-only
            self.launches.update({p: e for p, e in sm._pau_edges.items() if e[0]})
            for p, (d, v) in sm._timed_edges.items():
                if d == 0:
                    self.bus.apply(0, 1 << p, v << p)
                else:
                    self._timed_pre_mask |= 1 << p
                    if self.bus.out >> p & 1:
                        self._timed_pre_val |= 1 << p
                    delays.add(d)
            for p, (d, v) in sm._pau_edges.items():
                if d == 0:
                    if v is None:
                        sm._pau_pin_val.pop(p, None)
                    else:
                        sm._pau_pin_val[p] = v
                else:
                    delays.add(d)
            sm._pau_at_now = dict(sm._pau_pin_val)

        # Pad state at t_next (the new `now`)
        out0 = self.bus.out
        for sm in self.sms:
            out0 = sm.apply_pau_override(out0)
        val0, oe0 = pad_outputs(out0, self.bus.dirs, self.bus.od_mask, self.pads_out, self.pads_bidir,
                                self.bus.inv_mask)
        for p in range(PIN_BITS):
            if ((val0 >> p & 1), (oe0 >> p & 1)) != ((prev_val >> p & 1), (prev_oe >> p & 1)):
                self.edges_out.append((t_next, p, val0 >> p & 1, oe0 >> p & 1))
        cur_val, cur_oe = val0, oe0

        placed, on_clock, timed = set(), set(), set()
        for sm in self.sms:
            placed |= {p for p, (pd, _) in sm._timed_edges.items() if pd}
            placed |= {p for p, (pd, _) in sm._pau_edges.items() if pd}
            on_clock |= {p for p, (pd, _) in sm._timed_edges.items() if not pd}
            timed |= sm._timed_out_pins()
        # the level each placer's line carries (latch ^ PIN_INV), changed on this clock
        level, dirs = out0 ^ self.bus.inv_mask, self.bus.dirs
        level_was, dirs_was = self._levels_last
        moved = {p for p in timed if (level ^ level_was) >> p & 1}
        Chip.hazards["back to back"] += len(placed & self._placed_last)
        Chip.hazards["held"] += len((self._placed_last - placed - on_clock) & moved)
        od = self.bus.od_mask
        for p in range(PIN_BITS):
            if not ((dirs ^ dirs_was) >> p & 1 and (level ^ level_was) >> p & 1):
                continue
            on, up = dirs >> p & 1, level >> p & 1
            if od >> p & 1:                 # open drain: enable = direction AND NOT level
                if on and up or not on and not up and p not in timed:
                    Chip.hazards["enable"] += 1
            elif on and p in timed:
                Chip.hazards["enable"] += 1
        for sm in self.sms:
            for p, (pd, _) in sm._pau_edges.items():
                if p in sm._timed_edges and sm._timed_edges[p][0] != pd:
                    Chip.hazards["shared"] += 1
        self._placed_last = placed
        out_end = out0

        # Intra-clock timed-output edges at exact instants t_next + d (1..255)
        for d in sorted(delays):
            for sm in self.sms:
                for p, (pd, v) in sm._timed_edges.items():
                    if pd == d:
                        self.bus.apply(0, 1 << p, v << p)
                for p, (pd, v) in sm._pau_edges.items():
                    if pd == d:
                        if v is None:
                            sm._pau_pin_val.pop(p, None)
                        else:
                            sm._pau_pin_val[p] = v
            out_d = self.bus.out
            for sm in self.sms:
                out_d = sm.apply_pau_override(out_d)
            val_d, oe_d = pad_outputs(out_d, self.bus.dirs, self.bus.od_mask, self.pads_out, self.pads_bidir,
                                      self.bus.inv_mask)
            t_d = (t_next + d) & TICK_MASK
            for p in range(PIN_BITS):
                if ((val_d >> p & 1), (oe_d >> p & 1)) != ((cur_val >> p & 1), (cur_oe >> p & 1)):
                    self.edges_out.append((t_d, p, val_d >> p & 1, oe_d >> p & 1))
            cur_val, cur_oe = val_d, oe_d
            out_end = out_d
        self._levels_last = (out_end ^ self.bus.inv_mask, dirs)

        for sm in self.sms:
            sm._timed_edges.clear()
            sm._pau_edges.clear()
        self._end_pins = (cur_val, cur_oe)

    def step(self, cycles: int = 1) -> None:
        """Advance `cycles` clocks (ISA.md, Timing within a clock)."""
        for _ in range(cycles):
            self._run_clock()
            self._deliver_inputs(self.en | self.stepping)

    def _run_clock(self) -> None:
        """A clock up to the advance of time; the events due at the next clock (its step 1.2) are
        delivered after it, once the host's writes of this clock have landed: the same state at
        the next clock's step 2 and host reads, and the RTL's order (it queues them at this
        clock's end)."""
        # Step 1.1: 2-FF input synchronizer
        gpio_in = self._sync[0]
        self._sync = [self._sync[1], self.pin_in & self.pads_in]
        # Capture pad edges in (now - 256, now]
        self._capture_inputs()
        active = self.en | self.stepping
        self._update_timed_masks()

        # Snapshot clock-start inputs and peer IRQ flags
        for sm in self.sms:
            sm.now = self.now
            sm.gpio_in = gpio_in
            sm.peer_irq_flags = list(sm.peer.irq_flags) if sm.peer else [False] * 8

        # Step 2: each enabled (or stepping) SM in parallel
        for sm in self.sms:
            if active >> sm.index & 1:
                sm.turn = self.slot_owner[self.now >> 8 & 3] == sm.index
                sm.step()
                if sm.turn:
                    self.stepping &= ~(1 << sm.index)
        for sm in self.sms:
            sm.end_clock()

        # Step 3: pin latches and timed outputs at now + 256 (and edges in [now + 256, now + 512))
        self._commit_outputs()

        # Step 4: FIFO SRAM data paths (every SM, enabled or not)
        for sm in self.sms:
            sm.buffer_clock()
        self._advance_reference()

        # Step 5: advance chip time
        self.now = (self.now + CLK_TICKS) & TICK_MASK
        self.cycle += 1

    @property
    def pins(self) -> tuple[int, int]:
        """(values, output enables) at the output pads at `now`, bit = pin."""
        out = (self.bus.out & ~self._timed_pre_mask) | (self._timed_pre_val & self._timed_pre_mask)
        for sm in self.sms:
            out = sm.apply_pau_override(out, at_now=True)
        return pad_outputs(out, self.bus.dirs, self.bus.od_mask, self.pads_out, self.pads_bidir,
                           self.bus.inv_mask)

    @property
    def pins_after(self) -> tuple[int, int]:
        """`pins` after this clock's placed edges: what delay lines without delay show at `now`."""
        out = self.bus.out
        for sm in self.sms:
            out = sm.apply_pau_override(out)
        return pad_outputs(out, self.bus.dirs, self.bus.od_mask, self.pads_out, self.pads_bidir,
                           self.bus.inv_mask)

    @property
    def host_irq(self) -> int:
        return int(any(self._irq_pending(sm) for sm in self.sms))

    def _irq_pending(self, sm: StateMachine) -> bool:
        """A flag in IRQ_MASK [7:0], RX FIFO not empty with [8], TX FIFO <= 64 words with [9]."""
        m = self.irq_mask[sm.index]
        return (any(f and m >> i & 1 for i, f in enumerate(sm.irq_flags))
                or bool(m >> 8 & 1 and sm.rx_level) or bool(m >> 9 & 1 and sm.tx_level <= 64))

    @property
    def uo_out(self) -> int:
        """Tiny Tapeout uo_out without MISO: pins 10..15 on [7:2], HOST_IRQ on [1]."""
        return (self.pins[0] >> 8 & 0xFC) | self.host_irq << 1

    # ------------------------------------------------------------------ host registers

    def _sm_status_reg(self, sm: StateMachine) -> int:
        return (int(sm.tx_level == 0) | int(not sm.tx_room()) << 1
                | int(sm.rx_level == 0) << 2 | sm._sm_status(7) << 3
                | int(sm.stalled) << 4 | (self.en >> sm.index & 1) << 5
                | int(sm.late) << 6 | int(sm.overrun) << 7 | sm.pc << 8)

    def _resolve_share(self) -> None:
        """Each slot and resource to the highest SM that claims it (HOST.md, SHARE)."""
        self.slot_owner = [max((i for i, s in enumerate(self.share) if s >> k & 1), default=None)
                           for k in range(4)]
        for sm in self.sms:
            sm.owned = sum(1 << b for b in range(5)
                           if max((i for i, s in enumerate(self.share) if s >> (4 + b) & 1),
                                  default=None) == sm.index)

    def reg_read(self, n: int, addr: int) -> int:
        if 0x20 <= addr < 0x30:
            return self._chip_read(addr)
        sm = self.sms[n]
        if addr == STATUS:
            return self._sm_status_reg(sm)
        if addr == SHARE:
            return self.share[n]
        return sm_register(sm, addr, self.irq_mask[n])

    def reg_write(self, n: int, addr: int, val: int) -> None:
        val &= 0xFFFF
        if 0x20 <= addr < 0x30:
            return self._chip_write(addr, val)
        sm = self.sms[n]
        stopped = not (self.en >> n & 1)
        if addr == WRAP:
            sm.wrap_bottom, sm.wrap_top = val & 0xFF, val >> 8 & 0xFF
        elif addr == PINBASE:
            sm.in_base, sm.out_base = val & 15, val >> 4 & 15
            sm.set_base, sm.set_count = val >> 8 & 15, val >> 12 & 7
        elif addr == PIN_MASK:
            sm.pin_mask = val
        elif addr == MISC:
            sm.shift_in_right, sm.shift_out_right = bool(val & 1), bool(val >> 1 & 1)
            sm.strict = bool(val >> 2 & 1)
            sm.push_thresh, sm.pull_thresh = val >> 8 & 0xF, val >> 12 & 0xF
        elif addr == COND_CFG:
            sm.cond_cfg[val >> 8 & 3] = val & 0xFF
        elif addr == PAU_MODE:
            sm.pau_mode = val & PAU_MODE_BITS
        elif addr == PAU_CODE:
            sm.pau_code = val & 0xFFFF
        elif addr == PAU_CFG:
            sm.pau_cfg = val & PAU_CFG_BITS
        elif addr == FIFO_SPLIT:
            sm.fifo_split_cfg = val & 0x1F
        elif addr == UNIT:
            sm.unit = val & 0xF
        elif addr == TICK_PINS:
            sm.tick_pins = val & TICK_PINS_BITS
        elif addr == OUT_TIMED:
            sm.out_timed = val & OUT_TIMED_BITS
        elif addr == PAU_HALF_LO:
            sm.H = (sm.H & 0xFFFF0000) | val
        elif addr == PAU_HALF_HI:
            sm.H = (sm.H & 0x0000FFFF) | (val << 16)
        elif addr == CRC_CFG:
            sm.crc_cfg = val & CRC_CFG_BITS
        elif addr == CRC_POLY_LO:
            sm.crc_poly = sm.crc_poly & 0xFFFF0000 | val
        elif addr == CRC_POLY_HI:
            sm.crc_poly = sm.crc_poly & 0xFFFF | val << 16
        elif addr == CRC_RES_LO:
            sm.crc_res = sm.crc_res & 0xFFFF0000 | val
        elif addr == CRC_RES_HI:
            sm.crc_res = sm.crc_res & 0xFFFF | val << 16
        elif addr == IRQ:                           # clear, then set
            for i in range(8):
                if val >> i & 1:
                    sm.irq_flags[i] = False
                if val >> (8 + i) & 1:
                    sm.irq_flags[i] = True
        elif addr == IRQ_MASK:
            self.irq_mask[n] = val & 0x3FF
        elif addr == SHARE:
            self.share[n] = val & SHARE_BITS
            self._resolve_share()
        elif stopped and addr == PC:
            sm.pc = val % IMEM_WORDS
        elif stopped and addr == X:
            sm.x = val
        elif stopped and addr == Y:
            sm.y = val
        elif stopped and addr == ISR:
            sm.isr = val
        elif stopped and addr == OSR:
            sm.osr = val
        elif stopped and addr == COUNTS:
            sm.isr_count, sm.osr_count = min(val & 0x1F, 16), min(val >> 8 & 0x1F, 16)
        elif stopped and addr == T_LO:
            sm.T = (sm.T & 0xFFFF0000) | val
            sm.passed = False
        elif stopped and addr == T_HI:
            sm.T = (sm.T & 0x0000FFFF) | (val << 16)
            sm.passed = False

    def _chip_read(self, addr: int) -> int:
        if addr == CTRL:
            return self.en
        if addr == GPIO:
            return self.bus.od_mask
        if addr in (PINS, PINS_OE):                      # a timed output's after its edge
            out = self.bus.out
            for sm in self.sms:
                out = sm.apply_pau_override(out)
            return pad_outputs(out, self.bus.dirs, self.bus.od_mask, self.pads_out,
                               self.pads_bidir, self.bus.inv_mask)[addr - PINS]
        if addr == PINS_IN:
            return self.gpio_in
        if addr == IRQ_SUM:
            return sum(int(self._irq_pending(sm)) << sm.index for sm in self.sms)
        if addr == ID:
            return ISA_VERSION << 12 | len(self.sms) << 8 | 0x54
        if addr in (PADS_OUT, PADS_IN, PADS_BIDIR):
            return (self.pads_out, self.pads_in, self.pads_bidir)[addr - PADS_OUT]
        if addr == TICK_CFG:
            return self.tick_cfg
        if addr == REF_RISE:
            return self.ref_rise
        if addr == REF_FALL:
            return self.ref_fall
        if addr == NOW_LO:
            self._now_hi_snap = self.now >> 16
            return self.now & 0xFFFF
        if addr == NOW_HI:
            return self._now_hi_snap
        if addr == PIN_INV:
            return self.bus.inv_mask
        return 0

    def _chip_write(self, addr: int, val: int) -> None:
        if addr == CTRL:
            mask = (1 << len(self.sms)) - 1
            self.en = val & mask
            for sm in self.sms:
                if val >> (4 + sm.index) & 1:
                    sm.reset()
            self.stepping |= val >> 8 & mask & ~self.en
        elif addr == GPIO:
            self.bus.od_mask = val
        elif addr == TICK_CFG:
            self.tick_cfg = val & 0xFFC1
        elif addr == PIN_INV:
            self.bus.inv_mask = val

    # ------------------------------------------------------------------ FIFOs and IMEM

    def tx_push(self, n: int, word: int) -> bool:
        return self.sms[n].tx_write(word)

    def rx_pop(self, n: int) -> int:
        word = self.sms[n].rx_read()
        return 0 if word is None else word

    def _imem_free(self, n: int) -> bool:
        """The host has SM n's IMEM port while the SM is stopped and not stepping (HOST.md,
        CTRL)."""
        if self.stepping >> n & 1:
            raise RuntimeError(f"IMEM access to SM {n} during a STEP (HOST.md, CTRL)")
        return not (self.en >> n & 1)

    def imem_write(self, n: int, addr: int, word: int) -> None:
        if self._imem_free(n):
            self.sms[n].memory[addr % IMEM_WORDS] = word & 0xFFFF

    def imem_read(self, n: int, addr: int) -> int:
        """0 while SM n runs: its IMEM port fetches instructions."""
        if not self._imem_free(n):
            return 0
        return self.sms[n].memory[addr % IMEM_WORDS]

    # ------------------------------------------------------------------ SPI transaction

    def host(self, op: int, n: int, addr: int = 0, word: int = 0) -> int:
        """One host access, in one clock (ISA.md, Timing within a clock): its reads take the
        state at the clock start (an RX_POP before the SMs and the FIFO moves), its writes land
        at the end, after the SMs' and the FIFO moves. Returns the word read (0 for a write)."""
        sm = self.sms[n]
        value, where = 0, None
        if op == OP_REG_RD:
            value = self.reg_read(n, addr)
        elif op == OP_IMEM_RD:
            value = self.imem_read(n, addr)
        elif op == OP_RX_POP:
            value = self.rx_pop(n)
        elif op == OP_TX_PUSH:
            where = sm.tx_where()
        self._run_clock()
        if op == OP_REG_WR:
            self.reg_write(n, addr, word)
        elif op == OP_IMEM_WR:
            self.imem_write(n, addr, word)
        elif where is not None:
            sm.tx_place(word, where)
        self._deliver_inputs(self.en | self.stepping)
        return value

    def spi(self, hdr: int, words: Sequence[int] = ()) -> list[int]:
        """One SPI transaction (HOST.md): header then a burst of data words, each taking
        spi_word_clocks clocks. A read word is a host access in its first clock, a write one in
        the clock after its last bit; RX_POP pops `Addr` words (0 = 64), later ones read 0;
        IMEM_WR / IMEM_RD take their address in the first data word.
        Returns the MISO words: the header's (the previous transaction's SM), then one per data
        word."""
        op, n, addr = hdr >> 13 & 7, hdr >> 11 & 3, hdr & 0x3F
        n = min(n, len(self.sms) - 1)
        miso = [self._sm_status_reg(self.sms[self.spi_sm])]
        self.spi_sm = n
        pops = (addr or 64) if op == OP_RX_POP else 0
        self.step(self.spi_word_clocks)
        if op in (OP_IMEM_WR, OP_IMEM_RD) and words:        # the first data word: the address
            addr = words[0] % IMEM_WORDS
            miso.append(self._sm_status_reg(self.sms[n]))
            self.step(self.spi_word_clocks)
            words = words[1:]
        for word in words:
            if op == OP_RX_POP and not pops:
                miso.append(0)
                self.step(self.spi_word_clocks)
                continue
            pops -= op == OP_RX_POP
            if op in (OP_REG_RD, OP_RX_POP, OP_IMEM_RD):
                miso.append(self.host(op, n, addr))
                addr += op != OP_RX_POP
                self.step(self.spi_word_clocks - 1)
                continue
            miso.append(self._sm_status_reg(self.sms[n]))
            self.step(self.spi_word_clocks - 1)
            if op in (OP_REG_WR, OP_TX_PUSH, OP_IMEM_WR):
                self.host(op, n, addr, word)
                addr += op != OP_TX_PUSH
            else:
                self.step()
        return miso
