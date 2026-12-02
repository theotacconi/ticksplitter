"""chip_lockstep.py - the whole chip core (src/ticksplitter.v: SMs, FIFOs, time, timed inputs'
calibration, pins and timed outputs, host registers) against sim/model/chip.py, every clock,
through Verilator (vsim.py).

LockstepChip is a chip.Chip that clocks the RTL beside the model: every clock compares the pads
(as each clock's edges leave them), the timed outputs' launches (placer enables, pins and tap
counts), HOST_IRQ and the word a host access reads (REG_RD, RX_POP, IMEM_RD), and every few clocks
every register of every SM and of the chip. Around the core, as the top level puts it: the IMEMs
and FIFO SRAMs are Python lists behind its memory ports, with the macros' timing (a read's word a
clock later, a write holds the output); the timed inputs' front ends (src/tick_in.v) are the
model's captures, formatted as tick_in.v outputs them for each channel's pin, and the reference
line's codes. Anything that drives a Chip drives it: host.Host, test/shared/bench.Bench.

The fuzz loads random programs and configurations into both SMs (sm_fuzz.py's) and runs random
host traffic (register writes and reads, FIFO words, IMEM reads, CTRL with EN, RESET and STEP,
TICK_CFG, PIN_INV, NOW) and pins with edges anywhere in the clock:

    python3 test/lockstep/chip_lockstep.py [--seed N] [--runs N] [--cycles N]
"""
from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
from vsim import VSim                                                   # noqa: E402

from asm import IMEM_WORDS, Program                                     # noqa: E402
from chip import (CLK_TICKS, COUNTS, CTRL, GPIO, IRQ, ISR, NOW_HI, NOW_LO, OP_IMEM_RD,  # noqa: E402
                  OP_IMEM_WR, OP_REG_RD, OP_REG_WR, OP_RX_POP, OP_TX_PUSH, OSR, PADS_BIDIR,
                  PIN_INV, SHARE, T_HI, T_LO, TICK_CFG, TT_PADS, FIFO_SPLIT, PAU_CFG, PAU_CODE, X, Y, Chip, placer_sel)
from emu import pad_outputs                                             # noqa: E402
from host import Host                                                   # noqa: E402
from sm_fuzz import random_sm, random_word                              # noqa: E402

SOURCES = ["pau.v", "ts_sm.v", "fifo.v", "ticksplitter.v"]
SM_REGS = [*range(0x20), *range(0x30, 0x3F)]
CHIP_REGS = [a for a in range(0x20, 0x30) if a != NOW_LO]     # NOW_LO: a read snapshots NOW_HI


class Mismatch(AssertionError):
    pass


