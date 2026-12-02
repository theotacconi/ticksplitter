"""emu.py - Cycle-accurate emulator of one Ticksplitter state machine, ISA v1 (ISA.md).

step() is one clock (256 ticks). In order (ISA.md, Timing within a clock): passed and timed-write
queue head, instruction execution, PAU (TX, RX, monitor, CRC feed), then conditions/peer state.
Traces are concise fixed-width rows, one per clock.
"""

from __future__ import annotations

import argparse
from collections import deque
import struct
from typing import Sequence

import asm
from asm import (
    COND_RESET, CS_GPIO, CS_INBASE, CS_IRQ, CS_PEER, CS_STATUS, CS_XBIT, CS_YBIT,
    CT_FIFO, CT_FLUSH, CT_IRQ, CT_PAU, IMEM_WORDS,
    JC_ALWAYS, JC_XDEC, JC_YDEC,
    OP_ALU, OP_CTRL, OP_IN, OP_JMP, OP_OUT, OP_SET, OP_TIME, OP_WAIT,
    R_ISR, R_NULL, R_OSR, R_PINDIRS, R_PINS, R_SPECIAL, R_X, R_Y,
    disassemble,
)

HEADER = "CYC  | PC  | INSTR                  | T          | X      | Y      | OSR    | ISR    | PIN_IN | STALL"
SEPARATOR = "-----+-----+------------------------+------------+--------+--------+--------+--------+--------+------"

PAU_QUEUE_BITS = 16                 # each PAU queue holds one word
PIN_BITS = 16                       # pin positions (ISA.md, Pins)
PIN_ALL = (1 << PIN_BITS) - 1
OWN_PAU, OWN_ALL = 1, 0x1F         # SHARE[8:4] >> 4: PAU, lines 0, 1, placers 0, 1
SRAM_WORDS = 256                    # the FIFO SRAM: both rings (ISA.md, FIFOs)
SRAM_TX_REFILL, SRAM_TX_STORE, SRAM_RX_STORE, SRAM_RX_FETCH = range(4)   # SRAM port requests
TICK_MASK = 0xFFFFFFFF
CLK_TICKS = 256
TW_QUEUE_DEPTH = 4
EV_QUEUE_DEPTH = 4


def sdiff(a: int, b: int) -> int:
    """Signed 32-bit difference (a - b) mod 2^32."""
    d = (a - b) & TICK_MASK
    return d - 0x100000000 if d & 0x80000000 else d


def at_or_after(a: int, b: int) -> bool:
    """True when instant `a` is at or after `b` mod 2^32 (bit 31 of a - b is 0)."""
    return ((a - b) & 0x80000000) == 0


def after(a: int, b: int) -> bool:
    """True when instant `a` is strictly after `b` mod 2^32."""
    return a != b and ((a - b) & 0x80000000) == 0


def before(a: int, b: int) -> bool:
    """True when instant `a` is strictly before `b` mod 2^32."""
    return a != b and ((b - a) & 0x80000000) == 0


def ceil_clk(t: int) -> int:
    """First rising clock edge (multiple of 256 ticks) at or after `t`."""
    return ((t + 255) & ~255) & TICK_MASK


def _act(action: int, level: int) -> int:
    """A PAU_CODE action on the line: hold, toggle, 0, 1 (ISA.md, Line code)."""
    return (level, level ^ 1, 0, 1)[action]


def _group(v: int, n: int) -> int:
    """Bits of a pin group from base n: they stop at pin 15 (ISA.md, Multiple state machines)."""
    return (v << (n & 15)) & PIN_ALL


def _rev16(v: int) -> int:
    return int(f"{v & 0xFFFF:016b}"[::-1], 2)


class _Stuffer:
    """Run counter for bit stuffing (ISA.md, PAU): after `length` qualifying bits, a stuffed bit."""

    def __init__(self) -> None:
        self.run = 0
        self.last: int | None = None

    def due(self, equal: bool, length: int) -> int | None:
        """Value of the stuffed bit owed now, or None."""
        if self.run < length:
            return None
        return 1 - (self.last or 0) if equal else 0

    def count(self, bit: int, equal: bool) -> None:
        """Account for a bit sent / received (data or stuffed)."""
        if equal:
            self.run = self.run + 1 if bit == self.last else 1
        else:
            self.run = self.run + 1 if bit else 0
        self.last = bit

    def stuffed(self, bit: int, equal: bool) -> None:
        """A stuffed bit went by: after 1s it ends the run, after equal bits it starts one."""
        self.run, self.last = int(equal), bit


class PinBus:
    """Pin output and direction latches, shared by the SMs of a chip (ISA.md, Multiple state
    machines). Writes made during a clock are applied at its end in SM order: the highest SM wins."""

    def __init__(self) -> None:
        self.out = 0
        self.dirs = 0
        self.od_mask = 0
        self.inv_mask = 0

    def apply(self, latch: int, mask: int, value: int) -> None:
        mask &= PIN_ALL
        if latch:
            self.dirs = (self.dirs & ~mask) | (value & mask)
        else:
            self.out = (self.out & ~mask) | (value & mask)


def pad_outputs(out: int, dirs: int, od: int, pads_out: int = PIN_ALL,
                pads_bidir: int = PIN_ALL, inv: int = 0) -> tuple[int, int]:
    """(values, output enables) at the output pads, bit = pin. PIN_INV inverts the driven
    value before open drain; bidirectional pads apply direction and open drain; output-only
    pads always drive."""
    out ^= inv
    only = pads_out & ~pads_bidir
    bidir_out, bidir_oe = out & ~od, dirs & ~(out & od)
    return ((bidir_out & pads_bidir | out & only) & PIN_ALL,
            (bidir_oe & pads_bidir | only) & PIN_ALL)


