#!/usr/bin/env python3
"""cert.py - Static lead certificate for Ticksplitter ISA v1 programs (ISA.md).

Proves, without running, that every timed write (SET/OUT PINS or PINDIRS with @t/@t+, and
SET PAU_CTL @t/@t+) is issued on time (T - now >= 512 ticks and passed = 0) when the SM issues
in k of every 4 clocks (slots = 4, 2, or 1; P = 1024 // k ticks between issue slots).

    python3 sim/model/cert.py file.asm [--slots 4|2|1]
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import heapq
import math
from pathlib import Path
import re
import sys

try:
    from . import asm
except ImportError:
    import asm

INF = math.inf
NINF = -math.inf

# Timed-write threshold and input-event delivery bound (ISA.md: Timed writes, Timed inputs)
MIN_LEAD_TICKS = 512
EVENT_DELIVERY_MAX = 640        # <= 2.5 clocks (close - offset, max 512 + 128)
SAMPLE_MIN_LEAD = -512          # T - now >= -512 => now <= ceil_clk(T) + 512

TIME_OP_STR = {
    0: "+", 1: "-", 2: "now +", 3: "event +", 4: "at least now +", 5: "half", 7: "step",
}


@dataclass(frozen=True)
class _Interval:
    """Unsigned 16-bit register lower/upper bound [lo, hi], plus preset/regs provenance."""
    lo: int
    hi: int | float
    label: str | None = None


@dataclass(frozen=True)
class _State:
    """Abstract state at the start of an SM issue clock."""
    lead: int | float
    s: _Interval
    x: _Interval
    y: _Interval
    osr: _Interval
    age_e: int | float
    e_needs_no_timeout: bool
    tw_gaps: tuple[int | float, ...]
    since_last_tw: tuple[int | float, int | float] | None
    tw_step_safe: bool
    may_pau_tx: bool
    may_pau_rx: bool
    may_crc_append: bool
    cond_dirty: bool


@dataclass
class Certificate:
    """Result of static lead certification."""
    ok: bool
    min_lead: int | float | None
    failures: list[tuple[int, int | None, str, int | float | None]]
    assumptions: list[str]

    def __str__(self) -> str:
        status = "OK" if self.ok else "FAIL"
        if self.min_lead is None:
            lead_str = "None (no timed writes)"
        elif self.min_lead == NINF:
            lead_str = "-inf"
        else:
            lead_str = f"{self.min_lead} ticks ({self.min_lead / 256:.2f} clocks)"
        lines = [f"{status}: min_lead = {lead_str}"]
        if self.assumptions:
            lines.append("Assumptions:")
            lines.extend(f"  - {a}" for a in self.assumptions)
        if self.failures:
            lines.append("Failures:")
            for pc, lno, text, bound in self.failures:
                loc = f"line {lno}" if lno is not None else "line ?"
                if bound is None:
                    why = "unknown jump target (OUT PC)"
                elif bound == NINF:
                    why = "lead = -inf"
                else:
                    why = f"lead = {bound} ticks (< {MIN_LEAD_TICKS})"
                lines.append(f"  pc {pc:3d} ({loc}): {text}  [{why}]")
        return "\n".join(lines)


def source_lines(source: str) -> list[tuple[int, str]]:
    """Map PC 0..N-1 to (1-based line number, stripped instruction text) matching asm.py."""
    out: list[tuple[int, str]] = []
    for line_num, raw in enumerate(source.splitlines(), 1):
        code = re.split(r";|//|#", raw, maxsplit=1)[0].strip()
        if code.startswith("."):
            if code.split()[0].lower() == ".word":
                out.append((line_num, code))
            continue
        while (m := re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.*)$", code)):
            code = m.group(2).strip()
        if code:
            out.append((line_num, code))
    return out


def _add(a: int | float, b: int | float) -> int | float:
    if a == NINF or b == NINF:
        return NINF
    if a == INF or b == INF:
        return INF
    return a + b


def _sub(a: int | float, b: int | float) -> int | float:
    if a == NINF or b == INF:
        return NINF
    if a == INF or b == NINF:
        return INF
    return a - b


def _join_iv(a: _Interval, b: _Interval, widen: bool) -> _Interval:
    lo = min(a.lo, b.lo)
    hi = max(a.hi, b.hi)
    if widen:
        if lo < a.lo:
            lo = 0
        if hi > a.hi:
            hi = INF
    if lo == 0:
        label = None
    elif a.label == b.label:
        label = a.label
    else:
        label = a.label if lo == a.lo and b.label is None else (
            b.label if lo == b.lo and a.label is None else (a.label or b.label)
        )
        if lo != a.lo and lo != b.lo:
            label = None
    return _Interval(lo, hi, label)


def _join_tw_gaps(
    a: tuple[int | float, ...], b: tuple[int | float, ...], widen: bool
) -> tuple[int | float, ...]:
    """Right-aligned elementwise min over up to 4 most recent queued writes."""
    n = max(len(a), len(b))
    if n == 0:
        return ()
    res: list[int | float] = []
    for k in range(n, 0, -1):
        in_a = k <= len(a)
        in_b = k <= len(b)
        if in_a and in_b:
            va, vb = a[-k], b[-k]
            v = min(va, vb)
            if widen and v < va:
                v = NINF
            res.append(v)
        elif in_a:
            res.append(a[-k])
        else:
            res.append(b[-k])
    return tuple(res)


def _join_since(
    a: tuple[int | float, int | float] | None,
    b: tuple[int | float, int | float] | None,
    widen: bool,
) -> tuple[int | float, int | float] | None:
    if a is None:
        return b
    if b is None:
        return a
    lo = min(a[0], b[0])
    hi = max(a[1], b[1])
    if widen:
        if lo < a[0]:
            lo = NINF
        if hi > a[1]:
            hi = INF
    return (lo, hi)


def _join_state(old: _State, new: _State, widen: bool, widen_gaps: bool) -> _State:
    lead = min(old.lead, new.lead)
    if widen and lead < old.lead:
        lead = NINF
    age_e = max(old.age_e, new.age_e)
    if widen and age_e > old.age_e:
        age_e = INF
    return _State(
        lead=lead,
        s=_join_iv(old.s, new.s, widen),
        x=_join_iv(old.x, new.x, widen),
        y=_join_iv(old.y, new.y, widen),
        osr=_join_iv(old.osr, new.osr, widen),
        age_e=age_e,
        e_needs_no_timeout=old.e_needs_no_timeout or new.e_needs_no_timeout,
        tw_gaps=_join_tw_gaps(old.tw_gaps, new.tw_gaps, widen_gaps),
        since_last_tw=_join_since(old.since_last_tw, new.since_last_tw, widen),
        tw_step_safe=old.tw_step_safe and new.tw_step_safe,
        may_pau_tx=old.may_pau_tx or new.may_pau_tx,
        may_pau_rx=old.may_pau_rx or new.may_pau_rx,
        may_crc_append=old.may_crc_append or new.may_crc_append,
        cond_dirty=old.cond_dirty or new.cond_dirty,
    )


def _shift_t_rel(state: _State, d_lo: int | float, d_hi: int | float) -> _State:
    """Shift T relative to past writes by [d_lo, d_hi] (or reset gaps if unknown)."""
    gaps = tuple(_add(g, d_lo) for g in state.tw_gaps)
    since = (
        (_add(state.since_last_tw[0], d_lo), _add(state.since_last_tw[1], d_hi))
        if state.since_last_tw is not None else None
    )
    return _State(
        lead=_add(state.lead, d_lo),
        s=state.s, x=state.x, y=state.y, osr=state.osr,
        age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
        tw_gaps=gaps, since_last_tw=since, tw_step_safe=state.tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )


def _reset_t_rel(state: _State, new_lead: int | float) -> _State:
    """Set T independently of past T (time now + d / time event + d)."""
    gaps = (NINF,) * len(state.tw_gaps)
    since = (NINF, INF) if state.since_last_tw is not None else None
    return _State(
        lead=new_lead,
        s=state.s, x=state.x, y=state.y, osr=state.osr,
        age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
        tw_gaps=gaps, since_last_tw=since, tw_step_safe=state.tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )


def _stall(state: _State, *, clear_tw: bool = False, age_e: int | float = INF,
           e_needs_no_timeout: bool = False, osr: _Interval | None = None) -> _State:
    return _State(
        lead=NINF,
        s=state.s, x=state.x, y=state.y, osr=osr if osr is not None else state.osr,
        age_e=age_e, e_needs_no_timeout=e_needs_no_timeout,
        tw_gaps=() if clear_tw else state.tw_gaps,
        since_last_tw=None if clear_tw else state.since_last_tw,
        tw_step_safe=True if clear_tw else state.tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )


def _advance(state: _State, clocks_p: int) -> _State:
    """Advance now by clocks_p ticks to the next SM issue slot."""
    return _State(
        lead=_sub(state.lead, clocks_p),
        s=state.s, x=state.x, y=state.y, osr=state.osr,
        age_e=_add(state.age_e, clocks_p),
        e_needs_no_timeout=state.e_needs_no_timeout,
        tw_gaps=state.tw_gaps, since_last_tw=state.since_last_tw,
        tw_step_safe=state.tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )


def _with_reg(state: _State, name: str, iv: _Interval) -> _State:
    kw = {name: iv}
    return _State(
        lead=state.lead, s=state.s,
        x=kw.get("x", state.x), y=kw.get("y", state.y), osr=kw.get("osr", state.osr),
        age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
        tw_gaps=state.tw_gaps, since_last_tw=state.since_last_tw,
        tw_step_safe=state.tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )


def _static_succs(program: asm.Program, pc: int, wrap_bottom: int, wrap_top: int) -> list[int]:
    """Static CFG successors of pc (used for RPO and SCCs)."""
    word = program[pc] if pc < len(program) else 0
    next_pc = wrap_bottom if pc == wrap_top else (pc + 1) % asm.IMEM_WORDS
    op = word >> 13
    if op == asm.OP_JMP and not (word & 0x0300):
        cond, target = (word >> 10) & 7, word & 0xFF
        if cond == asm.JC_ALWAYS:
            return [target]
        if cond == 1:
            return [next_pc]
        return [target] if target == next_pc else [next_pc, target]
    if op == asm.OP_OUT and not (word & 0x0700):
        at_t, dest = (word >> 12) & 1, (word >> 5) & 7
        if not at_t and dest == asm.R_SPECIAL:
            return []
    return [next_pc]


def _cfg_order(program: asm.Program, start: int, wrap_bottom: int, wrap_top: int):
    """Return (rpo_rank, scc_id) over statically reachable PCs from start."""
    visited: set[int] = set()
    post: list[int] = []
    # Iterative DFS for postorder
    stack: list[tuple[int, int]] = [(start, 0)]
    succ_cache: dict[int, list[int]] = {}
    while stack:
        u, idx = stack[-1]
        if idx == 0:
            if u in visited:
                stack.pop()
                continue
            visited.add(u)
            succ_cache[u] = _static_succs(program, u, wrap_bottom, wrap_top)
        if idx < len(succ_cache[u]):
            stack[-1] = (u, idx + 1)
            v = succ_cache[u][idx]
            if v not in visited:
                stack.append((v, 0))
        else:
            stack.pop()
            post.append(u)
    rpo = list(reversed(post))
    rpo_rank = {u: i for i, u in enumerate(rpo)}

    # Kosaraju's SCCs
    rev: dict[int, list[int]] = {u: [] for u in rpo}
    for u, vs in succ_cache.items():
        for v in vs:
            rev[v].append(u)
    seen: set[int] = set()
    scc_id: dict[int, int] = {}
    cid = 0
    for root in rpo:
        if root in seen:
            continue
        comp_stack = [root]
        seen.add(root)
        while comp_stack:
            u = comp_stack.pop()
            scc_id[u] = cid
            for p in rev[u]:
                if p not in seen:
                    seen.add(p)
                    comp_stack.append(p)
        cid += 1
    return rpo_rank, scc_id


def _reg_interval(state: _State, code: int) -> _Interval:
    if code == asm.R_X:
        return state.x
    if code == asm.R_Y:
        return state.y
    if code == asm.R_OSR:
        return state.osr
    if code == asm.R_NULL:
        return _Interval(0, 0)
    return _Interval(0, INF)


def _alu_eval(op: int, d: _Interval, s: _Interval, same_reg: bool) -> _Interval:
    if op == 0:  # MOV
        return s
    if op == 4 and same_reg:  # XOR r, r
        return _Interval(0, 0)
    if op == 5 and (same_reg or (d.lo == 0 and d.hi == 0 and s.lo == 0 and s.hi == 0)):
        return _Interval(0xFFFF, 0xFFFF)
    if d.lo == d.hi and d.hi < INF and s.lo == s.hi and s.hi < INF:
        dv, sv = int(d.lo), int(s.lo)
        if op == 1:
            v = int(f"{sv & 0xFFFF:016b}"[::-1], 2)
        elif op == 2:
            v = dv & sv
        elif op == 3:
            v = dv | sv
        elif op == 4:
            v = dv ^ sv
        elif op == 5:
            v = ~(dv ^ sv) & 0xFFFF
        elif op == 6:
            v = (dv + sv) & 0xFFFF
        else:
            v = (dv - sv) & 0xFFFF
        return _Interval(v, v)
    return _Interval(0, INF)


def _step_instr(
    word: int,
    pc: int,
    state: _State,
    cfg: dict,
    unit: int,
    clocks_p: int,
    osr_reload: _Interval,
    record_assumption=None,
) -> tuple[list[tuple[int, _State]], int | float | None, bool]:
    """Abstractly execute word at pc.

    Returns (successors, timed_write_lead_or_None, is_unknown_out_pc).
    """
    next_pc = cfg["wrap_bottom"] if pc == cfg["wrap_top"] else (pc + 1) % asm.IMEM_WORDS
    op = word >> 13

    if op == asm.OP_JMP:
        if word & 0x0300:
            return [(next_pc, _advance(state, clocks_p))], None, False
        cond, target = (word >> 10) & 7, word & 0xFF
        if cond == asm.JC_ALWAYS:
            return [(target, _advance(state, clocks_p))], None, False
        if cond == 1:
            return [(next_pc, _advance(state, clocks_p))], None, False
        if cond in (asm.JC_XDEC, asm.JC_YDEC):
            rname = "x" if cond == asm.JC_XDEC else "y"
            iv = state.x if cond == asm.JC_XDEC else state.y
            taken_iv = _Interval(max(0, iv.lo - 1), iv.hi - 1 if iv.hi < INF else INF)
            fall_iv = _Interval(0xFFFF, 0xFFFF)
            st_t = _advance(_with_reg(state, rname, taken_iv), clocks_p)
            st_f = _advance(_with_reg(state, rname, fall_iv), clocks_p)
            return [(target, st_t), (next_pc, st_f)], None, False
        # Conditional JMP COND0..3
        st_t = _advance(state, clocks_p)
        st_f = _advance(state, clocks_p)
        if not state.cond_dirty:
            cbyte = cfg["cond_cfg"][cond - 4]
            if cbyte in (0x63, 0xE3):  # status timeout / !status timeout
                tmo_on_taken = cbyte == 0x63
                st_t = _State(
                    lead=st_t.lead, s=st_t.s, x=st_t.x, y=st_t.y, osr=st_t.osr,
                    age_e=INF if tmo_on_taken else st_t.age_e,
                    e_needs_no_timeout=False,
                    tw_gaps=st_t.tw_gaps, since_last_tw=st_t.since_last_tw,
                    tw_step_safe=st_t.tw_step_safe,
                    may_pau_tx=st_t.may_pau_tx, may_pau_rx=st_t.may_pau_rx,
                    may_crc_append=st_t.may_crc_append, cond_dirty=st_t.cond_dirty,
                )
                st_f = _State(
                    lead=st_f.lead, s=st_f.s, x=st_f.x, y=st_f.y, osr=st_f.osr,
                    age_e=st_f.age_e if tmo_on_taken else INF,
                    e_needs_no_timeout=False,
                    tw_gaps=st_f.tw_gaps, since_last_tw=st_f.since_last_tw,
                    tw_step_safe=st_f.tw_step_safe,
                    may_pau_tx=st_f.may_pau_tx, may_pau_rx=st_f.may_pau_rx,
                    may_crc_append=st_f.may_crc_append, cond_dirty=st_f.cond_dirty,
                )
        return [(target, st_t), (next_pc, st_f)], None, False

    if op == asm.OP_TIME:
        top = (word >> 10) & 7
        if top == 6:  # measure
            if word & 0x0277 or ((word >> 7) & 3) >= 2:
                return [(next_pc, _advance(state, clocks_p))], None, False
            rname = "y" if word & 8 else "x"
            return [(next_pc, _advance(_with_reg(state, rname, _Interval(0, INF)), clocks_p))], None, False
        if word & (1 << 9):
            imm = word & 0x1FF
            iv = _Interval(imm, imm)
            src_name = None
        else:
            if word & 0x01F8 or (word & 7) not in asm.REV_TIME_SRC:
                return [(next_pc, _advance(state, clocks_p))], None, False
            src_code = word & 7
            iv = _reg_interval(state, src_code)
            src_name = asm.REV_TIME_SRC[src_code]
        d_lo = iv.lo << unit
        d_hi = (int(iv.hi) << unit) if iv.hi < INF else INF
        if record_assumption is not None and src_name and iv.label and top in (0, 2, 3, 4, 7):
            record_assumption(f"{iv.label} at every time {TIME_OP_STR[top]} {src_name}")
        if top == 0:  # time + d
            st = _shift_t_rel(state, d_lo, d_hi)
        elif top == 1:  # time - d
            st = _shift_t_rel(state, -d_hi if d_hi < INF else NINF, -d_lo)
        elif top == 2:  # time now + d
            st = _reset_t_rel(state, d_lo)
        elif top == 3:  # time event + d
            if state.age_e == INF or state.e_needs_no_timeout:
                new_lead: int | float = NINF
            else:
                new_lead = d_lo - state.age_e
            st = _reset_t_rel(state, new_lead)
        elif top == 4:  # time at least now + d
            since = (state.since_last_tw[0], INF) if state.since_last_tw is not None else None
            st = _State(
                lead=max(state.lead, d_lo),
                s=state.s, x=state.x, y=state.y, osr=state.osr,
                age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
                tw_gaps=state.tw_gaps, since_last_tw=since, tw_step_safe=state.tw_step_safe,
                may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
                may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
            )
        elif top == 5:  # time half d
            st = state
        else:  # top == 7: time step d
            st = _State(
                lead=state.lead, s=iv, x=state.x, y=state.y, osr=state.osr,
                age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
                tw_gaps=state.tw_gaps, since_last_tw=state.since_last_tw,
                tw_step_safe=state.tw_step_safe,
                may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
                may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
            )
        return [(next_pc, _advance(st, clocks_p))], None, False

    if op == asm.OP_IN:
        if word & 0x0700:
            return [(next_pc, _advance(state, clocks_p))], None, False
        at_t, plus = (word >> 12) & 1, (word >> 11) & 1
        src, auto = (word >> 5) & 7, (word >> 4) & 1
        if (plus and not at_t) or (at_t and src != asm.R_PINS) or src not in asm.REV_IN_SRC:
            return [(next_pc, _advance(state, clocks_p))], None, False
        if (src == asm.R_PINS and state.may_pau_rx) or auto:
            # PAU RX or autopush on full RX FIFO may stall indefinitely
            return [(next_pc, _advance(_stall(state), clocks_p))], None, False
        if src == asm.R_PINS and at_t:
            # Sampling @t (PAU RX off, auto off): stalls until first SM slot >= ceil_clk(T) + 512
            if state.lead >= SAMPLE_MIN_LEAD:
                s_lo = state.s.lo << unit if plus else 0
                s_hi = ((int(state.s.hi) << unit) if state.s.hi < INF else INF) if plus else 0
                st = _State(
                    lead=-(511 + clocks_p) + s_lo,
                    s=state.s, x=state.x, y=state.y, osr=state.osr,
                    age_e=INF, e_needs_no_timeout=False,
                    tw_gaps=tuple(_add(g, s_lo) for g in state.tw_gaps),
                    since_last_tw=(
                        (_add(state.since_last_tw[0], s_lo), _add(state.since_last_tw[1], s_hi))
                        if state.since_last_tw is not None else None
                    ),
                    tw_step_safe=state.tw_step_safe,
                    may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
                    may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
                )
            elif plus:
                s_lo = state.s.lo << unit
                s_hi = (int(state.s.hi) << unit) if state.s.hi < INF else INF
                st = _shift_t_rel(state, s_lo, s_hi)
            else:
                st = state
            return [(next_pc, _advance(st, clocks_p))], None, False
        return [(next_pc, _advance(state, clocks_p))], None, False

    if op == asm.OP_OUT:
        if word & 0x0700:
            return [(next_pc, _advance(state, clocks_p))], None, False
        at_t, plus = (word >> 12) & 1, (word >> 11) & 1
        dest, auto = (word >> 5) & 7, (word >> 4) & 1
        if (plus and not at_t) or dest not in asm.REV_OUT_DEST:
            return [(next_pc, _advance(state, clocks_p))], None, False
        if at_t and dest not in (asm.R_PINS, asm.R_PINDIRS):
            return [(next_pc, _advance(state, clocks_p))], None, False
        if dest == asm.R_SPECIAL:  # OUT PC: unknown target
            return [], None, True
        st = state
        if at_t:
            if auto or (dest == asm.R_PINS and state.may_pau_tx):
                # Autopull or PAU TX queue may stall indefinitely
                st = _stall(state, osr=osr_reload if auto else state.osr)
                return [(next_pc, _advance(st, clocks_p))], NINF, False
            return _timed_write_step(st, next_pc, clocks_p, unit, bool(plus), uses_tw_queue=True)
        # Untimed OUT
        if auto:
            st = _stall(state, clear_tw=(dest in (asm.R_PINS, asm.R_PINDIRS)), osr=osr_reload)
        elif dest == asm.R_PINS and state.may_pau_tx:
            st = _stall(state)
        elif dest in (asm.R_PINS, asm.R_PINDIRS):
            if state.tw_gaps:
                st = _stall(state, clear_tw=True)
        if dest == asm.R_X:
            st = _with_reg(st, "x", _Interval(0, INF))
        elif dest == asm.R_Y:
            st = _with_reg(st, "y", _Interval(0, INF))
        return [(next_pc, _advance(st, clocks_p))], None, False

    if op == asm.OP_ALU:
        if word & 0x0318:
            return [(next_pc, _advance(state, clocks_p))], None, False
        aop, dest, src = (word >> 10) & 7, (word >> 5) & 7, word & 7
        st = state
        if dest in (asm.R_PINS, asm.R_PINDIRS):
            if st.tw_gaps:
                st = _stall(st, clear_tw=True)
        elif dest in (asm.R_X, asm.R_Y, asm.R_OSR):
            rname = {asm.R_X: "x", asm.R_Y: "y", asm.R_OSR: "osr"}[dest]
            d_iv = _reg_interval(st, dest)
            s_iv = _reg_interval(st, src)
            st = _with_reg(st, rname, _alu_eval(aop, d_iv, s_iv, dest == src))
        elif dest == asm.R_SPECIAL:
            st = _State(
                lead=st.lead, s=st.s, x=st.x, y=st.y, osr=st.osr,
                age_e=st.age_e, e_needs_no_timeout=st.e_needs_no_timeout,
                tw_gaps=st.tw_gaps, since_last_tw=st.since_last_tw,
                tw_step_safe=st.tw_step_safe,
                may_pau_tx=st.may_pau_tx, may_pau_rx=st.may_pau_rx,
                may_crc_append=st.may_crc_append, cond_dirty=True,
            )
        return [(next_pc, _advance(st, clocks_p))], None, False

    if op == asm.OP_WAIT:
        u, kind = (word >> 12) & 1, (word >> 10) & 3
        if kind == 0 and not (word & 0x13FF):  # wait until t
            # If all queued writes are <= T and conflict-free (and on time), they popped by now >= T
            drained = state.tw_step_safe and all(g >= 0 for g in state.tw_gaps)
            return [(next_pc, _advance(_stall(state, clear_tw=drained), clocks_p))], None, False
        if kind == 1:
            ch, after_t = (word >> 8) & 3, (word >> 7) & 1
            if ch != 3 and not (u and after_t) and not (word & 0x7F):
                # Event delivery <= 640 ticks + up to (P - 256) slot wake delay = 384 + P
                st = _stall(state, age_e=EVENT_DELIVERY_MAX - 256 + clocks_p,
                            e_needs_no_timeout=bool(u))
                return [(next_pc, _advance(st, clocks_p))], None, False
        if kind == 2 and not (word & 0x037C):
            return [(next_pc, _advance(_stall(state), clocks_p))], None, False
        return [(next_pc, _advance(state, clocks_p))], None, False

    if op == asm.OP_CTRL:
        if word & 0x1F00:
            return [(next_pc, _advance(state, clocks_p))], None, False
        ctype, a = (word >> 6) & 3, word & 0x3F
        if ctype == asm.CT_IRQ:
            clear, wait = (a >> 5) & 1, (a >> 4) & 1
            st = _stall(state) if (wait and not clear) else state
            return [(next_pc, _advance(st, clocks_p))], None, False
        if ctype == asm.CT_FIFO and not (a & 7):
            is_pull, block = (a >> 5) & 1, (a >> 4) & 1
            st = state
            if block:
                st = _stall(st, osr=osr_reload if is_pull else st.osr)
            elif is_pull:
                # noblock pull: TX word (osr_reload) or X, or old OSR if ifempty
                st = _with_reg(st, "osr", _join_iv(osr_reload, st.x, False))
            return [(next_pc, _advance(st, clocks_p))], None, False
        if ctype == asm.CT_FLUSH and not (a & 0x38):
            st = state
            if a & 1:
                st = _State(
                    lead=st.lead, s=st.s, x=st.x, y=st.y, osr=st.osr,
                    age_e=st.age_e, e_needs_no_timeout=st.e_needs_no_timeout,
                    tw_gaps=(), since_last_tw=None, tw_step_safe=True,
                    may_pau_tx=st.may_pau_tx, may_pau_rx=st.may_pau_rx,
                    may_crc_append=st.may_crc_append, cond_dirty=st.cond_dirty,
                )
            return [(next_pc, _advance(st, clocks_p))], None, False
        if ctype == asm.CT_PAU and (a >> 4 == 3 or not (a & 0xF)):
            action = a >> 4
            if action == 2:  # tx_abort
                st = _State(
                    lead=state.lead, s=state.s, x=state.x, y=state.y, osr=state.osr,
                    age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
                    tw_gaps=state.tw_gaps, since_last_tw=state.since_last_tw,
                    tw_step_safe=state.tw_step_safe,
                    may_pau_tx=False, may_pau_rx=state.may_pau_rx,
                    may_crc_append=False, cond_dirty=state.cond_dirty,
                )
                return [(next_pc, _advance(st, clocks_p))], None, False
            if state.may_crc_append or action == 1:  # crc_append stalls on tx_queue
                st = _stall(state)
                if action == 1:
                    st = _State(
                        lead=st.lead, s=st.s, x=st.x, y=st.y, osr=st.osr,
                        age_e=st.age_e, e_needs_no_timeout=st.e_needs_no_timeout,
                        tw_gaps=st.tw_gaps, since_last_tw=st.since_last_tw,
                        tw_step_safe=st.tw_step_safe,
                        may_pau_tx=st.may_pau_tx, may_pau_rx=st.may_pau_rx,
                        may_crc_append=True, cond_dirty=st.cond_dirty,
                    )
                return [(next_pc, _advance(st, clocks_p))], None, False
            if action == 3:  # crc_feed (exact n * P ticks when tx_append inactive)
                n = (a & 0xF) or 16
                return [(next_pc, _advance(state, n * clocks_p))], None, False
            return [(next_pc, _advance(state, clocks_p))], None, False
        return [(next_pc, _advance(state, clocks_p))], None, False

    # OP_SET
    at_t, plus, dest, val = (word >> 12) & 1, (word >> 11) & 1, (word >> 8) & 7, word & 0xFF
    if (plus and not at_t) or dest > 4 or (at_t and dest in (2, 3)):
        return [(next_pc, _advance(state, clocks_p))], None, False
    if dest in (0, 1):
        if at_t:
            return _timed_write_step(state, next_pc, clocks_p, unit, bool(plus), uses_tw_queue=True)
        st = _stall(state, clear_tw=True) if state.tw_gaps else state
        return [(next_pc, _advance(st, clocks_p))], None, False
    if dest == 2:
        return [(next_pc, _advance(_with_reg(state, "x", _Interval(val, val)), clocks_p))], None, False
    if dest == 3:
        return [(next_pc, _advance(_with_reg(state, "y", _Interval(val, val)), clocks_p))], None, False
    # dest == 4: PAU_CTL
    st = _State(
        lead=state.lead, s=state.s, x=state.x, y=state.y, osr=state.osr,
        age_e=state.age_e, e_needs_no_timeout=state.e_needs_no_timeout,
        tw_gaps=state.tw_gaps, since_last_tw=state.since_last_tw,
        tw_step_safe=state.tw_step_safe,
        may_pau_tx=bool(val & 1), may_pau_rx=bool(val & 2),
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )
    if at_t:
        return _timed_write_step(st, next_pc, clocks_p, unit, bool(plus), uses_tw_queue=False)
    return [(next_pc, _advance(st, clocks_p))], None, False


def _timed_write_step(
    state: _State, next_pc: int, clocks_p: int, unit: int, plus: bool, uses_tw_queue: bool
) -> tuple[list[tuple[int, _State]], int | float, bool]:
    """Compute lead at timed-write issue and post-issue state."""
    if uses_tw_queue and len(state.tw_gaps) == 4:
        # Queue full: may stall until oldest entry pops (t_0 - now_wake >= 512 - P)
        if state.tw_step_safe and state.tw_gaps[0] > NINF:
            lead_issue = min(state.lead, state.tw_gaps[0] + MIN_LEAD_TICKS - clocks_p)
        else:
            lead_issue = NINF
        age_e = INF
        e_tmo = False
    else:
        lead_issue = state.lead
        age_e = state.age_e
        e_tmo = state.e_needs_no_timeout

    if uses_tw_queue:
        if state.since_last_tw is None:
            step_ok = True
        else:
            dlo, dhi = state.since_last_tw
            step_ok = (dlo == 0 and dhi == 0) or (dlo >= 256)
        tw_step_safe = state.tw_step_safe and step_ok
        tw_gaps = (state.tw_gaps + (0,))[-4:]
        since_last_tw: tuple[int | float, int | float] | None = (0, 0)
    else:
        tw_step_safe = state.tw_step_safe
        tw_gaps = state.tw_gaps
        since_last_tw = state.since_last_tw

    if plus:
        s_lo = state.s.lo << unit
        s_hi = (int(state.s.hi) << unit) if state.s.hi < INF else INF
        lead_after = _add(lead_issue, s_lo)
        tw_gaps = tuple(_add(g, s_lo) for g in tw_gaps)
        if since_last_tw is not None:
            since_last_tw = (_add(since_last_tw[0], s_lo), _add(since_last_tw[1], s_hi))
    else:
        lead_after = lead_issue

    st = _State(
        lead=lead_after, s=state.s, x=state.x, y=state.y, osr=state.osr,
        age_e=age_e, e_needs_no_timeout=e_tmo,
        tw_gaps=tw_gaps, since_last_tw=since_last_tw, tw_step_safe=tw_step_safe,
        may_pau_tx=state.may_pau_tx, may_pau_rx=state.may_pau_rx,
        may_crc_append=state.may_crc_append, cond_dirty=state.cond_dirty,
    )
    return [(next_pc, _advance(st, clocks_p))], lead_issue, False


def certify(program: asm.Program, slots: int = 4, regs: dict | None = None,
            source: str | None = None) -> Certificate:
    """Statically certify that every timed write of `program` is on time at `slots` (4, 2, or 1)."""
    if slots not in (4, 2, 1):
        raise ValueError(f"slots must be 4, 2, or 1, got {slots}")
    clocks_p = 1024 // slots
    cfg = program.config()
    unit = cfg["unit"]
    start = cfg["start"]
    wrap_bottom = cfg["wrap_bottom"]
    wrap_top = cfg["wrap_top"]

    reg_map = {k.lower(): int(v) for k, v in (regs or {}).items()}
    for k, v in reg_map.items():
        if v < 0:
            raise ValueError(f"Register lower bound for '{k}' must be non-negative, got {v}")

    def init_reg(name: str, preset: int) -> _Interval:
        if name in reg_map:
            v = reg_map[name]
            return _Interval(v, INF, f"{name.upper()} >= {v}" if v > 0 else None)
        if preset > 0:
            return _Interval(preset, INF, f"{name.upper()} >= {preset}")
        return _Interval(0, INF)

    osr_reload = init_reg("osr", 0)
    init_state = _State(
        lead=NINF,
        s=_Interval(0, 0),
        x=init_reg("x", cfg["x"]),
        y=init_reg("y", cfg["y"]),
        osr=osr_reload,
        age_e=INF,
        e_needs_no_timeout=False,
        tw_gaps=(),
        since_last_tw=None,
        tw_step_safe=True,
        may_pau_tx=False,
        may_pau_rx=False,
        may_crc_append=False,
        cond_dirty=False,
    )

    rpo_rank, scc_id = _cfg_order(program, start, wrap_bottom, wrap_top)
    in_state: dict[int, _State] = {start: init_state}
    visits: dict[int, int] = {start: 1}
    heap: list[tuple[int, int]] = [(rpo_rank[start], start)]
    in_heap: set[int] = {start}

    while heap:
        _, pc = heapq.heappop(heap)
        in_heap.discard(pc)
        word = program[pc] if pc < len(program) else 0
        succs, _, _ = _step_instr(word, pc, in_state[pc], cfg, unit, clocks_p, osr_reload)
        for nxt, nxt_state in succs:
            if nxt not in in_state:
                in_state[nxt] = nxt_state
                visits[nxt] = 1
                heapq.heappush(heap, (rpo_rank[nxt], nxt))
                in_heap.add(nxt)
            else:
                old = in_state[nxt]
                in_scc = scc_id[pc] == scc_id[nxt]
                widen_scalars = in_scc and visits[nxt] > 6
                widen_gaps = in_scc and visits[nxt] > 24
                joined = _join_state(old, nxt_state, widen_scalars, widen_gaps)
                if joined != old:
                    in_state[nxt] = joined
                    visits[nxt] += 1
                    if nxt not in in_heap:
                        heapq.heappush(heap, (rpo_rank[nxt], nxt))
                        in_heap.add(nxt)

    line_info: list[tuple[int, str]] | None = None
    if source is not None:
        line_info = source_lines(source)
    elif hasattr(program, "lines"):
        line_info = getattr(program, "lines")

    def loc(pc: int) -> tuple[int | None, str]:
        if line_info is not None and pc < len(line_info):
            return line_info[pc]
        word = program[pc] if pc < len(program) else 0
        return None, asm.disassemble(word)

    assumptions: list[str] = []
    seen_assumptions: set[str] = set()

    def record_assumption(msg: str) -> None:
        if msg not in seen_assumptions:
            seen_assumptions.add(msg)
            assumptions.append(msg)

    leads: list[int | float] = []
    failures: list[tuple[int, int | None, str, int | float | None]] = []
    for pc in sorted(in_state):
        word = program[pc] if pc < len(program) else 0
        _, tw_lead, is_out_pc = _step_instr(
            word, pc, in_state[pc], cfg, unit, clocks_p, osr_reload, record_assumption
        )
        if is_out_pc:
            lno, text = loc(pc)
            failures.append((pc, lno, text, None))
        elif tw_lead is not None:
            leads.append(tw_lead)
            if tw_lead < MIN_LEAD_TICKS:
                lno, text = loc(pc)
                failures.append((pc, lno, text, tw_lead))

    min_lead = min(leads) if leads else None
    return Certificate(ok=not failures, min_lead=min_lead, failures=failures, assumptions=assumptions)


def main() -> None:
    parser = argparse.ArgumentParser(description="Static lead certificate for Ticksplitter ISA v1")
    parser.add_argument("input", help="Source assembly file (.asm)")
    parser.add_argument("--slots", type=int, choices=[4, 2, 1], default=4,
                        help="SM issue slots per 4 clocks (default: 4)")
    args = parser.parse_args()
    src = Path(args.input).read_text(encoding="utf-8")
    try:
        prog = asm.assemble(src)
    except asm.AssemblerError as e:
        sys.stderr.write(f"Assembly Error: {e}\n")
        sys.exit(1)
    cert = certify(prog, slots=args.slots, source=src)
    print(cert)
    sys.exit(0 if cert.ok else 1)


if __name__ == "__main__":
    main()