class LockstepChip(Chip):
    """chip.Chip with the RTL clocked beside it; a difference raises Mismatch."""

    sweep_every = 16                     # clocks between full register comparisons

    def __init__(self, n_sm: int = 2, fifo_depth: int = 4, spi_word_clocks: int = 96,
                 pads: tuple[int, int, int] = TT_PADS) -> None:
        super().__init__(n_sm, fifo_depth, spi_word_clocks, pads)
        assert pads == TT_PADS, "the RTL core is built with the Tiny Tapeout pads"
        self.rtl = VSim(SOURCES, "ticksplitter", {"N_SM": n_sm})
        self.pl_sel = [0] * 2                     # each placer's select
        self.pl_hold = [False] * 2                # a placed edge the clock before
        self.imem = [[0] * IMEM_WORDS for _ in range(n_sm)]
        self.ram = [[0] * 256 for _ in range(n_sm)]
        self.im_out = [0] * n_sm
        self.ram_out = [0] * n_sm
        self.imem_due: int | None = None         # an IMEM_RD's word, due on the RTL next clock
        self.model_only = False
        self.drive_pins = None                   # optional per-clock pin feeder for fuzzing
        r = self.rtl
        for k in ("h_valid", "h_op", "h_sm", "h_addr", "h_wdata", "pin_in", "imem_rdata", "ram_rdata",
                  "tk_ev", "tk_k0", "tk_k1", "tk_lvl", "ref_k0", "ref_k1"):
            r[k] = 0
        r["rst_n"] = 0
        r.tick()
        r["rst_n"] = 1

    # ------------------------------------------------------------------ the clock

    def step(self, cycles: int = 1) -> None:
        if self.model_only:
            return super().step(cycles)
        for _ in range(cycles):
            self._clock(None)

    def host(self, op: int, n: int, addr: int = 0, word: int = 0) -> int:
        return self._clock((op, n, addr, word))

    def _front_ends(self) -> None:
        """The front ends' codes at this clock's start: the halves of the clock before, which
        the model delivered for the next clock at the end of its step."""
        r, n_ch = self.rtl, 2                    # the lines, shared by the SMs (SHARE)
        due = self.now                           # the model has stepped: its now is the next clock
        by_pin: dict[int, list] = {}
        for bank, pin, close, k, level in self.delivered:
            assert close == (due - 2 * CLK_TICKS + 128 * bank) & 0xFFFFFFFF, "front-end timing"
            by_pin.setdefault(pin, []).append((bank, k, level))
        sel = r["tk_pin"]
        ev = k0 = k1 = lvl = 0
        for c in range(n_ch):
            on, pin = sel >> (5 * c + 4) & 1, sel >> 5 * c & 15
            if on:
                for bank, k, level in sorted(by_pin.get(pin, [])):
                    ev |= 1 << (2 * c + bank)
                    if bank:
                        k1 |= k << 8 * c
                    else:
                        k0 |= k << 8 * c
                lvl |= self._deliv_level[pin] << c
        r["tk_ev"], r["tk_k0"], r["tk_k1"], r["tk_lvl"] = ev, k0, k1, lvl
        r["ref_k0"] = r["ref_k1"] = self.ref_code

    def _clock(self, access: tuple[int, int, int, int] | None) -> int:
        r, n_sm = self.rtl, len(self.sms)
        if self.drive_pins is not None:
            self.drive_pins()
        # the model first: the front ends' codes come from its captures of this clock
        if access is None:
            value = None
            super().step()
        else:
            self.model_only = True
            value = super().host(*access)
            self.model_only = False

        r["pin_in"] = self.pin_in
        r["imem_rdata"] = sum(w << 16 * i for i, w in enumerate(self.im_out))
        r["ram_rdata"] = sum(w << 16 * i for i, w in enumerate(self.ram_out))
        r["h_valid"] = access is not None
        if access is not None:
            op, n, addr, word = access
            r["h_op"], r["h_sm"], r["h_addr"], r["h_wdata"] = op, n, addr, word
        self._front_ends()
        r.eval()
        if self.imem_due is not None:
            self._check("IMEM_RD word", r["h_imem_rdata"], self.imem_due)
            self.imem_due = None
        rtl_read = r["h_rdata"]
        im_addr, im_we, im_wdata = r["imem_addr"], r["imem_we"], r["imem_wdata"]
        ram = [(r["ram_addr"] >> 8 * i & 0xFF, r["ram_we"] >> i & 1, r["ram_re"] >> i & 1,
                r["ram_wdata"] >> 16 * i & 0xFFFF) for i in range(n_sm)]
        r.tick()
        for i in range(n_sm):
            a = im_addr >> 8 * i & 0xFF
            if im_we >> i & 1:
                self.imem[i][a] = im_wdata
            else:
                self.im_out[i] = self.imem[i][a]
            a, we, re_, wd = ram[i]
            if we:
                self.ram[i][a] = wd
            elif re_:
                self.ram_out[i] = self.ram[i][a]

        if access is not None:
            op = access[0]
            if op in (OP_REG_RD, OP_RX_POP):
                self._check(f"host read {access}", rtl_read, value)
            elif op == OP_IMEM_RD:
                self.imem_due = value
        r["h_valid"] = 0
        r.eval()
        out, oe = self._pads_after()
        self._check("pads", r["pin_out"], out)
        self._check("pad enables", r["pin_oe"], oe)
        self._check("HOST_IRQ", r["host_irq"], self.host_irq)
        self._check_placers()
        if self.cycle % self.sweep_every == 0:
            self.compare_registers()
        return value

    def _pads_after(self) -> tuple[int, int]:
        """The pads after this clock's edges (a timed output's after its delay), with GPIO and
        PIN_INV as the clock left them."""
        out = self.bus.out
        for sm in self.sms:
            out = sm.apply_pau_override(out)
        return pad_outputs(out, self.bus.dirs, self.bus.od_mask, self.pads_out, self.pads_bidir,
                           self.bus.inv_mask)

    def _check_placers(self) -> None:
        """The timed outputs in use, and each one's select: of its timed edge; else, the clock
        after a placed one (n != 0), the same (the edge may still be in the line); else 0."""
        r = self.rtl
        en, pins, taps = r["pl_en"], r["pl_pin"], r["pl_n"]
        rtl = {pins >> 4 * p & 15 for p in range(2) if en >> p & 1}
        model = set().union(*(sm._timed_out_pins() for sm in self.sms))
        self._check("timed outputs", sorted(rtl), sorted(model))
        for p in range(2):
            pin = pins >> 4 * p & 15
            if pin in self.launches:
                self.pl_sel[p] = placer_sel(self.launches[pin][0], self.placer_g)
                self.pl_hold[p] = self.pl_sel[p] != 0
            else:
                self.pl_sel[p] = self.pl_sel[p] if self.pl_hold[p] else 0
                self.pl_hold[p] = False
            if en >> p & 1:
                self._check(f"placer {p} select (pin {pin})", taps >> 9 * p & 0x1FF, self.pl_sel[p])

    # ------------------------------------------------------------------ comparisons

    def peek(self, n: int, addr: int) -> int:
        """Register `addr` of SM n as a REG_RD would read it now, without a clock."""
        r = self.rtl
        r["h_op"], r["h_sm"], r["h_addr"] = OP_REG_RD, n, addr
        r.eval()
        return r["h_rdata"]

    def compare_registers(self) -> None:
        for n in range(len(self.sms)):
            for addr in SM_REGS:
                self._check(f"SM {n} register {addr:#04x}", self.peek(n, addr), self.reg_read(n, addr))
        for addr in CHIP_REGS:
            self._check(f"chip register {addr:#04x}", self.peek(0, addr), self.reg_read(0, addr))

    def _check(self, what: str, rtl, model) -> None:
        if rtl != model:
            fmt = (lambda v: f"{v:#x}") if isinstance(rtl, int) else str
            raise Mismatch(f"clock {self.cycle}: {what}: rtl={fmt(rtl)} model={fmt(model)}")


