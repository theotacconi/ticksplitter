"""Random-program lockstep of one state machine: src/ts_sm.v (with src/pau.v) against
sim/model/emu.py's StateMachine, compared every clock.

Random configurations (written through the host registers, as HOST.md) and 256 random
instruction words from a random PC, biased to the time unit: short durations, the timed-write
queue, `@t` and `@t+`, events and waits on them. Between clocks: random input pins, timed-input
events on both channels (handed to the RTL the clock before they are due, as the chip does), TX
FIFO words, RX FIFO reads, the peer's IRQ flags, host IRQ writes. Each clock compares the FIFO
handshakes, the latch writes, the timed outputs' edges and delays, the peer flag writes and the
state; every few clocks every host register.

    python3 test/lockstep/sm_fuzz.py [--seed N] [--programs N] [--cycles N] [--pau]

--pau lets the programs use the PAU (SET PAU_CTL and the PAU actions); without it they become
NOPs (while src/pau.v is an idle stub).
"""
from __future__ import annotations

import argparse
import random
import time

from netlist import Core, Netlist, build

import chip
from chip import (COND_CFG, CRC_CFG, CRC_POLY_HI, CRC_POLY_LO, CRC_RES_HI, CRC_RES_LO, FIFO_LEVEL,
                  FIFO_SPLIT, IRQ, IRQ_MASK, MISC, OUT_TIMED, PAU_CFG, PAU_CODE, PAU_HALF_HI,
                  PAU_HALF_LO, PAU_MODE, PC, PIN_MASK, PINBASE, TICK_PINS, UNIT, WRAP, sm_register)
from asm import IMEM_WORDS, PAU_CODES, PAU_STATUS_NAMES, assemble
from emu import StateMachine, sdiff

SOURCES = ["pau.v", "ts_sm.v"]
CONFIG_REGS = [WRAP, PINBASE, PIN_MASK, MISC, PAU_MODE, CRC_CFG, CRC_POLY_LO, CRC_POLY_HI,
               CRC_RES_LO, CRC_RES_HI, IRQ_MASK, PAU_CODE, PAU_CFG, FIFO_SPLIT, UNIT, TICK_PINS,
               OUT_TIMED, PAU_HALF_LO, PAU_HALF_HI]
FIFO_DEPTH = 4
NOP = 0xC080                                            # FLUSH with nothing to flush


def bits(flags) -> int:
    return sum(1 << i for i, f in enumerate(flags) if f)


def random_word(rng: random.Random, pau: bool) -> int:
    op = rng.choices(range(8), weights=[3, 5, 3, 4, 2, 4, 3, 4])[0]
    w = op << 13 | rng.randrange(1 << 13)
    if op == 1 and rng.random() < .8:                   # TIME: mostly an immediate, from now,
        top = rng.choices([0, 1, 2, 3, 4, 5, 6, 7], weights=[4, 1, 4, 2, 2, 1, 2, 2])[0]
        w = 1 << 13 | top << 10 | 1 << 9 | rng.choice([rng.randrange(8), rng.randrange(64),
                                                        rng.randrange(64, 512), rng.randrange(512)])
        if top == 6:                                    # measure: valid
            w = w & ~0x3FF | rng.randrange(2) << 7 | rng.randrange(2) << 3
    if op in (2, 3, 7) and rng.random() < .6:            # IN / OUT / SET: valid, often @t, @t+
        at, plus = rng.random() < .5, rng.random() < .5
        w = w & ~0x1F00 | at << 12 | (at and plus) << 11 | (rng.randrange(5) << 8 if op == 7 else 0)
        if op == 2 and at:
            w &= ~0xE0                                  # IN PINS @t
        if op == 3 and at:
            w = w & ~0xE0 | rng.randrange(2) << 5       # OUT PINS / PINDIRS @t
        if op == 7 and at and w >> 8 & 7 in (2, 3):
            w &= ~0x1800                                # SET x / y: no @t
    if op == 5 and rng.random() < .7:                   # WAIT: valid until, event, condition
        k = rng.randrange(3)
        u = rng.random() < .5
        if k == 0:
            w = 5 << 13
        elif k == 1:
            ch, aft = rng.randrange(3), rng.random() < .4
            w = 5 << 13 | (u and not aft) << 12 | 1 << 10 | ch << 8 | aft << 7
        else:
            w = 5 << 13 | u << 12 | 2 << 10 | (w & 0x83)
    if op == 6 and w >> 6 & 3 == 2 and rng.random() < .5:
        w &= ~0x1F38                                    # FLUSH: valid
    if not pau and ((op == 6 and w >> 6 & 3 == 3) or (op == 7 and w >> 8 & 7 == 4)):
        return NOP
    if pau and op == 1 and (w >> 10 & 7) == 5:          # time half: keep H >= 256 (ISA constraint)
        w = 1 << 13 | 5 << 10 | 1 << 9 | rng.randrange(256, 512)
    return w