class StateMachine:
    """Cycle-accurate emulator of one state machine. Standalone it owns its pins and clock; in a
    chip.Chip it shares a PinBus, timebase `now`, and has a peer (ISA.md, Multiple state machines)."""

    def __init__(
        self,
        program: Sequence[int] | None = None,
        fifo_depth: int = 4,
        wrap_bottom: int = 0,
        wrap_top: int | None = None,
        open_drain_mask: int = 0,
        pin_inv: int = 0,
        in_base: int = 0,
        out_base: int = 0,
        set_base: int = 0,
        set_count: int = 5,
        jmp_pin: int | None = None,
        cond_cfg: Sequence[int] | None = None,
        push_thresh: int = 0,
        pull_thresh: int = 0,
        pau_mode: int = 0,
        pau_code: int = 0x00FA,
        pau_cfg: int = 0,
        pau_half: int = 256,
        crc_cfg: int = 0,
        crc_poly: int = 0,
        crc_res: int = 0,
        unit: int = 0,
        tick_pins: int = 0,
        out_timed: int = 0,
        pin_mask: int = PIN_ALL,
        bus: PinBus | None = None,
        index: int = 0,
        buffer: bool = False,
    ) -> None:
        self.memory: list[int] = [0] * IMEM_WORDS
        self.index = index
        self._own_bus = bus is None
        self.bus = bus if bus is not None else PinBus()
        self.pin_mask = pin_mask & PIN_ALL
        self.now = 0                                      # chip-wide timebase (ticks), not reset by CTRL.RESET
        self.turn = True                # the SM issues this clock (Chip.sched: contexts take turns)
        self.min_lead = 1 << 31         # least T - now of a timed write at its issue (statistics)

        # Host configuration (kept across CTRL.RESET)
        self.wrap_bottom = wrap_bottom
        self.wrap_top = wrap_top if wrap_top is not None else IMEM_WORDS - 1
        if open_drain_mask:
            self.bus.od_mask = open_drain_mask & PIN_ALL
        if pin_inv:
            self.bus.inv_mask = pin_inv & PIN_ALL
        self.in_base, self.out_base, self.set_base = in_base, out_base, set_base
        self.set_count = set_count
        self.shift_in_right = True
        self.shift_out_right = True
        self.push_thresh, self.pull_thresh = push_thresh & 0xF, pull_thresh & 0xF
        self.cond_cfg: list[int] = list(cond_cfg if cond_cfg is not None else COND_RESET)
        self.pau_mode, self.crc_cfg = pau_mode & 0x0FFF, crc_cfg & 0x7F
        self.pau_code, self.pau_cfg = pau_code & 0xFFFF, pau_cfg & 0x3
        self.H = pau_half & TICK_MASK
        self._pau_h = self.H                                # H as the PAU reads it this clock
        self.crc_poly, self.crc_res = crc_poly & 0xFFFFFFFF, crc_res & 0xFFFFFFFF
        self.unit = unit & 0xF
        self.tick_pins = tick_pins & 0x1F1F
        self.out_timed = out_timed & 0x1F1F
        self.owned = OWN_ALL            # SHARE[8:4] as the chip resolves it: PAU, lines 0, 1, placers 0, 1
        self.strict = False             # MISC[2]: a timed write that is not on time is dropped
        self._timed_mask_out = 0                          # pins where a higher SM owns OUT_TIMED

        self.fifo_depth = fifo_depth
        self.tx_fifo: deque[int] = deque(maxlen=fifo_depth)     # fronts, next to the SM
        self.rx_fifo: deque[int] = deque(maxlen=fifo_depth)
        self.buffer = buffer                                      # SRAM parts (chip SMs)
        self.tx_back: deque[int] = deque()                        # SRAM rings
        self.rx_back: deque[int] = deque()
        self.tx_in: int | None = None                             # TX IN register
        self.rx_out: int | None = None                            # RX OUT register
        self.tx_flight: int | None = None                         # SRAM reads under way
        self.rx_flight: int | None = None
        self.sram_turn = 0                                        # request served first
        self.fifo_split_cfg = 0                                   # FIFO_SPLIT, applied on RESET
        self.peer: StateMachine | None = None
        self.gpio_in = 0
        self.irq_flags = [False] * 8
        self.peer_irq_flags = [False] * 8                     # the peer's flags at the clock start
        self.peer_irq_writes: list[tuple[int, bool]] = []     # land at the clock end
        self.history: deque[str] = deque(maxlen=15)
        self.edges_out: list[tuple[int, int, int, int]] = []
        self._end_pins = (0, 0)

        if program is not None:
            self.load_program(program)
        if jmp_pin is not None and getattr(program, "pin_slot", None) is not None:
            s = program.pin_slot
            self.cond_cfg[s] = (self.cond_cfg[s] & 0xF0) | (jmp_pin & 15)
        self.reset()

    # ------------------------------------------------------------------ configuration

    @property
    def gpio_out(self) -> int:
        """Pin output latch as at the start of the clock."""
        return self.bus.out & PIN_ALL

    @property
    def pindirs(self) -> int:
        """Pin direction latch as at the start of the clock."""
        return self.bus.dirs & PIN_ALL

    @pindirs.setter
    def pindirs(self, val: int) -> None:
        self.bus.dirs = val & PIN_ALL

    @property
    def open_drain_mask(self) -> int:
        return self.bus.od_mask

    @open_drain_mask.setter
    def open_drain_mask(self, val: int) -> None:
        self.bus.od_mask = val & PIN_ALL

    @property
    def pin_inv(self) -> int:
        return self.bus.inv_mask

    @pin_inv.setter
    def pin_inv(self, val: int) -> None:
        self.bus.inv_mask = val & PIN_ALL

    @property
    def pau_half(self) -> int:
        return self.H

    @pau_half.setter
    def pau_half(self, val: int) -> None:
        self.H = val & TICK_MASK

    @property
    def lines(self) -> int:
        """Timed input lines the SM owns: channel A takes the first, B the second."""
        return (self.owned >> 1 & 1) + (self.owned >> 2 & 1)

    @property
    def placers(self) -> int:
        """Placers the SM owns: timed output 0 takes the first, output 1 the second."""
        return (self.owned >> 3 & 1) + (self.owned >> 4 & 1)

    def _timed_out_pins(self) -> set[int]:
        """Pins configured as timed outputs of this SM (in PIN_MASK, not overridden by a higher SM)."""
        pins: set[int] = set()
        for shift in (0, 8):
            if self.out_timed >> (shift + 4) & 1 and shift // 8 < self.placers:
                p = self.out_timed >> shift & 15
                if (self.pin_mask >> p & 1) and not (self._timed_mask_out >> p & 1):
                    pins.add(p)
        return pins

    @property
    def tx_drives(self) -> bool:
        """The PAU drives the TX pins: TX on, or off and still draining."""
        if self.tx_bit_err:
            return False
        return bool(self.pau_ctl & 1) or self.tx_active or self._tx_pending or bool(self._pau_next)

    @property
    def _tx_pending(self) -> bool:
        """Bits still to start: a stuffed bit owed, CRC bits being appended, the queue."""
        return self.tx_stuff_pending is not None or self.tx_append > 0 or bool(self.tx_queue)

    def apply_pau_override(self, out: int, at_now: bool = False) -> int:
        """Apply this SM's active PAU TX pin levels onto `out`."""
        table = self._pau_at_now if at_now else self._pau_pin_val
        for p, v in table.items():
            if v:
                out |= 1 << p
            else:
                out &= ~(1 << p)
        return out & PIN_ALL

    @property
    def pins(self) -> int:
        """Pin values driven at `now` (standalone SM): latch, PAU TX, PIN_INV, open drain."""
        out = (self.bus.out & ~self._timed_pre_mask) | (self._timed_pre_val & self._timed_pre_mask)
        out = self.apply_pau_override(out, at_now=True)
        return pad_outputs(out, self.bus.dirs, self.bus.od_mask, inv=self.bus.inv_mask)[0]

    def load_program(self, program: Sequence[int]) -> None:
        """Load instruction words from address 0 and the configuration an asm.Program sets
        (start, X and Y are for the host to preset after RESET)."""
        for i, word in enumerate(program):
            if i < IMEM_WORDS:
                self.memory[i] = word & 0xFFFF
        names = {"pau_half": "H", "fifo_split": "fifo_split_cfg"}
        for key, val in getattr(program, "cfg", {}).items():
            if key in ("start", "x", "y"):
                continue
            setattr(self, names.get(key, key), list(val) if key == "cond_cfg" else val)

    def reset(self, pc: int = 0) -> None:
        """CTRL.RESET: SM runtime state, IRQ flags, FIFOs, queues, PAU; COND = COND_CFG,
        CRC = its initial value. Config (incl. H, UNIT, TICK_PINS, OUT_TIMED) and `now` kept."""
        self.x = self.y = self.isr = self.osr = 0
        self.irq_flags[:] = [False] * 8                 # in place: the peer reads this list
        self.peer_irq_writes.clear()
        self.isr_count = 0
        self.osr_count = 16                             # OSR empty: autopull loads first
        self.pc = pc % IMEM_WORDS
        self.T = 0
        self.S = 0
        self.E = 0
        self.passed = True
        self.late = False
        self.overrun = False
        self.lead = 0xFFFF              # LEAD: least (T - now) >> 8 of a timed write, clamped 0..0xFFFF
        self.qmax = 0                   # QMAX: most entries seen in the timed-write queue, queues A, B
        self.timeout_flag = False
        self.event_level = 0
        self.event_channel = 0
        self.stalled = False
        self.stall_reason = ""
        self.stall_info: dict = {}
        self._current_instr_str = "nop"
        self.tx_fifo.clear()
        self.rx_fifo.clear()
        self.tx_back.clear()
        self.rx_back.clear()
        self.tx_in = self.rx_out = self.tx_flight = self.rx_flight = None
        self.sram_turn = 0
        self.tx_ring = 8 * (self.fifo_split_cfg or 16)
        self.rx_ring = SRAM_WORDS - self.tx_ring
        self.prev_gpio_in = self.gpio_in
        self.cond = list(self.cond_cfg)
        self._pending_cond: tuple[int, int] | None = None
        self.cycle_count = 0
        self.history.clear()

        # Timed-write and event queues
        self.tw_queue: deque[tuple[int, int, int, int, bool]] = deque()
        self.ev_a: deque[tuple[int, int]] = deque()
        self.ev_b: deque[tuple[int, int]] = deque()
        self._latch_now: list[tuple[int, int, int]] = []
        self._latch_next: list[tuple[int, int, int]] = []
        self._timed_edges: dict[int, tuple[int, int]] = {}
        self._tw_popped_this_clock = False
        self._timed_pre_mask = 0
        self._timed_pre_val = 0

        # PAU
        self.pau_ctl = 0
        self.crc = self._crc_mask if self.crc_cfg >> 5 & 1 else 0
        self.tx_queue: deque[tuple[int, bool, bool, bool]] = deque()   # (bit, stuffed, monitored, CRC)
        self.tx_append = 0                              # CRC bits still to send, before the queue
        self.tx_append_flags = (False, False)           # their stuffing and monitor flags
        self.tx_monitor = False
        self.tx_bit_err = False
        self.tx_line = 0
        self.tx_active = False
        self.tx_half = 0
        self.tx_bit = 0
        self.tx_t = 0
        self.tx_stuff = _Stuffer()
        self.tx_stuff_pending: int | None = None
        self.tx_prev_bit = self.tx_p = 0
        self._tx_mon_pending: deque[tuple[int, int]] = deque()
        self._pau_pin_val: dict[int, int] = {}
        self._pau_at_now: dict[int, int] = {}
        self._pau_edges: dict[int, tuple[int, int | None]] = {}
        self._pau_next: dict[int, int | None] = {}
        self._crc_feed_bit: int | None = None

        self.rx_queue: deque[int] = deque()
        self.rx_armed = True
        self.rx_line = 0
        self.rx_last_sample = 0
        self.rx_t = 0
        self.rx_run = 0
        self.rx_half = self.rx_h0 = self.rx_end = 0
        self.rx_p = 0
        self.rx_idle = True
        self.rx_last_edge: int | None = None
        self.rx_stuff = _Stuffer()
        self.rx_stuff_err = False
        self.rx_overrun = False
        self._ch_a_base_level = 0
        self._ch_a_delivered: list[tuple[int, int]] = []
        self._ch_b_delivered: list[tuple[int, int]] = []
        self._ch_a_pin_tracked: int | None = None

    # ------------------------------------------------------------------ FIFOs (host side)

    @property
    def tx_capacity(self) -> int:
        """Words the TX FIFO holds: the front, plus the SRAM ring and the IN register."""
        return self.fifo_depth + (self.tx_ring + 1 if self.buffer else 0)

    @property
    def rx_capacity(self) -> int:
        """Words the RX FIFO holds: the front, plus the SRAM ring and the OUT register."""
        return self.fifo_depth + (self.rx_ring + 1 if self.buffer else 0)

    def tx_where(self) -> str | None:
        """Where a host's TX word goes, by the state at the clock start: the IN register if it
        is free (the front itself in a standalone SM, without SRAM); else None (full)."""
        if self.buffer:
            return "in" if self.tx_in is None else None
        return "front" if len(self.tx_fifo) < self.fifo_depth else None

    def tx_room(self) -> bool:
        return self.tx_where() is not None

    def tx_place(self, word: int, where: str) -> None:
        """A word lands where tx_where() said, at the end of the clock (after the FIFO moves)."""
        if where == "front":
            self.tx_fifo.append(word & 0xFFFF)
        else:
            self.tx_in = word & 0xFFFF

    def tx_write(self, word: int) -> bool:
        """Write a TX word between clocks (a test bench's host): refused when full."""
        where = self.tx_where()
        if where is not None:
            self.tx_place(word, where)
        return where is not None

    def rx_read(self) -> int | None:
        """Read an RX word as the host does: the OUT register's (the front's in a standalone SM),
        or None (empty for this read)."""
        if not self.buffer:
            return self.rx_fifo.popleft() if self.rx_fifo else None
        word, self.rx_out = self.rx_out, None
        return word

    def end_clock(self) -> None:
        """Step 2.4 commit across SMs: peer IRQ writes land, so SMs act in parallel."""
        target = self.peer.irq_flags if self.peer is not None else self.peer_irq_flags
        for idx, val in self.peer_irq_writes:
            target[idx] = val
        self.peer_irq_writes.clear()

    @property
    def tx_level(self) -> int:
        return (len(self.tx_fifo) + len(self.tx_back) + (self.tx_flight is not None)
                + (self.tx_in is not None))

    @property
    def rx_level(self) -> int:
        return (len(self.rx_fifo) + len(self.rx_back) + (self.rx_flight is not None)
                + (self.rx_out is not None))

    def buffer_clock(self) -> None:
        """Step 4: SRAM reads land, the SRAM port serves one request (ISA.md, FIFOs)."""
        if not self.buffer:
            return
        if self.tx_flight is not None:
            self.tx_fifo.append(self.tx_flight)
            self.tx_flight = None
        if self.rx_flight is not None:
            self.rx_out, self.rx_flight = self.rx_flight, None
        ring_room = len(self.tx_back) < self.tx_ring, len(self.rx_back) < self.rx_ring
        pending = [
            bool(self.tx_back) and len(self.tx_fifo) < self.fifo_depth,     # TX refill
            self.tx_in is not None and ring_room[0],                        # TX store
            bool(self.rx_fifo) and ring_room[1],                            # RX store
            bool(self.rx_back) and self.rx_out is None,                     # RX fetch
        ]
        for k in range(4):
            req = (self.sram_turn + k) % 4
            if pending[req]:
                break
        else:
            return
        self.sram_turn = (req + 1) % 4
        if req == SRAM_TX_REFILL:
            self.tx_flight = self.tx_back.popleft()
        elif req == SRAM_TX_STORE:
            self.tx_back.append(self.tx_in)
            self.tx_in = None
        elif req == SRAM_RX_STORE:
            self.rx_back.append(self.rx_fifo.popleft())
        else:
            self.rx_flight = self.rx_back.popleft()

    # ------------------------------------------------------------------ timed input delivery

    def deliver_event(self, ch: int, instant: int, level: int) -> None:
        """Step 1.2: deliver one timed-input event on channel A (0) or B (1)."""
        instant &= TICK_MASK
        level &= 1
        if ch == 0:
            self._ch_a_delivered.append((instant, level))
        else:
            self._ch_b_delivered.append((instant, level))
        if self.pau_uses(ch):
            return
        queue = self.ev_b if ch else self.ev_a
        if len(queue) >= EV_QUEUE_DEPTH:
            self.overrun = True
        else:
            queue.append((instant, level))

    def pau_uses(self, ch: int) -> bool:
        """The PAU takes the channel's events instead of its queue: A while RX is on or TX is on
        with the monitor, B while EXT and TX or RX are on (ISA.md, Timed inputs)."""
        if ch:
            return self._ext and bool(self.pau_ctl & 3)
        return bool(self.pau_ctl & 2 or self.pau_ctl & 0x11 == 0x11)

    def _ch_a_level_at(self, t: int) -> int:
        """Level of channel A at instant `t`: level before this clock's deliveries, refined by
        this clock's channel A deliveries at or before `t`."""
        lvl = self._ch_a_base_level
        for e, l in self._ch_a_delivered:
            if at_or_after(t, e):
                lvl = l
            else:
                break
        return lvl

    # ------------------------------------------------------------------ PAU

    @property
    def _crc_width(self) -> int:
        return (self.crc_cfg & 0x1F) + 1

    @property
    def _crc_mask(self) -> int:
        """The CRC's bits: the top `width` of 32 (registers are MSB-aligned, ISA.md PAU)."""
        return 0xFFFFFFFF << (32 - self._crc_width) & 0xFFFFFFFF

    def _crc_feed(self, bit: int) -> None:
        fb = (self.crc >> 31 & 1) ^ bit
        self.crc = (self.crc << 1) & 0xFFFFFFFF
        if fb:
            self.crc ^= self.crc_poly & self._crc_mask

    def _stuff_cfg(self) -> tuple[bool, int, int]:
        on = bool(self.pau_ctl & 4)
        return on, self.pau_mode >> 7 & 1, (self.pau_mode >> 8 & 0xF) or 16

    def _action(self, half: int, b: int, p: int) -> int:
        """PAU_CODE's action at the start of a half-bit, for bit b after bit p (ISA.md, Line code)."""
        return self.pau_code >> 2 * (4 * half + 2 * b + p) & 3

    @property
    def _level_code(self) -> bool:
        """Every second-half action holds: the line changes only at bit boundaries."""
        return not (self.pau_code >> 8)

    @property
    def _ext(self) -> bool:
        return bool(self.pau_mode >> 4 & 1)

    def _pau_tx_pins(self, driving: bool) -> list[tuple[int, int | None]]:
        """Target values for the PAU TX pin(s) in PIN_MASK (`None` = release to gpio_out)."""
        p0 = self.out_base & 15
        pin2 = self.pau_mode & 3
        p1 = (self.out_base + 1) & 15 if (pin2 == 1 or (pin2 == 2 and not self._ext)) else None
        out: list[tuple[int, int | None]] = []
        if not driving:
            if self.pin_mask >> p0 & 1:
                out.append((p0, None))
            if p1 is not None and (self.pin_mask >> p1 & 1):
                out.append((p1, None))
            for p in list(self._pau_pin_val):
                if p != p0 and p != p1:
                    out.append((p, None))
            return out
        line = self.tx_line ^ (self.pau_mode >> 2 & 1)
        if self.pin_mask >> p0 & 1:
            out.append((p0, line))
        if p1 is not None and (self.pin_mask >> p1 & 1):
            if pin2 == 1:
                v1 = 1 - line
            else:
                cpol = self.pau_mode >> 5 & 1
                v1 = (cpol ^ (self.pau_mode >> 6 & 1) ^ self.tx_half) if self.tx_active else cpol
            out.append((p1, v1))
        return out

    def _schedule_pau_pins(self, mode: int | str, driving: bool) -> None:
        """Schedule PAU TX pin updates: 'immediate' (now+256), 'next_clock' (now+512), or delay 0..255."""
        timed = self._timed_out_pins()
        for p, v in self._pau_tx_pins(driving):
            if mode == "immediate":
                self._pau_edges[p] = (0, v)
            elif mode == "next_clock":
                self._pau_next[p] = v
            else:
                d = int(mode)
                if p in timed:
                    self._pau_edges[p] = (d, v)
                elif d == 0:
                    self._pau_edges[p] = (0, v)
                else:
                    self._pau_next[p] = v

    def _set_pau_ctl(self, val: int, at_t: bool = False) -> None:
        was_driving = self.tx_drives
        if (self.strict and at_t and val & 1 and not self.pau_ctl & 1 and not was_driving
                and (self.passed or sdiff(self.T, self.now) < 512)):
            self.late = True                            # strict: a late TX start is dropped, whole
            return
        old, self.pau_ctl = self.pau_ctl, val & 0x1F
        if val & 1 and not (old & 1):
            self.tx_bit_err = False
            if not was_driving:
                self.tx_line = ((self.gpio_out >> (self.out_base & 15)) & 1) ^ (self.pau_mode >> 2 & 1)
                self.tx_stuff = _Stuffer()
                self.tx_stuff_pending = None
                self.tx_prev_bit = 0
                if at_t:
                    if not self.passed and sdiff(self.T, self.now) >= 512:
                        self.tx_t = self.T
                    else:
                        self.late = True
                        self.tx_t = (self.now + 512) & TICK_MASK
                else:
                    self.tx_t = (self.now + 512) & TICK_MASK
                self._schedule_pau_pins("immediate", driving=True)
        elif not (val & 1) and (old & 1) and not self.tx_drives:
            self._schedule_pau_pins("immediate", driving=False)
        if val & 2 and not (old & 2):
            self.rx_queue.clear()
            self.rx_armed = True
            self.rx_p = 0
            self.rx_run = 0
            self.rx_half = self.rx_h0 = 0
            inv = self.pau_mode >> 2 & 1
            cur = (self._ch_a_delivered[-1][1] if self._ch_a_delivered else self._ch_a_base_level) ^ inv
            self.rx_line = self.rx_last_sample = self.rx_end = cur
            self.rx_idle = True
            self.rx_last_edge = None
            self.rx_stuff = _Stuffer()
            self.rx_stuff_err = self.rx_overrun = False
        if not (val & 4):
            self.rx_stuff = _Stuffer()

    def _tx_start_bit(self) -> None:
        """Start the next bit (a stuffed one first) with its first-half action."""
        _, mode, length = self._stuff_cfg()
        if self.tx_stuff_pending is not None:
            b = self.tx_stuff_pending                   # monitored like the bit before it
            self.tx_stuff_pending = None
            self.tx_stuff.stuffed(b, mode)
        else:
            if self.tx_append:                          # the CRC's top bit, shifted out of it:
                top = self.crc >> 31 & 1                # fed its own top bit, the CRC shifts
                b = top ^ (self.crc_cfg >> 6 & 1)
                stuffed, self.tx_monitor = self.tx_append_flags
                self._crc_feed(top)
                self.tx_append -= 1
            else:
                b, stuffed, self.tx_monitor, crc = self.tx_queue.popleft()
                if crc:
                    self._crc_feed(b)                   # the CRC of the bits on the wire
            if stuffed:
                self.tx_stuff.count(b, mode)
                self.tx_stuff_pending = self.tx_stuff.due(mode, length)
            else:
                self.tx_stuff = _Stuffer()
        self.tx_p, self.tx_prev_bit = self.tx_prev_bit, b
        self.tx_bit, self.tx_half, self.tx_active = b, 0, True
        self.tx_line = _act(self._action(0, b, self.tx_p), self.tx_line)

    def _tx_fail_monitor(self) -> None:
        """Bit error: set sticky flag, discard TX state, release pins immediately."""
        self.tx_bit_err = True
        self.tx_queue.clear()
        self.tx_append = 0
        self.tx_active = False
        self.tx_stuff_pending = None
        self._tx_mon_pending.clear()
        self._pau_next.clear()
        self._schedule_pau_pins("immediate", driving=False)

    def _tx_abort(self) -> None:
        self.tx_queue.clear()
        self.tx_append = 0
        self.tx_active = False
        self.tx_stuff_pending = None
        self._tx_mon_pending.clear()
        self._pau_next.clear()
        self.pau_ctl &= ~1
        self._schedule_pau_pins("immediate", driving=False)

    def _pau_tx_step(self) -> None:
        """Step 2.3 (TX): advance tx_t (or EXT clock edges) and check monitor."""
        inv = self.pau_mode >> 2 & 1
        horizon = (self.now - 384) & TICK_MASK

        if self._ext:
            cpol, cpha = self.pau_mode >> 5 & 1, self.pau_mode >> 6 & 1
            rising_samples = cpol == cpha
            if self.tx_drives:
                for e_b, lvl_b in self._ch_b_delivered:
                    is_sample = (lvl_b == int(rising_samples))
                    if is_sample and self.tx_active:
                        if self.tx_monitor and (self._ch_a_level_at(e_b) ^ inv) != self.tx_line:
                            self._tx_fail_monitor()
                            return
                        self.tx_active = False
                        if not cpha and self._tx_pending:
                            self._tx_start_bit()
                            self._schedule_pau_pins("next_clock", driving=True)
                        elif not (self.pau_ctl & 1) and not self._tx_pending:
                            self._schedule_pau_pins("immediate", driving=False)
                    elif not is_sample and not self.tx_active and self._tx_pending:
                        self._tx_start_bit()
                        self._schedule_pau_pins("next_clock", driving=True)
                if not cpha and not self.tx_active and self._tx_pending:
                    self._tx_start_bit()
                    self._schedule_pau_pins("next_clock", driving=True)
            return

        # Monitor check due at or before horizon (EXT = 0): at most one per clock
        if self._tx_mon_pending and at_or_after(horizon, self._tx_mon_pending[0][0]):
            t_mon, exp_line = self._tx_mon_pending.popleft()
            if (self._ch_a_level_at(t_mon) ^ inv) != exp_line:
                self._tx_fail_monitor()
                return

        if not self.tx_drives or self.tx_bit_err:
            return

        t_next = (self.now + CLK_TICKS) & TICK_MASK
        d = sdiff(self.tx_t, t_next)
        if d >= CLK_TICKS:
            return
        d = max(0, d)
        event_t = self.tx_t
        self.tx_t = (self.tx_t + self._pau_h) & TICK_MASK

        if self.tx_active:
            if self.tx_half == 0:                       # middle of the bit -> second half
                self.tx_half = 1
                self.tx_line = _act(self._action(1, self.tx_bit, self.tx_p), self.tx_line)
                self._schedule_pau_pins(d, driving=True)
                return
            self.tx_active = False                      # end of the bit

        if self._tx_pending:
            self._tx_start_bit()
            if self.tx_monitor:
                self._tx_mon_pending.append(((event_t + self._pau_h) & TICK_MASK, self.tx_line))
            self._schedule_pau_pins(d, driving=True)
        elif not (self.pau_ctl & 1):                    # draining complete: release pins at event_t
            self._schedule_pau_pins(d, driving=False)
        else:                                           # TX on, queue empty: hold line, clock -> CPOL
            self._schedule_pau_pins(d, driving=True)

    def _rx_decoded(self, b: int) -> None:
        """A decoded bit: destuffing, the CRC, the queue."""
        self.rx_p = b
        on, mode, length = self._stuff_cfg()
        if on:
            due = self.rx_stuff.due(mode, length)
            if due is None:
                self.rx_stuff.count(b, mode)
            else:
                self.rx_stuff.stuffed(b, mode)          # the slot's bit restarts the run
                if b == due:
                    return
                self.rx_stuff_err = True                # a wrong one is kept
        if self.pau_ctl & 8 and not self.tx_drives:
            self._crc_feed(b)
        if len(self.rx_queue) >= PAU_QUEUE_BITS:
            self.rx_overrun = True
        else:
            self.rx_queue.append(b)

    def _rx_sample_level(self, level: int) -> None:
        """Level codes: a sample is a bit, decoded against the previous sample."""
        b = int(_act(self._action(0, 1, self.rx_p), self.rx_last_sample) == level)
        self.rx_last_sample = level
        self._rx_decoded(b)

    def _symbol(self, b: int, end: int) -> tuple[int, int]:
        """The two half-bit levels PAU_CODE gives bit b after a bit that ended at `end`."""
        l0 = _act(self._action(0, b, self.rx_p), end)
        return l0, _act(self._action(1, b, self.rx_p), l0)

    def _rx_sample_transition(self, level: int) -> None:
        """Transition codes: one sampled half-bit at `level`; run limit and code violations
        end the frame and re-arm the decoder."""
        self.rx_run += 1
        if self.rx_run > (self.pau_cfg & 3) + 2:
            self.rx_armed = True
            return
        if self.rx_half == 0:
            self.rx_h0 = level
            self.rx_half = 1
            return
        seen = (self.rx_h0, level)
        if seen == self._symbol(1, self.rx_end):
            b = 1
        elif seen == self._symbol(0, self.rx_end):
            b = 0
        else:
            self.rx_armed = True
            return
        self.rx_end = level
        self.rx_half = 0
        self._rx_decoded(b)

    def _pau_rx_step(self) -> None:
        """Step 2.3 (RX): process channel A (and B for EXT) events delivered in step 1.2."""
        if not (self.pau_ctl & 2):
            return
        inv = self.pau_mode >> 2 & 1
        horizon = (self.now - 384) & TICK_MASK
        h = self._pau_h

        if self._ch_a_delivered:
            self.rx_last_edge = self._ch_a_delivered[-1][0]
            self.rx_idle = False

        if self._ext:
            cpol, cpha = self.pau_mode >> 5 & 1, self.pau_mode >> 6 & 1
            rising_samples = cpol == cpha
            for e_b, lvl_b in self._ch_b_delivered:
                if lvl_b == int(rising_samples):
                    self._rx_sample_level(self._ch_a_level_at(e_b) ^ inv)
        elif self._level_code:
            sampled = False
            for e, raw_lvl in self._ch_a_delivered:
                lvl = raw_lvl ^ inv
                if not self.rx_armed and not sampled and before(self.rx_t, e):
                    self._rx_sample_level(self.rx_line)
                    sampled = True
                self.rx_line = lvl
                self.rx_armed = False
                self.rx_t = (e + h) & TICK_MASK
            if not self.rx_armed and not sampled and at_or_after(horizon, self.rx_t):
                self._rx_sample_level(self.rx_line)
                self.rx_t = (self.rx_t + 2 * h) & TICK_MASK
        else:
            half_h = h >> 1
            for e, raw_lvl in self._ch_a_delivered:
                lvl = raw_lvl ^ inv
                if not self.rx_armed and before(self.rx_t, e):
                    self._rx_sample_transition(self.rx_line)
                if self.rx_armed:
                    before_lvl = self.rx_line
                    self.rx_armed = False
                    self.rx_end = before_lvl
                    if self.pau_mode >> 3 & 1:          # ALIGN = 1: first edge is mid-bit
                        self.rx_h0 = before_lvl
                        self.rx_half = 1
                    else:
                        self.rx_half = 0
                self.rx_line = lvl
                self.rx_run = 0
                self.rx_t = (e + half_h) & TICK_MASK
            if not self.rx_armed and at_or_after(horizon, self.rx_t):
                self._rx_sample_transition(self.rx_line)
                self.rx_t = (self.rx_t + h) & TICK_MASK

        if not self.rx_idle and self.rx_last_edge is not None:
            if sdiff(horizon, self.rx_last_edge) >= 4 * h:
                self.rx_idle = True

    def _pau_status(self, idx: int) -> int:
        if not self.owned & OWN_PAU and not 8 <= idx <= 11:  # no PAU: its state reads 0
            return 0
        if idx == 0:
            return int(not self.tx_active and not self._tx_pending
                       and (bool(self.pau_ctl & 1) or (not self._pau_next and not self._pau_pin_val)))
        if idx == 1:
            return int(not (self.pau_ctl & 2) or self.rx_idle)
        if idx == 2:
            return int(len(self.tx_queue) <= PAU_QUEUE_BITS - 16)
        if idx == 3:
            return int(bool(self.rx_queue))
        if idx == 4:
            return int(self.crc == (self.crc_res & self._crc_mask))
        if idx == 6:
            return int(self.rx_stuff_err)
        if idx == 7:
            return int(self.rx_overrun)
        if 8 <= idx <= 11:                              # line state of in_base + 1, in_base
            pair = (((self.gpio_in >> ((self.in_base + 1) & 15)) & 1) << 1
                    | ((self.gpio_in >> (self.in_base & 15)) & 1))
            return int(pair == idx - 8)
        if idx == 12:
            return int(self.tx_bit_err)
        return 0

    # ------------------------------------------------------------------ conditions

    def _sm_status(self, idx: int) -> int:
        if idx < 14:
            return int((
                self.x == 0,
                self.y == 0,
                self.x == self.y,
                self.timeout_flag,
                self.osr_count >= (self.pull_thresh or 16),
                self.isr_count >= (self.push_thresh or 16),
                self.tx_level == 0,
                self.rx_level >= self.rx_capacity,
                self.gpio_in != self.prev_gpio_in,
                bool(self.event_level),
                bool(self.event_channel),
                self.late,
                self.overrun,
                self.passed,
            )[idx])
        return 0

    def status_word(self) -> int:
        """The STATUS operand: SM status [7:0], PAU status [15:8] (ISA.md)."""
        return sum(self._sm_status(i) << i | self._pau_status(i) << (8 + i) for i in range(8))

    def _cond_value(self, slot: int) -> int:
        c = self.cond[slot]
        src, idx = (c >> 4) & 7, c & 0xF
        if src == CS_GPIO:
            v = (self.gpio_in >> idx) & 1
        elif src == CS_INBASE:
            v = (self.gpio_in >> ((self.in_base + idx) & 15)) & 1
        elif src == CS_IRQ:
            v = int(self.irq_flags[idx & 7])
        elif src == CS_PEER:
            v = int(self.peer_irq_flags[idx & 7])
        elif src == CS_XBIT:
            v = (self.x >> idx) & 1
        elif src == CS_YBIT:
            v = (self.y >> idx) & 1
        elif src == CS_STATUS:
            v = self._sm_status(idx)
        else:
            v = self._pau_status(idx)
        return v ^ (c >> 7)

    # ------------------------------------------------------------------ timed writes

    def _pop_tw_queue(self) -> None:
        """Step 2.1: pop consecutive timed writes due in [now + 256, now + 512) (or past it)."""
        t_next = (self.now + CLK_TICKS) & TICK_MASK
        timed_pins = self._timed_out_pins()
        armed: dict[int, int] = {}
        popped = False

        while self.tw_queue:
            t_entry, latch, mask, val, forced_late = self.tw_queue[0]
            d = sdiff(t_entry, t_next)
            if forced_late or d < 0:
                if popped:                              # queued behind earlier entry: wait 1 clock
                    break
                self.tw_queue.popleft()
                self.late = True
                if not self.strict:
                    self._latch_now.append((latch, mask, val))
                popped = True
                break
            if d >= CLK_TICKS:
                break
            if latch == 0:                              # conflict on same timed output at different d
                conflict = any((mask >> p & 1) and p in armed and armed[p] != d for p in timed_pins)
                if conflict:
                    self.late = True
                    if self.strict:                     # dropped: the next entry waits a clock
                        self.tw_queue.popleft()
                        popped = True
                    break
            self.tw_queue.popleft()
            popped = True
            timed_mask = 0
            if latch == 0:
                for p in timed_pins:
                    if mask >> p & 1:
                        timed_mask |= 1 << p
                        armed[p] = d
                        self._timed_edges[p] = (d, val >> p & 1)
            plain_mask = mask & ~timed_mask
            if plain_mask:
                if d == 0:
                    self._latch_now.append((latch, plain_mask, val & plain_mask))
                else:
                    self._latch_next.append((latch, plain_mask, val & plain_mask))

        self._tw_popped_this_clock = popped

    def _issue_timed_write(self, latch: int, mask: int, val: int) -> None:
        """Enqueue an on-time write, or apply/queue a late write (caller already checked len < 4)."""
        mask &= self.pin_mask
        val &= mask
        d = sdiff(self.T, self.now)
        self.min_lead = min(self.min_lead, d)
        self.lead = min(self.lead, max(0, min(d >> 8, 0xFFFF)))
        if not self.passed and d >= 512:
            self.tw_queue.append((self.T, latch, mask, val, False))
        else:
            self.late = True
            if self.strict:
                return
            if not self.tw_queue and not self._tw_popped_this_clock:
                self._latch_now.append((latch, mask, val))
            else:
                self.tw_queue.append((self.T, latch, mask, val, True))

    def _issue_untimed_write(self, latch: int, mask: int, val: int) -> None:
        mask &= self.pin_mask
        self._latch_now.append((latch, mask, val & mask))

    def _advance_t(self) -> None:
        """@t+: advance T by S << U and clear passed (ISA.md, @t+)."""
        self.T = (self.T + (self.S << self.unit)) & TICK_MASK
        self.passed = False

    # ------------------------------------------------------------------ execution

    def step(self) -> None:
        """Advance the state machine by one clock cycle (256 ticks)."""
        self._clock()
        if self._own_bus:
            self.end_clock()
            self._commit_standalone()
            self.buffer_clock()
            self.now = (self.now + CLK_TICKS) & TICK_MASK

    def _commit_standalone(self) -> None:
        """Step 3 for a standalone StateMachine (not inside Chip)."""
        t_next = (self.now + CLK_TICKS) & TICK_MASK
        self.edges_out = []
        prev_val, prev_oe = self._end_pins
        for latch, mask, val in self._latch_now:
            self.bus.apply(latch, mask, val)
        self._latch_now.clear()
        self._timed_pre_mask = 0
        self._timed_pre_val = 0
        delays: set[int] = set()
        self.launches = {p: (d, v) for p, (d, v) in [*self._timed_edges.items(),
                         *self._pau_edges.items()] if d}   # pin -> (delay, level): placed edges
        for p, (d, v) in self._timed_edges.items():
            if d == 0:
                self.bus.apply(0, 1 << p, v << p)
            else:
                self._timed_pre_mask |= 1 << p
                if self.bus.out >> p & 1:
                    self._timed_pre_val |= 1 << p
                delays.add(d)
        for p, (d, v) in self._pau_edges.items():
            if d == 0:
                if v is None:
                    self._pau_pin_val.pop(p, None)
                else:
                    self._pau_pin_val[p] = v
            else:
                delays.add(d)
        self._pau_at_now = dict(self._pau_pin_val)
        out0 = self.apply_pau_override(self.bus.out)
        val0, oe0 = pad_outputs(out0, self.bus.dirs, self.bus.od_mask, inv=self.bus.inv_mask)
        for p in range(PIN_BITS):
            if ((val0 >> p & 1), (oe0 >> p & 1)) != ((prev_val >> p & 1), (prev_oe >> p & 1)):
                self.edges_out.append((t_next, p, val0 >> p & 1, oe0 >> p & 1))
        cur_val, cur_oe = val0, oe0
        for d in sorted(delays):
            for p, (pd, v) in self._timed_edges.items():
                if pd == d:
                    self.bus.apply(0, 1 << p, v << p)
            for p, (pd, v) in self._pau_edges.items():
                if pd == d:
                    if v is None:
                        self._pau_pin_val.pop(p, None)
                    else:
                        self._pau_pin_val[p] = v
            out_d = self.apply_pau_override(self.bus.out)
            val_d, oe_d = pad_outputs(out_d, self.bus.dirs, self.bus.od_mask, inv=self.bus.inv_mask)
            t_d = (t_next + d) & TICK_MASK
            for p in range(PIN_BITS):
                if ((val_d >> p & 1), (oe_d >> p & 1)) != ((cur_val >> p & 1), (cur_oe >> p & 1)):
                    self.edges_out.append((t_d, p, val_d >> p & 1, oe_d >> p & 1))
            cur_val, cur_oe = val_d, oe_d
        self._timed_edges.clear()
        self._pau_edges.clear()
        self._end_pins = (cur_val, cur_oe)

    def _clock(self) -> None:
        """Step 2 of ISA.md Timing within a clock."""
        self.qmax = max(self.qmax & 7, len(self.tw_queue)) | max(self.qmax >> 4 & 7, len(self.ev_a)) << 4 \
            | max(self.qmax >> 8 & 7, len(self.ev_b)) << 8
        self.cycle_count += 1
        trace_pc = self.pc
        self._crc_feed_bit = None

        # Promote deferred writes from the previous clock to due at now + 256
        self._latch_now = self._latch_next
        self._latch_next = []
        self._timed_edges.clear()
        self._pau_edges = {p: (0, v) for p, v in self._pau_next.items()}
        self._pau_next.clear()

        # Step 2.1: passed flag and timed-write queue head
        if self.turn and at_or_after(self.now, self.T):
            self.passed = True
        self._pop_tw_queue()

        # Step 2.2: instruction (or stall re-evaluation); the PAU keeps H as at the clock start
        self._pau_h = self.H
        if not self.turn:
            pass
        elif self.stalled:
            if self.stall_reason == "RETRY":
                self.stalled = False
                self._execute()
            else:
                self._stall_step()
        else:
            self._execute()

        # Step 2.3: PAU (TX, RX, monitor, then CRC feed)
        self._pau_tx_step()
        self._pau_rx_step()
        if self._crc_feed_bit is not None:
            self._crc_feed(self._crc_feed_bit)
        if self._ch_a_delivered:
            self._ch_a_base_level = self._ch_a_delivered[-1][1]
        self._ch_a_delivered.clear()
        self._ch_b_delivered.clear()

        # Step 2.4: conditions state for the next clock
        if not self.turn:
            return
        self.prev_gpio_in = self.gpio_in & PIN_ALL
        if self._pending_cond is not None:
            slot, val = self._pending_cond
            self.cond[slot] = val
            self._pending_cond = None
        self.history.append(self._format_trace_row(trace_pc, self._current_instr_str))

    def _stall_step(self) -> None:
        info, done = self.stall_info, False
        if self.stall_reason == "WAIT_COND":
            if self._cond_value(info["slot"]) == info["pol"]:
                done = True
            elif info["u"] and self.passed:
                self.timeout_flag = True
                done = True
        elif self.stall_reason == "WAIT_EVENT":
            done = self._eval_wait_event(info["ch"], info["u"], info["after"])
        elif self.stall_reason == "PULL":
            word = self._pull_word()
            if word is not None:
                self.osr, self.osr_count, done = word, 0, True
        elif self.stall_reason == "PUSH":
            if self._push_word():
                self.isr = self.isr_count = 0
                done = True
        elif self.stall_reason == "FEED":
            self._crc_feed_bit = self.isr >> info["bits"].pop(0) & 1
            done = not info["bits"]
        elif self.stall_reason == "IRQ":
            flags = self.peer_irq_flags if info["peer"] else self.irq_flags
            done = not flags[info["idx"]]
        if done:
            self.stalled = False
            self.stall_reason = ""
            self.pc = info["next_pc"]

    def _pull_word(self) -> int | None:
        """PULL: the oldest word of the TX front, or None."""
        return self.tx_fifo.popleft() if self.tx_fifo else None

    def _push_word(self) -> bool:
        """PUSH: the ISR into the RX front, if it has room."""
        if len(self.rx_fifo) >= self.fifo_depth:
            return False
        self.rx_fifo.append(self.isr)
        return True

    def _stall(self, reason: str, **info) -> None:
        self.stalled = True
        self.stall_reason = reason
        self.stall_info = info

    def _operand(self, code: int) -> int:
        """Source operand value (IN / ALU); PINDIRS reads 0 for IN (handled there)."""
        if code == R_SPECIAL:
            return self.status_word()
        return {R_PINS: self.gpio_in, R_PINDIRS: self.pindirs, R_X: self.x, R_Y: self.y,
                R_ISR: self.isr, R_OSR: self.osr}.get(code, 0)

    def _execute(self) -> None:
        """Execute instruction at PC; updates PC unless stalled."""
        word = self.memory[self.pc]
        self._current_instr_str = disassemble(word)
        opcode = word >> 13
        next_pc = self.wrap_bottom if self.pc == self.wrap_top else (self.pc + 1) % IMEM_WORDS
        result = self.OPCODES[opcode](self, word, next_pc)
        if result is not None:
            self.pc = result

    def _jmp(self, word: int, next_pc: int) -> int | None:
        if word & 0x0300:                               # reserved bits -> NOP
            return next_pc
        cond, target = (word >> 10) & 7, word & 0xFF
        if cond == JC_ALWAYS:
            taken = True
        elif cond == 1:                                 # reserved -> NOP
            taken = False
        elif cond == JC_XDEC:
            taken, self.x = self.x != 0, (self.x - 1) & 0xFFFF
        elif cond == JC_YDEC:
            taken, self.y = self.y != 0, (self.y - 1) & 0xFFFF
        else:
            taken = bool(self._cond_value(cond - 4))
        return target if taken else next_pc

    def _time(self, word: int, next_pc: int) -> int | None:
        op = (word >> 10) & 7
        if op == 6:                                     # measure
            if word & 0x0277:
                return next_pc
            ref = (word >> 7) & 3
            if ref >= 2:
                return next_pc
            ref_val = self.now if ref == 1 else self.E
            diff = (ref_val - self.T) & TICK_MASK
            res = 0 if (diff & 0x80000000) else min(diff >> self.unit, 0xFFFF)
            if word & 8:
                self.y = res
            else:
                self.x = res
            return next_pc
        if word & (1 << 9):                             # I = 1: 9-bit immediate
            d = word & 0x1FF
        else:
            if word & 0x01F8:
                return next_pc
            src = word & 7
            if src == R_X:
                d = self.x
            elif src == R_Y:
                d = self.y
            elif src == R_OSR:
                d = self.osr
            elif src == R_NULL:
                d = 0
            else:
                return next_pc                          # reserved -> NOP
        delta = (d << self.unit) & TICK_MASK
        if op == 0:                                     # time + d
            self.T = (self.T + delta) & TICK_MASK
            self.passed = False
        elif op == 1:                                   # time - d
            self.T = (self.T - delta) & TICK_MASK
            self.passed = False
        elif op == 2:                                   # time now + d
            self.T = (self.now + delta) & TICK_MASK
            self.passed = False
        elif op == 3:                                   # time event + d
            self.T = (self.E + delta) & TICK_MASK
            self.passed = False
        elif op == 4:                                   # time at least now + d
            cand = (self.now + delta) & TICK_MASK
            if self.passed or after(cand, self.T):
                self.T = cand
                self.passed = False
        elif op == 5:                                   # time half d
            self.H = delta
        elif op == 7:                                   # time step d
            self.S = d & 0xFFFF
        return next_pc

    def _in(self, word: int, next_pc: int) -> int | None:
        if word & 0x0700:
            return next_pc
        at_t, plus = (word >> 12) & 1, (word >> 11) & 1
        if plus and not at_t:
            return next_pc
        src, auto = (word >> 5) & 7, (word >> 4) & 1
        count = (word & 0xF) or 16
        mask = (1 << count) - 1
        if at_t and src != R_PINS:                      # reserved -> NOP
            return next_pc
        if src == R_PINS and (self.pau_ctl & 2):        # PAU RX on (@t ignored)
            if len(self.rx_queue) < count:
                return self._stall("RETRY")
            bits = [self.rx_queue.popleft() for _ in range(count)]
            if not self.shift_in_right:
                bits.reverse()
            val = sum(b << i for i, b in enumerate(bits))
        elif src == R_PINS and at_t:                    # Sampling @t (ISA.md, Sampling @t)
            s_t = ceil_clk(self.T)
            target = (s_t + 512) & TICK_MASK
            wait_for_target = (not self.passed) or (self.now in (s_t, (s_t + 256) & TICK_MASK))
            if wait_for_target:
                return self._stall("RETRY")
            will_push = auto and min(16, self.isr_count + count) >= (self.push_thresh or 16)
            if will_push and len(self.rx_fifo) >= self.fifo_depth:
                return self._stall("RETRY")
            if not (self.passed and self.now == target):
                self.late = True
            val = (self.gpio_in >> (self.in_base & 15)) & mask
            if plus:
                self._advance_t()
        elif src == R_PINS:
            val = (self.gpio_in >> (self.in_base & 15)) & mask
        elif src == R_PINDIRS:                          # reserved: reads 0
            val = 0
        else:
            val = self._operand(src) & mask
        if self.shift_in_right:
            self.isr = ((self.isr >> count) | (val << (16 - count))) & 0xFFFF
        else:
            self.isr = ((self.isr << count) | val) & 0xFFFF
        self.isr_count = min(16, self.isr_count + count)
        if auto and self.isr_count >= (self.push_thresh or 16):
            if self._push_word():
                self.isr = self.isr_count = 0
            else:
                return self._stall("PUSH", next_pc=next_pc)
        return next_pc

    def _out(self, word: int, next_pc: int) -> int | None:
        if word & 0x0700:
            return next_pc
        at_t, plus = (word >> 12) & 1, (word >> 11) & 1
        if plus and not at_t:
            return next_pc
        dest, auto = (word >> 5) & 7, (word >> 4) & 1
        count = (word & 0xF) or 16
        mask = (1 << count) - 1
        if at_t and dest not in (R_PINS, R_PINDIRS):    # reserved -> NOP
            return next_pc
        pull_at = self.pull_thresh or 16
        if auto and self.osr_count >= pull_at:
            if (w := self._pull_word()) is not None:
                self.osr, self.osr_count = w, 0
            return self._stall("RETRY")
        pau_tx_on = dest == R_PINS and bool(self.pau_ctl & 1)
        if pau_tx_on:
            if PAU_QUEUE_BITS - len(self.tx_queue) < count:
                return self._stall("RETRY")
        elif dest in (R_PINS, R_PINDIRS):
            if at_t:
                if len(self.tw_queue) >= TW_QUEUE_DEPTH:
                    return self._stall("RETRY")
            elif self.tw_queue or self._tw_popped_this_clock:
                return self._stall("RETRY")
        if self.shift_out_right:
            val = self.osr & mask
            self.osr = (self.osr >> count) & 0xFFFF
        else:
            val = (self.osr >> (16 - count)) & mask
            self.osr = (self.osr << count) & 0xFFFF
        self.osr_count = min(16, self.osr_count + count)
        if auto and self.osr_count >= pull_at and self.tx_fifo:
            self.osr, self.osr_count = self._pull_word(), 0
        if pau_tx_on:
            order = range(count) if self.shift_out_right else range(count - 1, -1, -1)
            for i in order if not self.tx_bit_err else ():
                b = (val >> i) & 1
                self.tx_queue.append((b, bool(self.pau_ctl & 4), bool(self.pau_ctl & 16),
                                      bool(self.pau_ctl & 8)))
        elif dest in (R_PINS, R_PINDIRS):
            latch = 1 if dest == R_PINDIRS else 0
            m, v = _group(mask, self.out_base), _group(val, self.out_base)
            if at_t:
                self._issue_timed_write(latch, m, v)
                if plus:
                    self._advance_t()
            else:
                self._issue_untimed_write(latch, m, v)
        elif dest == R_X:
            self.x = val
        elif dest == R_Y:
            self.y = val
        elif dest == R_ISR:
            self.isr, self.isr_count = val, count
        elif dest == R_SPECIAL:                         # OUT PC: 8-bit target
            next_pc = val & 0xFF
        return next_pc

    def _alu(self, word: int, next_pc: int) -> int | None:
        if word & 0x0318:
            return next_pc
        op, dest, src = (word >> 10) & 7, (word >> 5) & 7, word & 7
        if dest in (R_PINS, R_PINDIRS) and (self.tw_queue or self._tw_popped_this_clock):
            return self._stall("RETRY")
        s = self._operand(src)
        d = {R_PINS: self.gpio_out, R_PINDIRS: self.pindirs, R_X: self.x, R_Y: self.y,
             R_ISR: self.isr, R_OSR: self.osr}.get(dest, 0)
        res = (s, _rev16(s), d & s, d | s, d ^ s, ~(d ^ s), d + s, d - s)[op] & 0xFFFF
        if dest == R_PINS:
            self._issue_untimed_write(0, PIN_ALL, res)
        elif dest == R_PINDIRS:
            self._issue_untimed_write(1, PIN_ALL, res)
        elif dest == R_X:
            self.x = res
        elif dest == R_Y:
            self.y = res
        elif dest == R_ISR:
            self.isr, self.isr_count = res, 0
        elif dest == R_OSR:
            self.osr, self.osr_count = res, 0
        elif dest == R_SPECIAL:
            self._pending_cond = ((res >> 8) & 3, res & 0xFF)
        return next_pc

    def _eval_wait_event(self, ch: int, u: int, after_t: int) -> bool:
        """Evaluate wait event; returns True if completed, False if stalled."""
        avail_a = ch in (0, 2) and bool(self.ev_a)
        avail_b = ch in (1, 2) and bool(self.ev_b)
        if after_t:
            dropped = False
            if avail_a and at_or_after(self.T, self.ev_a[0][0]):
                self.ev_a.popleft()
                dropped = True
            if avail_b and at_or_after(self.T, self.ev_b[0][0]):
                self.ev_b.popleft()
                dropped = True
            if dropped:
                return False
        ev: tuple[int, int] | None = None
        got_ch = 0
        if avail_a and avail_b:
            if before(self.ev_b[0][0], self.ev_a[0][0]):
                ev, got_ch = self.ev_b.popleft(), 1
            else:
                ev, got_ch = self.ev_a.popleft(), 0
        elif avail_a:
            ev, got_ch = self.ev_a.popleft(), 0
        elif avail_b:
            ev, got_ch = self.ev_b.popleft(), 1
        if ev is not None:
            self.E, self.event_level = ev
            self.event_channel = got_ch
            return True
        if u and self.passed:
            self.timeout_flag = True
            return True
        return False

    def _wait(self, word: int, next_pc: int) -> int | None:
        u, kind = (word >> 12) & 1, (word >> 10) & 3
        if kind == 0:                                   # wait until t
            if word & 0x13FF:
                return next_pc
            return next_pc if self.passed else self._stall("RETRY")
        if kind == 1:                                   # wait event
            ch, after_t = (word >> 8) & 3, (word >> 7) & 1
            if ch == 3 or (u and after_t) or (word & 0x7F):
                return next_pc
            if u:
                self.timeout_flag = False
            if self._eval_wait_event(ch, u, after_t):
                return next_pc
            return self._stall("WAIT_EVENT", ch=ch, u=u, after=after_t, next_pc=next_pc)
        if kind == 2:                                   # wait condition (level)
            if word & 0x037C:
                return next_pc
            pol, slot = (word >> 7) & 1, word & 3
            if u:
                self.timeout_flag = False
            if self._cond_value(slot) == pol:
                return next_pc
            if u and self.passed:
                self.timeout_flag = True
                return next_pc
            return self._stall("WAIT_COND", pol=pol, slot=slot, u=u, next_pc=next_pc)
        return next_pc

    def _ctrl(self, word: int, next_pc: int) -> int | None:
        if word & 0x1F00:
            return next_pc
        ctype, a = (word >> 6) & 3, word & 0x3F
        if ctype == CT_IRQ:
            clear, wait, peer, idx = a >> 5 & 1, a >> 4 & 1, a >> 3 & 1, a & 7
            if peer:
                self.peer_irq_writes.append((idx, not clear))
            else:
                self.irq_flags[idx] = not clear
            if wait and not clear:
                return self._stall("IRQ", peer=peer, idx=idx, next_pc=next_pc)
        elif ctype == CT_FIFO and not (a & 7):
            is_pull, block, ifcond = a >> 5 & 1, a >> 4 & 1, a >> 3 & 1
            if is_pull:
                if ifcond and self.osr_count < (self.pull_thresh or 16):
                    pass
                elif (w := self._pull_word()) is not None:
                    self.osr, self.osr_count = w, 0
                elif not block:
                    self.osr, self.osr_count = self.x, 0
                else:
                    return self._stall("PULL", next_pc=next_pc)
            else:
                if ifcond and self.isr_count < (self.push_thresh or 16):
                    pass
                elif self._push_word():
                    self.isr = self.isr_count = 0
                elif not block:
                    self.isr = self.isr_count = 0
                else:
                    return self._stall("PUSH", next_pc=next_pc)
        elif ctype == CT_FLUSH and not (a & 0x38):
            if a & 1:
                self.tw_queue.clear()
            if a & 2:
                self.ev_a.clear()
            if a & 4:
                self.ev_b.clear()
        elif ctype == CT_PAU and (a >> 4 == 3 or not (a & 0xF)) and self.owned & OWN_PAU:
            action = a >> 4
            if action != 2 and self.tx_append:
                return self._stall("RETRY")
            if action == 3:                             # CRC feed: 1 bit/clock, fed in step 2.3
                n = (a & 0xF) or 16
                order = list(range(16 - n, 16) if self.shift_in_right else range(n - 1, -1, -1))
                self._crc_feed_bit = self.isr >> order[0] & 1
                if n > 1:
                    return self._stall("FEED", bits=order[1:], next_pc=next_pc)
            elif action == 0:                           # CRC reset
                self.crc = self._crc_mask if self.crc_cfg >> 5 & 1 else 0
                self.rx_stuff_err = self.rx_overrun = False
            elif action == 2:                           # TX abort
                self._tx_abort()
            elif action == 1:                           # CRC append
                if self.tx_queue:
                    return self._stall("RETRY")
                if not self.tx_bit_err:
                    self.tx_append = self._crc_width
                    self.tx_append_flags = bool(self.pau_ctl & 4), bool(self.pau_ctl & 16)
        return next_pc

    def _set(self, word: int, next_pc: int) -> int | None:
        at_t, plus, dest, val = (word >> 12) & 1, (word >> 11) & 1, (word >> 8) & 7, word & 0xFF
        if (plus and not at_t) or dest > 4 or (at_t and dest in (2, 3)):  # reserved -> NOP
            return next_pc
        if dest in (0, 1):
            if at_t:
                if len(self.tw_queue) >= TW_QUEUE_DEPTH:
                    return self._stall("RETRY")
            elif self.tw_queue or self._tw_popped_this_clock:
                return self._stall("RETRY")
            m = _group((1 << self.set_count) - 1, self.set_base)
            v = _group(val, self.set_base)
            if at_t:
                self._issue_timed_write(dest, m, v)
                if plus:
                    self._advance_t()
            else:
                self._issue_untimed_write(dest, m, v)
        elif dest == 2:
            self.x = val
        elif dest == 3:
            self.y = val
        elif self.owned & OWN_PAU:              # an SM without the PAU: a NOP (no T advance)
            self._set_pau_ctl(val, at_t=bool(at_t))
            if plus:
                self._advance_t()
        return next_pc

    OPCODES = {
        OP_JMP: _jmp, OP_TIME: _time, OP_IN: _in, OP_OUT: _out,
        OP_ALU: _alu, OP_WAIT: _wait, OP_CTRL: _ctrl, OP_SET: _set,
    }

    # ------------------------------------------------------------------ traces

    def _format_trace_row(self, pc: int, instr_str: str) -> str:
        return (f"{self.cycle_count:4d} | {pc:3d} | {instr_str:<22} | 0x{self.T:08x} | "
                f"0x{self.x:04x} | 0x{self.y:04x} | 0x{self.osr:04x} | 0x{self.isr:04x} | "
                f"0x{self.gpio_in:04x} | {'1' if self.stalled else '0':^5}")

    def get_trace_table(self, last_n: int = 15) -> str:
        """Compact rolling window trace table."""
        return "\n".join([HEADER, SEPARATOR] + list(self.history)[-last_n:])


def main() -> None:
    """CLI entry point for emu.py."""
    parser = argparse.ArgumentParser(description="Ticksplitter emulator (ISA v1)")
    parser.add_argument("input", help="Binary (.bin) or Assembly (.asm) file")
    parser.add_argument("-c", "--cycles", type=int, default=32, help="Number of cycles to run")
    args = parser.parse_args()
    if args.input.endswith(".asm"):
        with open(args.input, "r", encoding="utf-8") as f:
            prog = asm.assemble(f.read())
    else:
        with open(args.input, "rb") as f:
            data = f.read()
        prog = list(struct.unpack(f"<{len(data) // 2}H", data[:len(data) // 2 * 2]))
    sm = StateMachine(prog)
    for _ in range(args.cycles):
        sm.step()
    print(sm.get_trace_table(args.cycles))


if __name__ == "__main__":
    main()