# ---------------------------------------------------------------------- fuzz

PAU_PIN_PAIRS = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 5), (5, 6), (6, 7), (11, 12), (12, 13), (13, 14)]


def random_load(chip: LockstepChip, host: Host, n: int, rng: random.Random, ticks: bool = True,
                pau_prog: bool = False, used_pins: int = 0) -> bool:
    """A random program and configuration (sm_fuzz.py's) into SM n; ticks=False leaves the timed
    input channels off."""
    size = 64 if pau_prog else rng.choice([32, 64, 64, IMEM_WORDS])   # short loads: more clocks running
    sm, irq_mask = random_sm(rng, pau=True, size=size, pau_prog=pau_prog)
    fields = ("wrap_bottom", "wrap_top", "in_base", "out_base", "set_base", "set_count", "pin_mask",
              "shift_in_right", "shift_out_right", "push_thresh", "pull_thresh", "pau_mode",
              "pau_code", "pau_cfg", "crc_cfg", "crc_poly", "crc_res", "unit", "tick_pins",
              "out_timed")
    cfg = {f: getattr(sm, f) for f in fields}
    cfg.update(cond_cfg=tuple(sm.cond_cfg), pau_half=sm.H, fifo_split=sm.fifo_split_cfg, start=sm.pc,
               strict=rng.random() < .25)
    if pau_prog and ticks:
        # Both channels on pins with input and output pads (TT_PADS).
        free = [ab for ab in PAU_PIN_PAIRS if not (used_pins & (1 << ab[0] | 1 << ab[1]))]
        pa, pb = rng.choice(free or PAU_PIN_PAIRS)
        t0, t1 = pa | (cfg["out_timed"] & 16), pb | (cfg["out_timed"] >> 8 & 16)
        cfg.update(out_base=pa, set_base=pa, pin_mask=cfg["pin_mask"] | 1 << pa,
                   tick_pins=(pa | 16) | (pb | 16) << 8, out_timed=t0 | t1 << 8)
    if not ticks:
        cfg.update(tick_pins=0)
    if not pau_prog and rng.random() < .4:               # a square wave on a timed output
        size = 4
        sm.memory[:size] = [1 << 13 | 7 << 10 | 1 << 9 | rng.randrange(150, 512),   # time step S
                            1 << 13 | 2 << 10 | 1 << 9 | rng.randrange(512),        # time now + d
                            7 << 13 | 3 << 11 | 1, 7 << 13 | 3 << 11]               # set pins @t+
        cfg.update(wrap_bottom=2, wrap_top=3, start=0, unit=rng.randrange(3), set_count=1,
                   pin_mask=0xFFFF, out_timed=16 | sm.set_base | rng.randrange(1 << 13) & 0x1F00)
        if rng.random() < .5:                            # or pulses from f ticks into a clock to
            f = rng.randrange(1, 128)                    # the next (the placer's held select), in
            sm.memory[:size] = [1 << 13 | 7 << 10 | 1 << 9 | 128 - f,                # units of 2
                                1 << 13 | 2 << 10 | 1 << 9 | 384 + f,                # ticks
                                7 << 13 | 3 << 11 | 1, 7 << 13 | 3 << 11]
            cfg.update(wrap_bottom=1, unit=1)
    bidir = host.read(0, PADS_BIDIR)[0]
    host.load(n, Program(sm.memory[:size], **cfg),
              open_drain_mask=rng.randrange(256) & bidir if rng.random() < .3 else 0,
              pin_inv=rng.randrange(1 << 16) if rng.random() < .3 else 0)
    return pau_prog