def pau_program(rng: random.Random) -> tuple[list[int], list[int], int, int]:
    """A loop of PAU traffic: TX and RX on, data from TX FIFO, received bits to RX FIFO."""
    def flags(tx_rx: bool) -> str:
        f = [k for k in ("stuff", "crc") if rng.random() < .5]
        if rng.random() < (.85 if tx_rx else .5):
            f.append("monitor")
        return "|".join((["tx", "rx"] if tx_rx or rng.random() < .6 else [rng.choice(["tx", "rx"])]) + f)
    stat_pool = rng.sample(list(PAU_STATUS_NAMES), 3)
    wait_pool = [s for s in ("tx_idle", "tx_ready", "rx_ready") if s in stat_pool] or [stat_pool[0]]
    body = [f"out pins, {rng.choice([8, 16])} auto"]
    for _ in range(rng.randrange(4, 16)):
        k = rng.random()
        n = rng.choice([1, 2, 3, 5, 8, 16, rng.randrange(1, 17)])
        body.append(
            f"out pins, {n} auto" if k < .3 else
            f"in pins, {rng.randrange(1, 5)} auto" if k < .52 else
            "pau crc_append" if k < .59 else
            f"pau crc_feed {n}" if k < .64 else
            "pau crc_reset" if k < .69 else
            f"set pau_ctl, {flags(False)}" if k < .76 else
            f"time now + {rng.randrange(1, 6)}\n    set pau_ctl, {flags(False)} @t" if k < .82 else
            f"wait 1 pau {rng.choice(wait_pool)}" if k < .87 else
            f"jmp pau {rng.choice(stat_pool)}, loop" if k < .90 else
            "pau tx_abort" if k < .92 else
            "mov x, status\n    mov isr, x" if k < .95 else
            f"time half {rng.randrange(1, 5)}" if k < .98 else      # H changes while it runs
            "nop")
    init_h = f"time half {rng.randrange(1, 5)}\n    " if rng.random() < .4 else ""
    init_at = (f"time now + {rng.randrange(1, 6)}\n    set pau_ctl, {flags(True)} @t"
               if rng.random() < .4 else f"set pau_ctl, {flags(True)}")
    src = ("    set pindirs, 3\n    " + init_h + init_at + "\n.wrap_target\nloop:\n    "
           + "\n    ".join(body) + "\n.wrap\n")
    prog = assemble(src)
    return (list(prog), list(prog.cfg.get("cond_cfg", chip.Chip().sms[0].cond_cfg)),
            prog.cfg["wrap_bottom"], prog.cfg["wrap_top"])