def _pau_feeder(chip: LockstepChip, pau_sms: list[int], rng: random.Random) -> tuple[int, int]:
    """Attach a per-clock channel-A/B driver for PAU SMs; returns (pin mask, loopback mask)."""
    lb_dly: dict[int, int] = {}                          # loopback pin -> wire delay in ticks
    pending: list[tuple[int, int, int]] = []             # (instant, pin, level)
    chans: list[list] = []                               # [pin, next_c, per, off_or_neg, sm, is_lb]
    mask = lb_mask = 0
    for n in pau_sms:
        sm = chip.sms[n]
        pa, pb = sm.tick_pins & 15, sm.tick_pins >> 8 & 15
        ext = bool(sm.pau_mode >> 4 & 1)
        mask |= 1 << pa | (1 << pb if ext else 0)
        is_lb = not ext and rng.random() < .65
        if is_lb:
            lb_mask |= 1 << pa
            lb_dly[pa] = 0 if rng.random() < .15 else rng.randrange(1, 50)
        chans.append([pa, chip.cycle + 1, 0, -1, sm, is_lb])
        if ext:
            # Fixed intra-clock phase keeps channel-B half-period >= 256 ticks (ISA H >= 256).
            chans.append([pb, chip.cycle + 1, rng.randrange(1, 5), rng.randrange(256), sm, False])

    def emit(pin: int, inst: int, val: int) -> None:
        chip.edges_in.append((inst & 0xFFFFFFFF, pin, val))
        chip.pin_in = chip.pin_in & ~(1 << pin) | val << pin

    def drive() -> None:
        if lb_dly:
            for t, pin, val, oe in chip.edges_out:
                if pin in lb_dly:
                    pending.append(((t + lb_dly[pin]) & 0xFFFFFFFF, pin, val if oe else 1))
            keep = []
            for te, pin, val in pending:
                age = (chip.now - te) & 0xFFFFFFFF
                if age < 256:
                    emit(pin, te, val)
                elif age >= 0x80000000:
                    keep.append((te, pin, val))
            pending[:] = keep
        for ch in chans:
            pin, nxt, per, off, sm, is_lb = ch
            if chip.cycle < nxt:
                continue
            if is_lb:
                hi = 18 if (sm.pau_code >> 8 == 0) else 48
                ch[1] = chip.cycle + rng.randrange(6, hi)
                if rng.random() < .5:                    # occasional glitch hits monitor/RX
                    lv = (chip.pin_in >> pin & 1) ^ 1
                    emit(pin, chip.now - rng.randrange(256), lv)
                continue
            if off >= 0:                                 # EXT channel B: one edge per clock max
                lv = (chip.pin_in >> pin & 1) ^ 1
                emit(pin, chip.now - off, lv)
                ch[1] = chip.cycle + per
                continue
            two = rng.random() < .15                     # two edges in one clock (bank 1 + bank 0)
            age1 = rng.randrange(135, 250) if two else rng.randrange(256)
            lv = (chip.pin_in >> pin & 1) ^ 1
            emit(pin, chip.now - age1, lv)
            if two:
                emit(pin, chip.now - rng.randrange(5, 120), lv ^ 1)
            h_clk = max(1, min(4, sm.H >> 8))
            ch[1] = chip.cycle + rng.randrange(1, h_clk + 2)

    chip.drive_pins = drive
    return mask, lb_mask