def timed_loop(rng: random.Random, pau: bool) -> list[int]:
    """A loop of time work: T from now or the last event, timed writes on a cadence (often on
    the timed outputs), samples at T, waits for T and for events, measures, random words."""
    time_ = lambda top, d: 1 << 13 | top << 10 | 1 << 9 | d                    # noqa: E731
    lead = lambda: rng.choice([1, rng.randrange(1, 64), rng.randrange(64, 512)])  # noqa: E731
    body = [time_(7, lead()), time_(2, lead())]                     # S, then T = now + d
    for _ in range(rng.randrange(4, 24)):
        k = rng.random()
        at, plus = rng.random() < .85, rng.random() < .6
        body.append(
            7 << 13 | at << 12 | (at and plus) << 11 | rng.randrange(2) << 8 | rng.randrange(256)
            if k < .3 else                                          # SET PINS / PINDIRS
            3 << 13 | at << 12 | (at and plus) << 11 | (rng.random() < .2) << 5
            | (rng.random() < .5) << 4 | rng.randrange(16) if k < .45 else   # OUT PINS / PINDIRS
            2 << 13 | 1 << 12 | plus << 11 | (rng.random() < .5) << 4 | rng.randrange(16)
            if k < .55 else                                         # IN PINS @t
            time_(rng.choice([0, 0, 1, 2, 3, 4]), lead()) if k < .64 else
            1 << 13 | 2 << 10 | rng.choice([2, 2, 3]) if k < .7 else    # T = now + X / Y
            5 << 13 if k < .75 else                                 # WAIT until t
            5 << 13 | 1 << 10 | rng.randrange(3) << 8 | rng.choice([0, 0x80, 0x80, 0x1000])
            if k < .82 else                                         # WAIT event
            1 << 13 | 6 << 10 | rng.randrange(2) << 7 | rng.randrange(2) << 3 if k < .86 else
            0xC080 | rng.randrange(1, 8) if k < .88 else            # FLUSH
            random_word(rng, pau))
    return body


def random_sm(rng: random.Random, pau: bool, size: int = IMEM_WORDS,
              pau_prog: bool | None = None) -> tuple[StateMachine, int]:
    """A random configuration and program in the first `size` words (NOPs after)."""
    is_pau_prog = pau and (pau_prog if pau_prog is not None else size == IMEM_WORDS and rng.random() < .7)
    pau_cond = None
    pau_wrap = None
    if is_pau_prog:
        prog_w, pau_cond, wb, wt = pau_program(rng)
        base = rng.randrange(size - len(prog_w) + 1)
        words = [NOP] * base + prog_w + [NOP] * (IMEM_WORDS - base - len(prog_w))
        pau_wrap = (base + wb, base + wt)
        loop = None
    else:
        loop = timed_loop(rng, pau) if rng.random() < .6 else None
        if loop:
            loop = loop[:size]
            base = rng.randrange(size - len(loop) + 1)
            words = [NOP] * base + loop + [NOP] * (IMEM_WORDS - base - len(loop))
        else:
            words = [random_word(rng, pau) for _ in range(size)] + [NOP] * (IMEM_WORDS - size)
    width = rng.choice([1, 5, 8, 15, 16, 32, rng.randrange(1, 33)])
    pin_mask = rng.choice([0xFFFF, 0xFFFF, rng.randrange(1 << 16)])
    tpin = lambda: rng.randrange(16) | (rng.random() < .7) << 4      # noqa: E731
    out_base, set_base = rng.randrange(16), rng.randrange(16)
    near = lambda: rng.choice([out_base, set_base]) + rng.randrange(4) & 15 | 16   # noqa: E731
    out_timed = (near() if rng.random() < .8 else tpin()) | (near() if rng.random() < .6 else tpin()) << 8
    pau_mode = rng.randrange(1 << 16) & chip.PAU_MODE_BITS
    pau_code = rng.choice([*PAU_CODES.values(), rng.randrange(1 << 16)])
    if pau and (pau_mode >> 4 & 1):                     # EXT = 1: level codes only (ISA.md)
        pau_code = rng.choice([PAU_CODES["nrz"], PAU_CODES["nrzi"]])
    sm = StateMachine(
        words, fifo_depth=FIFO_DEPTH,
        in_base=rng.randrange(16), out_base=out_base, set_base=set_base,
        set_count=rng.randrange(8),
        cond_cfg=[rng.randrange(256) for _ in range(4)],
        push_thresh=rng.randrange(16), pull_thresh=rng.randrange(16),
        pau_mode=pau_mode, pau_code=pau_code,
        pau_cfg=rng.randrange(4), pau_half=rng.choice([256, 300, 333, 512, 640, rng.randrange(256, 2048)]),
        crc_cfg=(width - 1) | rng.randrange(4) << 5, crc_poly=rng.randrange(1 << 32),
        crc_res=rng.randrange(1 << 32), pin_mask=pin_mask,
        unit=rng.choice([0, 0, 0, 1, 2, 3, 3, 4, 4, 5, 8, rng.randrange(16)]),
        tick_pins=tpin() | tpin() << 8, out_timed=out_timed)
    if is_pau_prog:
        sm.pau_mode = sm.pau_mode & ~0xF00 | rng.randrange(1, 7) << 8   # stuffing often
        sm.set_base, sm.set_count = out_base, 2
        sm.unit = 8                                     # time half 1..4 -> 256..1024 ticks
        sm.tick_pins = (out_base | 16) | (((out_base + 1) & 15) | 16) << 8
        sm.cond_cfg = pau_cond
        sm.wrap_bottom, sm.wrap_top = pau_wrap
        t0 = out_base | (16 if rng.random() < .6 else 0)
        t1 = ((out_base + 1) & 15) | (16 if rng.random() < .6 else 0)
        sm.out_timed = t0 | t1 << 8
    elif loop:
        sm.set_count = rng.randrange(1, 8)
        sm.wrap_bottom, sm.wrap_top = base + 2, base + len(loop) - 1
    else:
        n = rng.randrange(8, size + 1)
        sm.wrap_bottom = rng.randrange(n)
        sm.wrap_top = rng.randrange(sm.wrap_bottom, n)
    sm.shift_in_right, sm.shift_out_right = rng.random() < .5, rng.random() < .5
    sm.fifo_split_cfg = rng.randrange(32)
    sm.reset(base if (is_pau_prog or loop) else rng.randrange(size))     # the host presets PC, X, Y
    sm.x = rng.choice([0, 769, 1025, 1023, rng.randrange(1 << 16)])   # T = now + X by a clock edge
    sm.y = rng.randrange(1 << 16)
    return sm, rng.choice([0xFF, rng.randrange(1 << 10)])