N_SM = 2                                                 # --n-sm


def random_share(chip: LockstepChip, rng: random.Random, pau_sms: list[int]) -> None:
    """Slots and resources (SHARE) dealt among the SMs: each slot and resource to one SM, or
    claimed by several (the highest wins), or by none; the PAU to an SM with a PAU program."""
    n = len(chip.sms)
    share = [0] * n
    for b in range(9):
        if b == 4 and pau_sms and rng.random() < .8:
            share[rng.choice(pau_sms)] |= 1 << b
            continue
        for i in rng.sample(range(n), rng.choice([1, 1, 1, 2, 0])):
            share[i] |= 1 << b
    for i in range(n):
        chip.host(OP_REG_WR, i, SHARE, share[i])


def run(seed: int, cycles: int) -> None:
    rng = random.Random(seed)
    chip = LockstepChip(N_SM, spi_word_clocks=rng.choice([2, 3, 7]))
    host = Host(chip, deal=False)                       # random_share deals SHARE
    pau_sms: list[int] = []
    used_pins = 0
    will_pau = [rng.random() < .6 for _ in chip.sms]
    if len(chip.sms) > 1:                                # before the loads: their RESETs take it
        random_share(chip, rng, [n for n, w in enumerate(will_pau) if w])
    for n in range(len(chip.sms)):
        if random_load(chip, host, n, rng, pau_prog=will_pau[n], used_pins=used_pins):
            pau_sms.append(n)
            sm = chip.sms[n]
            used_pins |= 1 << (sm.tick_pins & 15) | 1 << (sm.tick_pins >> 8 & 15)
    pau_en = sum(1 << n for n in pau_sms)
    pau_mask, lb_mask = _pau_feeder(chip, pau_sms, rng) if pau_sms else (0, 0)
    if lb_mask:                                          # keep looped TX pins uninverted for monitor
        host.write(0, PIN_INV, host.read(0, PIN_INV)[0] & ~lb_mask)
    host.start(rng.randrange(1, 1 << len(chip.sms)) | pau_en)
    loop = rng.random() < .5
    pop = rng.choice([.2, .2, .02])                      # a slow host fills the RX rings
    while chip.cycle < cycles:
        k = rng.random()
        n = rng.randrange(len(chip.sms))
        if chip.now >> 8 & 255 == 255 and k < .3:        # a gain write lands after the window
            chip.host(OP_REG_WR, 0, TICK_CFG, rng.randrange(1 << 16) & ~(1 if pau_mask else 0))
        elif k < .2:                                     # bursts fill the SRAM rings
            for _ in range(rng.choice([1, 1, rng.randrange(2, 150)])):
                chip.host(OP_TX_PUSH, n, 0, rng.randrange(1 << 16))
        elif k < .2 + pop:
            for _ in range(rng.choice([1, 1, rng.randrange(2, 150)])):
                chip.host(OP_RX_POP, n)
        elif k < .45:
            chip.step(rng.randrange(1, 8))
        elif k < .5:
            chip.host(OP_REG_RD, n, rng.choice([rng.randrange(0x30), rng.randrange(0x30, 0x40),
                                                NOW_LO, NOW_HI]))
        elif k < .53:
            chip.host(OP_REG_WR, n, IRQ, rng.randrange(1 << 16))
        elif k < .535:                                   # X, Y, ISR, OSR, the shift counts, T
            addr = rng.choice([X, Y, ISR, OSR, COUNTS, T_LO, T_HI])
            chip.host(OP_REG_WR, n, addr, rng.choice([0, rng.randrange(1 << 16)]))
        elif k < .55:
            reset = rng.randrange(4) if rng.random() < .3 else 0
            step = rng.randrange(4) if rng.random() < .3 else 0
            chip.host(OP_REG_WR, 0, CTRL, rng.randrange(4) | reset << 4 | step << 8)
        elif k < .56 and not chip.stepping >> n & 1:      # not the port of a stepping SM
            chip.host(OP_IMEM_RD, n, rng.randrange(IMEM_WORDS))
        elif k < .565:
            chip.host(OP_REG_WR, 0, GPIO, rng.randrange(256))
        elif k < .567 and len(chip.sms) > 1:             # slots and resources change hands
            v = rng.randrange(1 << 4) | chip.share[n] & ~0xF if rng.random() < .7 else rng.randrange(1 << 9)
            moved = (v ^ chip.share[n]) & 0x1F0
            chip.host(OP_REG_WR, n, SHARE, v)
            if moved:                                    # HOST.md: the new owners are RESET
                chip.host(OP_REG_WR, 0, CTRL, chip.en | ((1 << len(chip.sms)) - 1) << 4)
        elif k < .57:
            reg = rng.choice([TICK_CFG, PIN_INV])
            val = rng.randrange(1 << 16)
            if reg == PIN_INV:
                val &= ~lb_mask
            elif pau_mask:
                val &= ~1                                 # raw mode leaves the PAU undefined
            chip.host(OP_REG_WR, 0, reg, val)
        elif k < .58 and not (chip.en | chip.stepping) >> n & 1:
            addr = rng.randrange(IMEM_WORDS)
            if not (chip.sms[n].stalled and addr == chip.sms[n].pc):   # ISA.md, Constraints
                chip.host(OP_IMEM_WR, n, addr, random_word(rng, pau=True))
                chip.step()                              # a clock before the SM can fetch it
        else:
            chip.step(rng.randrange(1, 8))
        if rng.random() < .3:                            # an edge, at a random instant (or at
            tick = [sm.tick_pins >> s & 15 for sm in chip.sms for s in (0, 8)]   # the clock edge)
            p = rng.choice(tick) if rng.random() < .7 else rng.randrange(16)    # in the next clock
            if not (pau_mask >> p & 1):
                chip.pin_in ^= 1 << p
                if rng.random() < .7:
                    chip.edges_in.append(((chip.now - rng.randrange(256)) & 0xFFFFFFFF, p,
                                          chip.pin_in >> p & 1))
        if loop:
            lm = 0xFF & ~pau_mask
            chip.pin_in = chip.pin_in & ~lm | chip.pins[0] & lm


def main(run=run, runs: int = 40, cycles: int = 4000) -> None:
    """`--runs` runs of run(seed, cycles), each from its own seed; exits 1 if one disagrees."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--runs", type=int, default=runs)
    ap.add_argument("--cycles", type=int, default=cycles)
    ap.add_argument("--n-sm", type=int, default=N_SM, choices=(1, 2, 4))
    args = ap.parse_args()
    globals()["N_SM"] = args.n_sm
    t0, fails = time.time(), 0
    for i in range(args.runs):
        try:
            run(args.seed * 100_003 + i, args.cycles)
        except Mismatch as e:
            fails += 1
            print(f"run {i} (seed {args.seed}): {e}")
    print(f"{args.runs - fails}/{args.runs} runs agree, {args.cycles} clocks each, {time.time() - t0:.0f} s")
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()