class Bench:
    """The RTL SM with the IMEM, the pin latches and the FIFO fronts of the model around it."""

    def __init__(self, net: Netlist, sm: StateMachine, irq_mask: int) -> None:
        self.c = c = Core(net)
        self.sm, self.irq_mask = sm, irq_mask
        self.instr = 0
        for k in ("en", "run", "reset", "rcv", "now", "now_n", "h_we", "h_addr", "h_wdata", "gpio_in",
                  "latch_out", "latch_dir", "tout_lost", "ev_v", "ev_t", "ev_l", "ev_a_lvl",
                  "tx_empty", "tx_data", "rx_full", "tx_fifo_empty", "rx_fifo_full", "peer_irq",
                  "in_we", "in_idx", "in_val"):
            c.set(k, 0)
        c.set("rst_n", 0)
        self.clock()
        c.set("rst_n", 1)
        writes = [(a, sm_register(sm, a, irq_mask)) for a in CONFIG_REGS]
        writes += [(COND_CFG, s << 8 | b) for s, b in enumerate(sm.cond_cfg)]
        for addr, word in writes:
            self.host(addr, word)
            self.clock()
        self.host(None)
        c.set("reset", 1)                                # CTRL.RESET: the model's reset state
        self.clock()
        c.set("reset", 0)
        for addr, word in ((PC, sm.pc), (0x12, sm.x), (0x13, sm.y)):   # stopped: PC, X, Y preset
            self.host(addr, word)
            self.clock()
        self.host(None)
        for k in ("en", "run", "rcv"):
            c.set(k, 1)

    def host(self, addr: int | None, word: int = 0) -> None:
        self.c.set("h_we", addr is not None)
        self.c.set("h_addr", addr or 0)
        self.c.set("h_wdata", word)

    def clock(self) -> None:
        self.c.set("instr", self.instr)
        self.c.eval()
        addr = self.c.get("imem_addr")
        self.c.clock()
        self.instr = self.sm.memory[addr]

    def inputs(self) -> None:
        """The inputs from the model's state now: the start of the next clock."""
        c, sm = self.c, self.sm
        c.set("now", sm.now >> 8)
        c.set("now_n", (sm.now >> 8) + 1 & 0xFFFFFF)
        c.set("gpio_in", sm.gpio_in)
        c.set("latch_out", sm.bus.out)
        c.set("latch_dir", sm.bus.dirs)
        c.set("tx_empty", not sm.tx_fifo)
        c.set("tx_data", sm.tx_fifo[0] if sm.tx_fifo else 0)
        c.set("rx_full", len(sm.rx_fifo) >= FIFO_DEPTH)
        c.set("tx_fifo_empty", sm.tx_level == 0)
        c.set("rx_fifo_full", sm.rx_level >= sm.rx_capacity)
        c.set("peer_irq", bits(sm.peer_irq_flags))
        c.set("ev_a_lvl", sm._ch_a_delivered[-1][1] if sm._ch_a_delivered else sm._ch_a_base_level)

    def events(self, evs: list[tuple[int, int, int] | None]) -> None:
        """The events due next clock: A0, A1, B0, B1 as (instant, level), or None."""
        c = self.c
        c.set("ev_v", sum(1 << i for i, e in enumerate(evs) if e))
        c.set("ev_t", sum(e[0] << 32 * i for i, e in enumerate(evs) if e))
        c.set("ev_l", sum(e[1] << i for i, e in enumerate(evs) if e))

    def read(self, addr: int) -> int:
        self.c.set("h_addr", addr)
        self.c.eval()
        return self.c.get("h_rdata")


def random_events(rng: random.Random, now: int, paired: bool = False,
                  pau: bool = False, t_cur: int | None = None) -> list[tuple[int, int] | None]:
    """Events due at the clock after `now` (ticks): per channel none, one or two, in time order,
    from the halves ISA.md's latency rule delivers then; now and then far from them. paired: B
    mostly has events when A has, often at the same instants (the A/B order's ties) or clustered
    around T so both channels hold stale (<= T) and fresh (> T) heads for `wait event any after t`."""
    evs: list[tuple[int, int] | None] = []
    near_t = paired and not pau and t_cur is not None and rng.random() < .5
    for ch in range(2):
        if paired and not pau:
            a = (rng.random() < .3 if ch == 0
                 else (evs[0] is not None and rng.random() < .85) or rng.random() < .15)
            b = rng.random() < .5 * a
        else:
            a = rng.random() < .04 if not (paired and ch) else evs[0] is not None and rng.random() < .8
            b = rng.random() < .3 * a and not (pau and ch == 1)
        lv0 = rng.randrange(2)
        t_prev = None
        for k, on in enumerate((a, b)):
            close = now - 256 + 128 * k
            if near_t:
                off = rng.choice([-100, -1, 0, 1, 2, 50])
                t = (t_cur + off) if t_prev is None else (t_prev + rng.choice([0, 1, 2, 50]))
                t_prev = t
            else:
                t = (close - rng.randrange(129) if (pau or rng.random() < .9) else rng.randrange(1 << 32))
            lv = (lv0 ^ k) if pau else rng.randrange(2)
            evs.append((t & 0xFFFFFFFF, lv) if on else None)
        if evs[-2] is None and evs[-1] is not None:      # one event: in slot 0
            evs[-2], evs[-1] = evs[-1], None
    if evs[0] and evs[2] and rng.random() < (.4 if paired else .3):   # A and B at one instant
        evs[2] = (evs[0][0], evs[2][1])
    return evs


def compare_state(c: Core, sm: StateMachine, pau: bool = False) -> list[str]:
    g = c.get
    checks = [
        ("pc", g("pc"), sm.pc), ("x", g("x"), sm.x), ("y", g("y"), sm.y),
        ("isr", g("isr"), sm.isr), ("osr", g("osr"), sm.osr),
        ("isr_cnt", g("isr_cnt"), sm.isr_count), ("osr_cnt", g("osr_cnt"), sm.osr_count),
        ("stalled", g("stalled"), int(sm.stalled)), ("irq", g("irq"), bits(sm.irq_flags)),
        ("tmo_flag", g("tmo_flag"), int(sm.timeout_flag)),
        ("cond", g("cond"), sum(v << 8 * i for i, v in enumerate(sm.cond))),
        ("T", g("t_cur"), sm.T), ("E", g("e_cur"), sm.E), ("S", g("step_s"), sm.S),
        ("H", g("half"), sm.H), ("passed", g("passed"), int(sm.passed)),
        ("late", g("late"), int(sm.late)), ("overrun", g("overrun"), int(sm.overrun)),
        ("ev_level", g("ev_level"), sm.event_level), ("ev_chan", g("ev_chan"), sm.event_channel),
        ("tw_queue", g("q_n"), len(sm.tw_queue)),
        ("ev_a", g("ea_n"), len(sm.ev_a)), ("ev_b", g("eb_n"), len(sm.ev_b)),
    ]
    if pau:
        checks += [
            ("pau_ctl", g("u_pau.ctl"), sm.pau_ctl),
            ("tx_queue", g("u_pau.tq_len"), len(sm.tx_queue)),
            ("rx_queue", g("u_pau.rq_len"), len(sm.rx_queue)),
            ("crc_append", g("u_pau.a_cnt"), sm.tx_append),
            ("crc", g("u_pau.crc_r"), sm.crc),
            ("bit_err", g("u_pau.t_err"), int(sm.tx_bit_err)),
            ("stuff_err", g("u_pau.r_serr"), int(sm.rx_stuff_err)),
            ("rx_ovr", g("u_pau.r_ovr"), int(sm.rx_overrun)),
        ]
    return [f"{n}: rtl={h:#x} model={e:#x}" for n, h, e in checks if h != e]


def run_program(net: Netlist, rng: random.Random, cycles: int, pau: bool,
                verbose: bool) -> list[str]:
    sm, irq_mask = random_sm(rng, pau)
    b = Bench(net, sm, irq_mask)
    c = b.c
    regs = [a for a in [*range(1, 32), *range(0x30, 0x3C)] if a != FIFO_LEVEL]
    paired = rng.random() < .4
    loop_a = pau and rng.random() < .8
    pending_a: list[tuple[int, int]] = []
    pending_b: list[tuple[int, int]] = []
    lvl_a, lvl_b = 0, sm.pau_mode >> 5 & 1
    clk_per = rng.randrange(2, 6)
    clk_off = rng.randrange(256)
    for cyc in range(cycles):
        if loop_a:
            # Deliver looped TX edges (channel A) and EXT clock edges (channel B) in the 2-bank window
            # for clock cyc+1 (now_next = sm.now + 256): bank 0 (sm.now-384, sm.now-256], bank 1 (sm.now-256, sm.now-128]
            nxt: list[tuple[int, int] | None] = [None, None, None, None]
            if sm._ext and cyc % clk_per == 0:
                lvl_b ^= 1
                pending_b.append(((sm.now + clk_off) & 0xFFFFFFFF, lvl_b))
            for ch, pend in ((0, pending_a), (1, pending_b)):
                keep = []
                b0 = b1 = None
                for inst, lv in pend:
                    d = sdiff(inst, (sm.now - 128) & 0xFFFFFFFF)
                    if d > 0:
                        keep.append((inst, lv))
                    elif d > -128:
                        b1 = (inst, lv)
                    elif d > -256:
                        b0 = (inst, lv)
                if b0 and b1 and b0[1] == b1[1]:
                    b1 = None
                pend[:] = keep
                nxt[2 * ch] = b0
                nxt[2 * ch + 1] = b1
                if nxt[2 * ch] is None and nxt[2 * ch + 1] is not None:
                    nxt[2 * ch], nxt[2 * ch + 1] = nxt[2 * ch + 1], None
        else:
            nxt = random_events(rng, sm.now, paired, pau, sm.T)
        b.inputs()
        b.events(nxt)
        irq_w = rng.randrange(1 << 16) if rng.random() < .03 else None
        b.host(IRQ if irq_w is not None else None, irq_w or 0)
        c.set("instr", b.instr)
        c.eval()
        out = {k: c.get(k) for k in ("tx_pop", "rx_push", "rx_data", "out_we", "out_val", "dir_we",
                                     "dir_val", "te_we", "te_val", "te_d", "tout", "tout_on",
                                     "pau_pin", "pau_on", "pau_val", "pau_hit", "pau_d",
                                     "peer_we", "peer_idx", "peer_val", "imem_addr")}
        tx_len, rx_len = len(sm.tx_fifo), len(sm.rx_fifo)
        latch, dirs, peer = sm.bus.out, sm.bus.dirs, bits(sm.peer_irq_flags)

        sm.step()
        if irq_w is not None:                            # lands at the end of the clock
            for i in range(8):
                if irq_w >> i & 1:
                    sm.irq_flags[i] = False
                if irq_w >> (8 + i) & 1:
                    sm.irq_flags[i] = True
        c.clock()
        b.instr = sm.memory[out["imem_addr"]]
        if loop_a:
            for inst, pin, val, oe in sm.edges_out:
                if pin == sm.out_base and val != lvl_a:
                    lvl_a = val
                    if rng.random() < .97:              # occasional drop tests monitor / stuff errors
                        pending_a.append((inst, val))
        for i, e in enumerate(nxt):                      # step 1.2 of the next clock (the RTL
            if e:                                        # queues them at this clock's end)
                sm.deliver_event(i >> 1, *e)

        # the latches after the edge: the writes, then the timed outputs' edges
        out_l = latch & ~out["out_we"] | out["out_val"] & out["out_we"]
        launches = {}
        for j in range(2):
            if out["te_we"] >> j & 1:
                p = out["tout"] >> 4 * j & 15
                out_l = out_l & ~(1 << p) | (out["te_val"] >> j & 1) << p
                if out["te_d"] >> 8 * j & 0xFF:
                    launches[p] = (out["te_d"] >> 8 * j & 0xFF, out["te_val"] >> j & 1)
        pau_m = pau_v = 0
        for j in range(2):
            p = (out["pau_pin"] + j) & 15
            on, val = out["pau_on"] >> j & 1, out["pau_val"] >> j & 1
            pau_m |= on << p
            pau_v |= (on & val) << p
            if out["pau_hit"] >> j & 1:
                launches[p] = (out["pau_d"], val if on else None)
        pushed = len(sm.rx_fifo) > rx_len
        peer_rtl = peer
        if out["peer_we"]:
            peer_rtl = peer & ~(1 << out["peer_idx"]) | out["peer_val"] << out["peer_idx"]
        errs = [f"{n}: rtl={h} model={e}" for n, h, e in [
            ("tx_pop", out["tx_pop"], int(len(sm.tx_fifo) < tx_len)),
            ("rx_push", out["rx_push"], int(pushed)),
            ("rx_data", out["rx_data"] if pushed else 0, sm.rx_fifo[-1] if pushed else 0),
            ("gpio_out", hex(out_l), hex(sm.bus.out)),
            ("pindirs", hex(dirs & ~out["dir_we"] | out["dir_val"] & out["dir_we"]), hex(sm.bus.dirs)),
            ("timed launches", launches, sm.launches),
            ("peer_irq", peer_rtl, bits(sm.peer_irq_flags)),
            ("pins", hex(sm.bus.out & ~pau_m | pau_v & pau_m), hex(sm.apply_pau_override(sm.bus.out))),
        ] if h != e]
        errs += compare_state(c, sm, pau)
        if cyc % 8 == 0 or errs:
            b.inputs()
            errs += [f"reg {a:#04x}: rtl={b.read(a):#06x} model={sm_register(sm, a, irq_mask):#06x}"
                     for a in regs if b.read(a) != sm_register(sm, a, irq_mask)]
        if errs:
            if verbose:
                print("\n".join(sm.history))
            return [f"cycle {cyc}: {e}" for e in errs]

        # the world between clocks
        if rng.random() < .3:
            sm.gpio_in ^= 1 << rng.randrange(16)
        if rng.random() < .3 and len(sm.tx_fifo) < FIFO_DEPTH:
            sm.tx_fifo.append(rng.randrange(1 << 16))
        if rng.random() < .2 and sm.rx_fifo:
            sm.rx_fifo.popleft()
        if rng.random() < .03:
            sm.peer_irq_flags[rng.randrange(8)] ^= True
    return []


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--programs", type=int, default=50)
    ap.add_argument("--cycles", type=int, default=300)
    ap.add_argument("--pau", action="store_true", help="programs use the PAU")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the model's trace on a mismatch")
    args = ap.parse_args()
    t0 = time.time()
    net = Netlist(build(SOURCES, "ts_sm"))
    print(f"netlist built in {time.time() - t0:.1f} s")
    fails = 0
    for p in range(args.programs):
        rng = random.Random(args.seed * 100_003 + p)
        errs = run_program(net, rng, args.cycles, args.pau, args.verbose)
        if errs:
            fails += 1
            print(f"program {p} (seed {args.seed}):", *errs[:8], sep="\n  ")
    print(f"{args.programs - fails}/{args.programs} programs agree, {args.cycles} clocks each, "
          f"{time.time() - t0:.0f} s")
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()
