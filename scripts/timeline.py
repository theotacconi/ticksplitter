#!/usr/bin/env python3
"""timeline.py - Timeline visualizer and debugger for any Ticksplitter .asm program.

Runs a program on the cycle-accurate Python model (Bench + StateMachine), records every pin edge
to the exact tick together with the internal SM state (PC, T, now, X, Y, timed-write queue,
stalls, late flags, input samples), and exports:

  - a clean static SVG (--svg) ready for READMEs, docs, and blog posts
  - a self-contained interactive HTML debugger (--html) with clock-by-clock stepping,
    pan/zoom, hover inspection, and an in-browser "Export SVG" button.

Examples:
    python3 scripts/timeline.py programs/uart/uart_tx.asm --tx 0x55 \\
        --svg docs/figures/readme_uart_tx.svg --html /tmp/uart_tx.html

    python3 scripts/timeline.py programs/ws2812/ws2812.asm --tx 0xAA,0x55 \\
        --html /tmp/ws2812.html

    # a receiver: edges played on its input pin, 'instant pin level' in ticks (or --edges @file)
    python3 scripts/timeline.py programs/skew/skew.asm \\
        --edges "5157 5 1; 5257 4 1; 15560 5 0; 15666 4 0" --html /tmp/skew.html

The same page, with an editor in front, runs in the browser: web/, on
https://theotacconi.github.io/ticksplitter/.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from html import escape
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "sim/model"), str(ROOT / "test/shared")]

import asm  # noqa: E402
from asm import OP_IN, R_PINS, assemble, disassemble  # noqa: E402
from bench import Bench, EdgeScript  # noqa: E402
from emu import sdiff  # noqa: E402

# Palette matching docs/figures.py and docs/figures_readme.py
MONO = "'SF Mono', Menlo, Monaco, Consolas, 'Courier New', monospace"
BG, PANEL, BORDER = "#121316", "#161b22", "#282a30"
TEXT, MUTED, DIM, RAIL = "#e0e0e0", "#64748b", "#334155", "rgba(255,255,255,0.06)"
YELLOW, BLUE, GREEN, PURPLE, RED, AMBER, GREY = (
    "#facc15", "#38bdf8", "#22c55e", "#a78bfa", "#ef4444", "#f59e0b", "#94a3b8"
)
PIN_COLORS = [GREEN, BLUE, AMBER, PURPLE, "#ec4899", "#14b8a6", "#f97316", "#84cc16"]


def fmt_num(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def fmt_time_ns(ticks: float, clock_hz: float) -> str:
    ns = (ticks / 256.0) * (1e9 / clock_hz)
    if abs(ns) >= 1e6:
        return f"{ns / 1e6:.3f} ms"
    if abs(ns) >= 1e3:
        return f"{ns / 1e3:.2f} µs"
    return f"{ns:.1f} ns"


def fmt_duration_short(ticks: float, clock_hz: float) -> str:
    clks = ticks / 256.0
    ns = clks * (1e9 / clock_hz)
    if abs(ns) >= 1e6:
        unit = f"{ns / 1e6:.2f} ms"
    elif abs(ns) >= 1e3:
        unit = f"{ns / 1e3:.2f} µs"
    else:
        unit = f"{ns:.1f} ns"
    return f"{int(round(ticks))} ticks ({clks:.2f} clk · {unit})"


# ------------------------------------------------------------------------------ source listing

@dataclass
class SourceLine:
    pc: int
    line_num: int
    label: str
    code: str
    comment: str


def parse_asm_listing(src: str, program: asm.Program) -> list[SourceLine]:
    """Map each assembled instruction address (pc) to its source line, label and comment."""
    out: list[SourceLine] = []
    pending_label = ""
    for line_num, raw in enumerate(src.splitlines(), 1):
        # Split comments (; // #)
        m_cmt = re.search(r"(;|//|#)", raw)
        if m_cmt:
            head = raw[:m_cmt.start()].strip()
            cmt = raw[m_cmt.start():].lstrip(";/# ").strip()
        else:
            head, cmt = raw.strip(), ""
        if not head:
            continue
        # Directives
        if head.startswith("."):
            if head.lower().startswith(".word"):
                out.append(SourceLine(len(out), line_num, pending_label, head, cmt))
                pending_label = ""
            continue
        # Labels (possibly on same line as instruction)
        while ":" in head:
            lbl, rest = head.split(":", 1)
            lbl = lbl.strip()
            if lbl and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", lbl):
                pending_label = f"{lbl}:"
                head = rest.strip()
            else:
                break
        if not head:
            continue
        out.append(SourceLine(len(out), line_num, pending_label, head, cmt))
        pending_label = ""

    if len(out) != len(program):
        # Fallback to disassembly if parser count ever diverges
        return [
            SourceLine(pc, pc + 1, "", disassemble(word), "")
            for pc, word in enumerate(program)
        ]
    return out


# ------------------------------------------------------------------------------ trace capture

@dataclass
class EdgeAction:
    kind: str               # "timed" | "immediate"
    t_target: int           # bench ticks when pin should change
    t_issued: int           # bench ticks when instruction executed
    clk_issued: int         # bench clock when instruction executed
    pc: int
    latch: int              # 0=pins, 1=pindirs
    mask: int
    val: int
    late: bool
    lead_ticks: int         # target - now at issue time (for timed writes)


@dataclass
class SampleAction:
    t_sample: int           # bench ticks of T
    clk_taken: int
    pc: int
    in_base: int
    count: int
    val: int
    late: bool


@dataclass
class ExecRow:
    idx: int
    pc: int
    clk_start: int          # first clock spent on this instruction (before any stall)
    clk_exec: int | None    # clock where instruction completed (None if still stalled at end)
    stall_reason: str
    note: str
    write_kind: str | None = None    # "timed" | "immediate" | None
    t_target: int | None = None      # bench ticks when output fires
    pin_mask: int = 0
    pin_val: int = 0
    latch: int = 0                   # 0=pins, 1=pindirs
    late: bool = False
    lead_ticks: int = 0
    sample_tick: int | None = None
    sample_val: int | None = None


@dataclass
class TraceData:
    name: str
    source_path: str
    clock_hz: float
    tx_words: list[int]
    rx_words: list[int]
    listing: list[SourceLine]
    pins: list[int]
    pin_names: dict[int, str]
    pin_edges: dict[int, list[tuple[int, int]]]     # pin -> [(tick, level)]
    init_levels: dict[int, int]
    actions: list[EdgeAction]
    samples: list[SampleAction]
    exec_rows: list[ExecRow]
    # Sparse/full per-clock history:
    # each entry: [clk, pc, T_or_None, E_or_None, x, y, osr, isr, q_len, stall_str, late_int, q_targets]
    clocks: list[list]
    total_clocks: int
    final_T: int | None
    late_count: int
    unit: int
    x_init: int
    y_init: int
    errors: list[str] = field(default_factory=list)   # the bench's: unread RX words, a late write, ...


def parse_words(spec: str | None) -> list[int]:
    if not spec:
        return []
    parts = re.split(r"[\s,]+", spec.strip())
    return [int(p, 0) & 0xFFFF for p in parts if p]


def parse_edges(spec: str | None) -> list[tuple[int, int, int]]:
    """Input edges: 'instant pin level' (instant in ticks), one per line or ';'-separated;
    '@file' reads them from a file. A pin starts at the opposite of its first edge's level."""
    if not spec:
        return []
    if spec.startswith("@"):
        spec = Path(spec[1:]).read_text()
    out = []
    for item in re.split(r"[;\n]", spec):
        item = item.split("#")[0].strip()
        if not item:
            continue
        f = [int(v, 0) for v in re.split(r"[\s,]+", item)]
        if len(f) != 3 or not 0 <= f[1] < 16 or f[2] not in (0, 1):
            raise ValueError(f"an edge is 'instant pin level', level 0 or 1: {item!r}")
        out.append((f[0], f[1], f[2]))
    return sorted(out)


def parse_overrides(items: list[str] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"Expected key=value in --set, got {item!r}")
        k, v = item.split("=", 1)
        out[k.strip()] = int(v.strip(), 0)
    return out


def parse_pin_names(spec: str | None) -> dict[int, str]:
    out: dict[int, str] = {}
    if not spec:
        return out
    for part in spec.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        out[int(k.strip())] = v.strip()
    return out


def parse_clock_hz(src: str) -> float:
    m = re.search(r"^\s*\.clock\s+([0-9.]+)\s*(Hz|kHz|MHz)?", src, re.M | re.I)
    if not m:
        return 50_000_000.0
    val = float(m.group(1))
    u = (m.group(2) or "Hz").lower()
    scale = {"hz": 1.0, "khz": 1e3, "mhz": 1e6}[u]
    return val * scale


def detect_pins(program: asm.Program, bench: Bench, explicit: list[int] | None) -> list[int]:
    if explicit:
        return explicit
    active = [p for p in range(16) if bench.ticks(p)]
    if active:
        return active
    cfg = program.config()
    pins: set[int] = set()
    ot = cfg.get("out_timed", 0)
    for shift in (0, 8):
        if (ot >> (shift + 4)) & 1:
            pins.add((ot >> shift) & 15)
    tp = cfg.get("tick_pins", 0)
    for shift in (0, 8):
        if (tp >> (shift + 4)) & 1:
            pins.add((tp >> shift) & 15)
    if not pins:
        pins.add(cfg.get("set_base", 0) & 15)
    return sorted(pins)


def capture_trace(
    src_path: Path | str,
    tx_words: list[int],
    cycles: int | None = None,
    pullups: int = 0,
    overrides: dict[str, int] | None = None,
    explicit_pins: list[int] | None = None,
    pin_names: dict[int, str] | None = None,
    tx_delay: int = 0,
    edges: list[tuple[int, int, int]] | None = None,
    source: str | None = None,
) -> TraceData:
    """Run a program on the model and record it. `source` is the program's text (else read from
    `src_path`, which then only names it); `edges` are played on input pins (parse_edges)."""
    src_path = Path(src_path)
    src = source if source is not None else src_path.read_text()
    clock_hz = parse_clock_hz(src)
    program = assemble(src)
    listing = parse_asm_listing(src, program)

    bench = Bench(n_sm=1, pullups=pullups)
    bench.load(0, program, **(overrides or {}))
    edges = sorted(edges or [])
    if edges:
        steps: dict[int, dict[int, int]] = {}
        for t, pin, lv in edges:
            steps.setdefault(t, {})[pin] = lv
        first = {pin: 1 - lv for _, pin, lv in reversed(edges)}
        bench.add(EdgeScript([(0, first)] + sorted(steps.items())))
    last_edge_clk = edges[-1][0] // 256 + 8 if edges else 0
    bench.start()

    sm = bench.chip.sms[0]
    # Exact alignment between chip tick space (sm.T, sm.tw_queue, sm.E) and bench.ticks(pin):
    # chip_tick - tick_off == bench_tick
    tick_off = sm.now + 256
    now_off = sm.now

    actions: list[EdgeAction] = []
    samples: list[SampleAction] = []
    t_ever_written = False
    e_ever_written = False

    # Wrap timed & untimed write methods on this SM instance (without touching emu.py)
    orig_timed = sm._issue_timed_write
    orig_untimed = sm._issue_untimed_write

    cur_clk_ref = [0]
    cur_pc_ref = [0]

    def wrapped_timed(latch: int, mask: int, val: int) -> None:
        m = mask & sm.pin_mask
        v = val & m
        lead = sdiff(sm.T, sm.now)
        is_late = not (not sm.passed and lead >= 512)
        actions.append(EdgeAction(
            kind="timed",
            t_target=(sm.T - tick_off) if not is_late else (256 * (cur_clk_ref[0] + 1)),
            t_issued=256 * cur_clk_ref[0],
            clk_issued=cur_clk_ref[0],
            pc=cur_pc_ref[0],
            latch=latch,
            mask=m,
            val=v,
            late=is_late,
            lead_ticks=lead,
        ))
        orig_timed(latch, mask, val)

    def wrapped_untimed(latch: int, mask: int, val: int) -> None:
        m = mask & sm.pin_mask
        v = val & m
        actions.append(EdgeAction(
            kind="immediate",
            t_target=256 * (cur_clk_ref[0] + 1),
            t_issued=256 * cur_clk_ref[0],
            clk_issued=cur_clk_ref[0],
            pc=cur_pc_ref[0],
            latch=latch,
            mask=m,
            val=v,
            late=False,
            lead_ticks=0,
        ))
        orig_untimed(latch, mask, val)

    sm._issue_timed_write = wrapped_timed
    sm._issue_untimed_write = wrapped_untimed

    init_seen, _ = bench.levels()
    init_levels = {p: (init_seen >> p) & 1 for p in range(16)}

    pending_tx = list(tx_words)
    if pending_tx and tx_delay == 0:
        bench.send(0, pending_tx)
        pending_tx = []

    max_cycles = cycles if cycles is not None else 12000
    auto_stop = cycles is None

    clocks: list[list] = []
    exec_rows: list[ExecRow] = []
    pending_start_clk: int | None = None
    pending_stall_reason = ""
    pending_pc = 0
    idle_streak = 0
    had_activity = False

    cfg = program.config()
    x_init = (overrides or {}).get("x", cfg.get("x", 0))
    y_init = (overrides or {}).get("y", cfg.get("y", 0))

    for clk in range(max_cycles):
        if pending_tx and clk == tx_delay:
            bench.send(0, pending_tx)
            pending_tx = []

        cur_clk_ref[0] = clk
        cur_pc_ref[0] = sm.pc

        prev_T = sm.T
        prev_E = sm.E
        prev_x, prev_y = sm.x, sm.y
        prev_osr, prev_isr = sm.osr, sm.isr
        prev_act_len = len(actions)
        prev_smp_len = len(samples)
        word = sm.memory[sm.pc]
        op = (word >> 13) & 7
        is_timed_in = (op == OP_IN and ((word >> 12) & 1) == 1 and ((word >> 5) & 7) == R_PINS)
        prev_late = sm.late
        prev_pc = sm.pc

        if pending_start_clk is None:
            pending_start_clk = clk
            pending_stall_reason = ""
            pending_pc = prev_pc

        # Record state at start of clock
        t_val = (sm.T - tick_off) if t_ever_written else None
        e_val = (sm.E - tick_off) if e_ever_written else None
        q_targets = [t_entry - tick_off for t_entry, *_ in sm.tw_queue]

        # Determine human-friendly stall label
        stall_lbl = sm.stall_reason
        if stall_lbl == "RETRY" and len(sm.tw_queue) >= 4:
            stall_lbl = "QUEUE"

        clocks.append([
            clk,
            sm.pc,
            t_val,
            e_val,
            sm.x,
            sm.y,
            sm.osr,
            sm.isr,
            len(sm.tw_queue),
            stall_lbl,
            1 if sm.late else 0,
            q_targets,
        ])

        bench.run(1)

        if sm.T != prev_T:
            t_ever_written = True
        if sm.E != prev_E:
            e_ever_written = True

        # Detect completed timed IN sample
        if is_timed_in and not sm.stalled:
            count = (word & 0xF) or 16
            mask = (1 << count) - 1
            val = (sm.gpio_in >> (sm.in_base & 15)) & mask
            samples.append(SampleAction(
                t_sample=prev_T - tick_off,
                clk_taken=clk,
                pc=prev_pc,
                in_base=sm.in_base & 15,
                count=count,
                val=val,
                late=(sm.late and not prev_late),
            ))

        # Record pipeline execution row on instruction completion
        if sm.stalled:
            st_r = "QUEUE" if (sm.stall_reason == "RETRY" and len(sm.tw_queue) >= 4) else sm.stall_reason
            if st_r and not pending_stall_reason:
                pending_stall_reason = st_r
        else:
            new_act = actions[-1] if len(actions) > prev_act_len else None
            new_smp = samples[-1] if len(samples) > prev_smp_len else None
            code_txt = listing[prev_pc].code if prev_pc < len(listing) else ""
            note = ""
            if new_act is not None:
                m = new_act.mask
                # Single-pin value if only one bit set in mask
                if m and (m & (m - 1)) == 0:
                    p_idx = (m & -m).bit_length() - 1
                    bit_v = (new_act.val >> p_idx) & 1
                    if new_act.latch:
                        note = f"dir←{bit_v}"
                    elif new_act.kind == "timed":
                        sub = new_act.t_target % 256
                        sub_s = f" (+{sub}t)" if sub else ""
                        note = f"pin←{bit_v} @ {new_act.t_target}t{sub_s}"
                    else:
                        note = f"pin←{bit_v} (now)"
                else:
                    note = f"0x{new_act.val:x} @ {new_act.t_target}t"
            elif new_smp is not None:
                note = f"sample={new_smp.val} @ {new_smp.t_sample}t"
            elif code_txt.lower().startswith("pull"):
                w_v = sm.osr
                note = f"OSR←0x{w_v:02X} ({w_v:08b})" if w_v <= 0xFF else f"OSR←0x{w_v:04X}"
            elif sm.T != prev_T:
                tb = sm.T - tick_off
                sub = tb % 256
                sub_s = f" (+{sub}t)" if sub else ""
                note = f"T←{tb}t{sub_s}"
            elif sm.y != prev_y:
                note = f"Y←{sm.y}"
            elif sm.x != prev_x:
                note = f"X←{sm.x}"
            elif sm.isr != prev_isr:
                note = f"ISR←0x{sm.isr:x}"

            exec_rows.append(ExecRow(
                idx=len(exec_rows),
                pc=prev_pc,
                clk_start=pending_start_clk,
                clk_exec=clk,
                stall_reason=pending_stall_reason,
                note=note,
                write_kind=new_act.kind if new_act else None,
                t_target=new_act.t_target if new_act else None,
                pin_mask=new_act.mask if new_act else 0,
                pin_val=new_act.val if new_act else 0,
                latch=new_act.latch if new_act else 0,
                late=(new_act.late if new_act else (new_smp.late if new_smp else False)),
                lead_ticks=new_act.lead_ticks if new_act else 0,
                sample_tick=new_smp.t_sample if new_smp else None,
                sample_val=new_smp.val if new_smp else None,
            ))
            pending_start_clk = None
            pending_stall_reason = ""

        if actions or samples or sm.tw_queue or bench.received[0]:
            had_activity = True

        # Smart auto-stop: once TX FIFO & timed-write queue are drained and `now` has passed T
        if auto_stop and had_activity and not pending_tx and not bench.to_send[0] and clk >= last_edge_clk:
            tx_empty = (not sm.tx_fifo and not sm.tx_back and sm.tx_in is None)
            now_b = sm.now - now_off
            t_b = (sm.T - tick_off) if t_ever_written else 0
            past_t = (not t_ever_written) or (now_b >= t_b + 64 * 256)
            if tx_empty and not sm.tw_queue and past_t and sm.stall_reason in ("PULL", "WAIT_EVENT", "WAIT_COND", ""):
                idle_streak += 1
                if idle_streak >= 80:
                    break
            else:
                idle_streak = 0

    if pending_start_clk is not None and pending_stall_reason:
        exec_rows.append(ExecRow(
            idx=len(exec_rows),
            pc=pending_pc,
            clk_start=pending_start_clk,
            clk_exec=None,
            stall_reason=pending_stall_reason,
            note=f"waiting ({pending_stall_reason.lower()})",
        ))

    pins = detect_pins(program, bench, explicit_pins)
    names = dict(pin_names or {})
    ot = cfg.get("out_timed", 0)
    tp = cfg.get("tick_pins", 0)
    timed_out_pins = {(ot >> s) & 15 for s in (0, 8) if (ot >> (s + 4)) & 1}
    tick_in_pins = {(tp >> s) & 15 for s in (0, 8) if (tp >> (s + 4)) & 1}
    for p in pins:
        if p not in names:
            if p in timed_out_pins and len(pins) == 1:
                names[p] = f"PIN {p} (TX)" if "tx" in program.name.lower() else f"PIN {p}"
            elif p in tick_in_pins and len(pins) == 1:
                names[p] = f"PIN {p} (RX)" if "rx" in program.name.lower() else f"PIN {p}"
            else:
                names[p] = f"PIN {p}"

    pin_edges = {p: bench.ticks(p) for p in pins}
    final_T = (sm.T - tick_off) if t_ever_written else None
    late_count = sum(1 for a in actions if a.late) + sum(1 for s in samples if s.late)

    return TraceData(
        name=program.name,
        source_path=str(src_path.name),
        clock_hz=clock_hz,
        tx_words=list(tx_words),
        rx_words=list(bench.received[0]),
        listing=listing,
        pins=pins,
        pin_names=names,
        pin_edges=pin_edges,
        init_levels=init_levels,
        actions=actions,
        samples=samples,
        exec_rows=exec_rows,
        clocks=clocks,
        total_clocks=len(clocks),
        final_T=final_T,
        late_count=late_count,
        unit=cfg.get("unit", 0),
        x_init=x_init,
        y_init=y_init,
        errors=bench.errors(),
    )


# ------------------------------------------------------------------------------ static SVG export

def choose_grid_step(span_clocks: float, target_ticks: int = 8) -> float:
    raw = max(span_clocks / target_ticks, 1.0)
    mag = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 2.5, 5, 10):
        if mult * mag >= raw:
            return mult * mag
    return 10 * mag


def svg_text(x: float, y: float, s: str, color=TEXT, size=11, anchor="start", weight=None, opacity=None) -> str:
    w = f' font-weight="{weight}"' if weight else ""
    o = f' fill-opacity="{opacity}"' if opacity is not None else ""
    return (f'<text x="{fmt_num(x)}" y="{fmt_num(y)}" fill="{color}" font-size="{size}"'
            f' text-anchor="{anchor}"{w}{o}>{escape(str(s))}</text>')


def svg_line(x1: float, y1: float, x2: float, y2: float, color: str, width=1.0,
             dash: str | None = None, opacity: float | None = None) -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    o = f' stroke-opacity="{opacity}"' if opacity is not None else ""
    return (f'<line x1="{fmt_num(x1)}" y1="{fmt_num(y1)}" x2="{fmt_num(x2)}" y2="{fmt_num(y2)}"'
            f' stroke="{color}" stroke-width="{width}"{d}{o}/>')


def svg_rect(x: float, y: float, w: float, h: float, fill: str, stroke: str | None = None,
             rx=0.0, opacity: float | None = None, width=1.0) -> str:
    s = f' stroke="{stroke}" stroke-width="{width}"' if stroke else ""
    o = f' fill-opacity="{opacity}"' if opacity is not None else ""
    r = f' rx="{fmt_num(rx)}"' if rx else ""
    return f'<rect x="{fmt_num(x)}" y="{fmt_num(y)}" width="{fmt_num(w)}" height="{fmt_num(h)}"{r} fill="{fill}"{o}{s}/>'


def render_svg(
    trace: TraceData,
    width: int = 800,
    t0_clk: float | None = None,
    t1_clk: float | None = None,
    title: str | None = None,
    show_queue: bool = False,
) -> str:
    """Render a crisp, publication-ready static SVG timeline of the trace."""
    # Determine time range in ticks
    all_edge_ticks = [t for p in trace.pins for t, _ in trace.pin_edges[p]]
    timed_actions = [a for a in trace.actions if a.kind == "timed" and a.latch == 0]
    all_points = list(all_edge_ticks) + [a.t_target for a in timed_actions]
    if trace.final_T is not None and all_points:
        # Include final_T if it's reasonably close to the last edge (e.g. next-byte cursor)
        last_e = max(all_points)
        span_e = max(last_e - min(all_points), 256 * 20)
        if 0 <= trace.final_T - last_e <= span_e * 0.5:
            all_points.append(trace.final_T)

    if t0_clk is not None and t1_clk is not None:
        t0, t1 = t0_clk * 256.0, t1_clk * 256.0
    elif all_points:
        lo_t, hi_t = min(all_points), max(all_points)
        span = max(hi_t - lo_t, 256 * 16)
        t0 = max(0.0, lo_t - span * 0.04)
        t1 = hi_t + span * 0.05
    else:
        t0, t1 = 0.0, max(trace.total_clocks, 20) * 256.0

    # Layout geometry
    left = 108
    right = 24
    plot_w = width - left - right
    header_h = 46
    cursor_band_h = 48        # T cursor markers + ΔT dimension bracket
    pin_track_h = 52
    pin_gap = 28              # room for tick timestamps under each pin
    queue_h = 46 if show_queue else 0
    queue_gap = 22 if show_queue else 0
    axis_h = 34

    n_pins = max(len(trace.pins), 1)
    y_cursor = header_h
    y_pins_top = y_cursor + cursor_band_h
    y_queue = y_pins_top + n_pins * pin_track_h + (n_pins - 1) * pin_gap + queue_gap
    y_axis = (y_queue + queue_h + 12) if show_queue else (y_pins_top + n_pins * pin_track_h + (n_pins - 1) * pin_gap + 24)
    height = int(y_axis + axis_h)

    def x_of(t: float) -> float:
        return left + (t - t0) / (t1 - t0) * plot_w

    parts: list[str] = []
    # Outer panel
    parts.append(svg_rect(0.5, 0.5, width - 1, height - 1, BG, BORDER, rx=8))

    # Header
    hdr_title = title or trace.source_path
    sub_bits = [f"{trace.clock_hz / 1e6:g} MHz"]
    if trace.tx_words:
        tx_str = ", ".join(f"0x{w:02X}" for w in trace.tx_words[:4])
        if len(trace.tx_words) > 4:
            tx_str += ", ..."
        sub_bits.append(f"TX: {tx_str}")
    sub_bits.append(f"{len(timed_actions)} timed writes")
    if trace.late_count:
        sub_bits.append(f"{trace.late_count} LATE")
    else:
        sub_bits.append("0 late")

    parts.append(svg_text(18, 24, hdr_title, TEXT, 12.5, "start", 700))
    parts.append(svg_text(18, 39, " · ".join(sub_bits),
                          RED if trace.late_count else MUTED, 10, "start"))

    # Compact legend in top-right
    leg_items = [(GREEN, "PIN", "line"), (YELLOW, "T cursor", "tri")]
    if show_queue:
        leg_items.append((PURPLE, "QUEUE (0–4)", "box"))
    if trace.late_count:
        leg_items.append((RED, "LATE", "dot"))
    lx = width - right
    for col, lbl, shape in reversed(leg_items):
        tw = len(lbl) * 6.2
        lx -= tw
        parts.append(svg_text(lx, 26, lbl, MUTED, 9.5, "start"))
        if shape == "line":
            parts.append(svg_line(lx - 16, 22.5, lx - 5, 22.5, col, 2.2))
        elif shape == "tri":
            cx = lx - 10
            parts.append(f'<polygon points="{fmt_num(cx-4)},18.5 {fmt_num(cx+4)},18.5 {fmt_num(cx)},25.5" fill="{col}"/>')
        elif shape == "box":
            parts.append(svg_rect(lx - 15, 18, 10, 8, col, rx=1.5, opacity=0.75))
        elif shape == "dot":
            parts.append(f'<circle cx="{fmt_num(lx - 10)}" cy="22.5" r="3.5" fill="{col}"/>')
        lx -= 28

    parts.append(svg_line(14, header_h + 1, width - 14, header_h + 1, BORDER, 1))

    # Vertical grid lines (nice clock steps)
    span_clk = (t1 - t0) / 256.0
    step_clk = choose_grid_step(span_clk, target_ticks=7)
    first_k = math.ceil((t0 / 256.0) / step_clk)
    k = first_k
    while k * step_clk <= (t1 / 256.0) + 1e-9:
        c = k * step_clk
        gx = x_of(c * 256.0)
        parts.append(svg_line(gx, y_pins_top - 10, gx, y_axis - 4, RAIL, 1))
        clk_lbl = f"{int(c)}" if abs(c - round(c)) < 1e-6 else f"{c:g}"
        anchor = "start" if gx - left < 18 else ("end" if (width - right) - gx < 18 else "middle")
        parts.append(svg_text(gx, y_axis + 10, f"{clk_lbl} clk", MUTED, 9.5, anchor))
        parts.append(svg_text(gx, y_axis + 22, fmt_time_ns(c * 256.0, trace.clock_hz), DIM, 8.5, anchor))
        k += 1

    parts.append(svg_text(left - 14, y_axis + 10, "TIME", MUTED, 9.5, "end", 700))

    # Build lookup from (pin, tick) -> EdgeAction for rich annotations
    timed_by_tick: dict[int, EdgeAction] = {}
    for a in timed_actions:
        timed_by_tick[a.t_target] = a

    # Track 0: Cursor T band
    parts.append(svg_text(left - 12, y_cursor + 34, "CURSOR T", YELLOW, 10, "end", 700))
    parts.append(svg_text(left - 12, y_cursor + 45, "scheduled @t", MUTED, 8.5, "end"))

    # Draw subtle vertical guides + prominent yellow triangles for each unique timed target T
    unique_T = sorted({a.t_target for a in timed_actions if t0 <= a.t_target <= t1})
    y_tri_tip = y_cursor + 44
    for t_val in unique_T:
        tx = x_of(t_val)
        act = timed_by_tick[t_val]
        col = RED if act.late else YELLOW
        parts.append(svg_line(tx, y_tri_tip + 2, tx, y_axis - 6, col, 1.0, "3 3", 0.42))
        parts.append(
            f'<polygon points="{fmt_num(tx - 5)},{fmt_num(y_tri_tip - 8.5)} '
            f'{fmt_num(tx + 5)},{fmt_num(y_tri_tip - 8.5)} '
            f'{fmt_num(tx)},{fmt_num(y_tri_tip)}" fill="{col}"/>'
        )

    # Park marker for final T if it sits cleanly after the last edge (e.g., ready for next byte)
    if (trace.final_T is not None and t0 <= trace.final_T <= t1
            and (not unique_T or trace.final_T > unique_T[-1] + 256)):
        tx = x_of(trace.final_T)
        parts.append(svg_line(tx, y_tri_tip + 2, tx, y_axis - 6, YELLOW, 1.0, "3 3", 0.45))
        parts.append(
            f'<polygon points="{fmt_num(tx - 5)},{fmt_num(y_tri_tip - 8.5)} '
            f'{fmt_num(tx + 5)},{fmt_num(y_tri_tip - 8.5)} '
            f'{fmt_num(tx)},{fmt_num(y_tri_tip)}" fill="{BG}" stroke="{YELLOW}" stroke-width="1.4"/>'
        )
        parts.append(svg_text(tx - 4, y_tri_tip - 12, "next T", YELLOW, 9, "end", 700))

    # Automatic ΔT bracket between first two timed edges (if spacing is representative & fits)
    if len(unique_T) >= 2:
        # Pick the most common positive delta (e.g., bit period) or first pair
        deltas = [unique_T[i + 1] - unique_T[i] for i in range(len(unique_T) - 1)]
        # Prefer first pair if wide enough, else widest pair
        best_i = 0
        if x_of(unique_T[1]) - x_of(unique_T[0]) < 36:
            best_i = max(range(len(deltas)), key=lambda i: deltas[i])
        ta, tb = unique_T[best_i], unique_T[best_i + 1]
        xa, xb = x_of(ta), x_of(tb)
        if xb - xa >= 24:
            by = y_cursor + 23
            parts.append(svg_line(xa, by, xb, by, YELLOW, 1.2))
            parts.append(svg_line(xa, by - 4, xa, by + 4, YELLOW, 1.2))
            parts.append(svg_line(xb, by - 4, xb, by + 4, YELLOW, 1.2))
            dt_lbl = f"ΔT = {fmt_duration_short(tb - ta, trace.clock_hz)}"
            # Place label neatly above or to the right of bracket so it doesn't clip
            mid_x = (xa + xb) / 2
            est_w = len(dt_lbl) * 5.8
            if mid_x - est_w / 2 < left + 4:
                parts.append(svg_text(xa, by - 6, dt_lbl, YELLOW, 9.5, "start", 700))
            elif mid_x + est_w / 2 > width - right - 4:
                parts.append(svg_text(xb, by - 6, dt_lbl, YELLOW, 9.5, "end", 700))
            else:
                parts.append(svg_text(mid_x, by - 6, dt_lbl, YELLOW, 9.5, "middle", 700))

    # Track 1..N: Pin waveforms
    for idx, pin in enumerate(trace.pins):
        col = PIN_COLORS[idx % len(PIN_COLORS)]
        py_top = y_pins_top + idx * (pin_track_h + pin_gap)
        hi = py_top + 8
        lo = py_top + pin_track_h - 6
        mid = (hi + lo) / 2

        # Track label & rail
        pname = trace.pin_names.get(pin, f"PIN {pin}")
        parts.append(svg_text(left - 12, mid - 1, pname, col, 10.5, "end", 700))
        parts.append(svg_text(left - 12, mid + 11, "1 / 0", MUTED, 8.5, "end"))
        parts.append(svg_line(left, lo, width - right, lo, RAIL, 1))
        parts.append(svg_line(left, hi, width - right, hi, RAIL, 1))

        edges = trace.pin_edges.get(pin, [])
        # Build waveform corners inside [t0, t1]
        lvl = trace.init_levels.get(pin, 0)
        for et, ev in edges:
            if et <= t0:
                lvl = ev
        pts: list[tuple[float, float]] = [(x_of(t0), hi if lvl else lo)]
        vis_edges: list[tuple[int, int]] = []
        for et, ev in edges:
            if et <= t0:
                continue
            if et > t1:
                break
            ex = x_of(et)
            pts.append((ex, hi if lvl else lo))
            pts.append((ex, hi if ev else lo))
            lvl = ev
            vis_edges.append((et, ev))
        pts.append((x_of(t1), hi if lvl else lo))

        # Translucent fill under waveform
        poly = [(x_of(t0), lo)] + pts + [(x_of(t1), lo)]
        poly_d = " ".join(f"{fmt_num(px)},{fmt_num(py)}" for px, py in poly)
        parts.append(f'<polygon points="{poly_d}" fill="{col}" fill-opacity="0.11"/>')

        # Stroke
        path_d = " ".join(f"{'M' if i == 0 else 'L'}{fmt_num(px)},{fmt_num(py)}"
                          for i, (px, py) in enumerate(pts))
        parts.append(f'<path d="{path_d}" fill="none" stroke="{col}" stroke-width="2" stroke-linejoin="round"/>')

        # Segment bit labels (0 / 1): split at both pin edges and timed writes targeting this pin
        # so multi-bit runs of equal levels (e.g. 1, 1, 1 in UART) show each bit in its own slot.
        pin_timed_ts = sorted({a.t_target for a in timed_actions if (a.mask >> pin) & 1})
        if trace.final_T is not None and pin_timed_ts and trace.final_T > pin_timed_ts[-1]:
            pin_timed_ts.append(trace.final_T)
        cut_ts = sorted({t0, t1} | {et for et, _ in edges if t0 < et < t1} | {tt for tt in pin_timed_ts if t0 < tt < t1})

        def level_at(t_q: float) -> int:
            lv = trace.init_levels.get(pin, 0)
            for et, ev in edges:
                if et <= t_q:
                    lv = ev
                else:
                    break
            return lv

        for st, en in zip(cut_ts[:-1], cut_ts[1:]):
            if trace.final_T is not None and st >= trace.final_T and en == t1:
                continue
            sx0, sx1 = x_of(st), x_of(en)
            if sx1 - sx0 >= 22:
                sv = level_at(st + 0.5)
                parts.append(svg_text((sx0 + sx1) / 2, mid + 3.5, str(sv),
                                      col if sv else MUTED, 9.5, "middle", 700, 0.85))

        # Edge timestamp labels below rail: prioritize timed (@t) edges over immediate setup edges
        if vis_edges:
            parts.append(svg_text(left - 14, lo + 14, "ticks", DIM, 8.5, "end"))
        labeled_xs: list[float] = []
        # Draw late dots for all late edges first
        for et, ev in vis_edges:
            act = timed_by_tick.get(et)
            if act and act.late:
                parts.append(f'<circle cx="{fmt_num(x_of(et))}" cy="{fmt_num(mid)}" r="4" fill="{RED}"/>')
        # Label timed edges first, then immediate edges if they don't collide
        ordered_edges = (
            [(et, ev, True) for et, ev in vis_edges if et in timed_by_tick]
            + [(et, ev, False) for et, ev in vis_edges if et not in timed_by_tick]
        )
        for et, ev, is_timed in ordered_edges:
            ex = x_of(et)
            if any(abs(ex - ox) < 46 for ox in labeled_xs):
                continue
            act = timed_by_tick.get(et)
            is_late = act.late if act else False
            anchor = "start" if ex - left < 16 else ("end" if (width - right) - ex < 16 else "middle")
            parts.append(svg_line(ex, lo, ex, lo + 4, RED if is_late else MUTED, 1))
            parts.append(svg_text(ex, lo + 14, f"{et}", RED if is_late else MUTED, 8.5, anchor))
            labeled_xs.append(ex)

        # Timed input samples (in pins @t) on this pin
        for smp in trace.samples:
            if smp.in_base <= pin < smp.in_base + smp.count and t0 <= smp.t_sample <= t1:
                sx = x_of(smp.t_sample)
                sc = RED if smp.late else AMBER
                parts.append(
                    f'<polygon points="{fmt_num(sx)},{fmt_num(mid - 5)} {fmt_num(sx + 5)},{fmt_num(mid)} '
                    f'{fmt_num(sx)},{fmt_num(mid + 5)} {fmt_num(sx - 5)},{fmt_num(mid)}" fill="{sc}"/>'
                )

    # Bottom Track: Hardware Queue Depth (0..4)
    if show_queue and trace.clocks:
        q_hi = y_queue + 6
        q_lo = y_queue + queue_h - 4
        q_mid = (q_hi + q_lo) / 2
        parts.append(svg_text(left - 14, q_mid - 1, "QUEUE", PURPLE, 10, "end", 700))
        parts.append(svg_text(left - 14, q_mid + 11, "0..4 entries", MUTED, 8.5, "end"))

        for level in (0, 2, 4):
            gy = q_lo - (level / 4.0) * (q_lo - q_hi)
            parts.append(svg_line(left, gy, width - right, gy, RAIL, 1))
        parts.append(svg_text(left - 4, q_hi + 3, "4", DIM, 7.5, "end"))
        parts.append(svg_text(left - 4, q_lo + 3, "0", DIM, 7.5, "end"))

        # Compress queue steps within [t0, t1]
        q_pts: list[tuple[float, float]] = []
        last_q = 0
        for row in trace.clocks:
            ct = row[0] * 256.0
            ql = row[8]
            if ct < t0:
                last_q = ql
                continue
            if not q_pts:
                qy0 = q_lo - (last_q / 4.0) * (q_lo - q_hi)
                q_pts.append((x_of(t0), qy0))
            if ct > t1:
                break
            if ql != last_q:
                cx = x_of(ct)
                q_pts.append((cx, q_lo - (last_q / 4.0) * (q_lo - q_hi)))
                q_pts.append((cx, q_lo - (ql / 4.0) * (q_lo - q_hi)))
                last_q = ql
        if not q_pts:
            qy0 = q_lo - (last_q / 4.0) * (q_lo - q_hi)
            q_pts.append((x_of(t0), qy0))
        q_pts.append((x_of(t1), q_lo - (last_q / 4.0) * (q_lo - q_hi)))

        q_poly = [(x_of(t0), q_lo)] + q_pts + [(x_of(t1), q_lo)]
        q_poly_d = " ".join(f"{fmt_num(px)},{fmt_num(py)}" for px, py in q_poly)
        parts.append(f'<polygon points="{q_poly_d}" fill="{PURPLE}" fill-opacity="0.16"/>')
        q_path_d = " ".join(f"{'M' if i == 0 else 'L'}{fmt_num(px)},{fmt_num(py)}"
                            for i, (px, py) in enumerate(q_pts))
        parts.append(f'<path d="{q_path_d}" fill="none" stroke="{PURPLE}" stroke-width="1.6"/>')

        # Annotate first plateau where queue is full (4/4) if wide enough
        full_start = None
        best_span = (0.0, 0.0)
        for row in trace.clocks:
            ct = row[0] * 256.0
            if ct < t0 or ct > t1:
                continue
            if row[8] == 4:
                if full_start is None:
                    full_start = ct
            elif full_start is not None:
                if ct - full_start > best_span[1] - best_span[0]:
                    best_span = (full_start, ct)
                full_start = None
        if full_start is not None and t1 - full_start > best_span[1] - best_span[0]:
            best_span = (full_start, t1)
        if best_span[1] > best_span[0]:
            fx0, fx1 = x_of(best_span[0]), x_of(best_span[1])
            if fx1 - fx0 >= 140:
                parts.append(svg_text((fx0 + fx1) / 2, q_hi + 16,
                                      "queue full (4/4) — SM runs ahead, waits for slots",
                                      PURPLE, 8.8, "middle", 600, 0.9))

    desc = (f"Timeline of {trace.source_path} running on the Ticksplitter model at "
            f"{trace.clock_hz / 1e6:g} MHz: cursor T, pin waveforms to exact ticks, and timed-write queue depth.")
    svg_lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-labelledby="t d" '
        f'font-family="{escape(MONO)}">',
        f'<title id="t">{escape(hdr_title)}</title>',
        f'<desc id="d">{escape(desc)}</desc>',
    ] + parts + ["</svg>"]
    return "\n".join(svg_lines) + "\n"


# ------------------------------------------------------------------------------ interactive HTML

def compress_clocks_for_html(clocks: list[list]) -> list[list]:
    """Keep every clock where any tracked state changes (plus first and last clock).
    In JS, binary search finds the exact state for ANY clock in O(log N) while keeping
    even 100k-clock traces tiny and snappy."""
    if not clocks:
        return []
    out = [clocks[0]]
    prev = clocks[0][1:]
    for row in clocks[1:-1]:
        cur = row[1:]
        if cur != prev:
            out.append(row)
            prev = cur
    if len(clocks) > 1:
        out.append(clocks[-1])
    return out


HTML_TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__PAGE_TITLE__</title>
<style>
:root {
  --bg: #121316; --panel: #161b22; --panel2: #14171d; --border: #282a30;
  --text: #e0e0e0; --muted: #64748b; --dim: #334155;
  --yellow: #facc15; --blue: #38bdf8; --green: #22c55e;
  --purple: #a78bfa; --red: #ef4444; --amber: #f59e0b; --teal: #14b8a6;
  --mono: 'SF Mono', Menlo, Monaco, Consolas, 'Courier New', monospace;
}
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; background: var(--bg); color: var(--text);
  font: 12.5px/1.4 var(--mono); overflow: hidden; }
body { display: flex; flex-direction: column; }

header {
  display: flex; align-items: center; gap: 10px; flex-wrap: wrap;
  padding: 9px 16px; background: var(--panel); border-bottom: 1px solid var(--border);
}
header h1 { margin: 0; font-size: 14px; font-weight: 700; letter-spacing: .2px; }
.badge { font-size: 11px; color: var(--muted); }
.badge:empty { display: none; }
.badge + .badge::before { content: "· "; color: var(--border); }
.badge.ok { color: var(--green); }
.badge.bad { color: var(--red); font-weight: 700; }
a.back { color: var(--blue); text-decoration: none; margin-right: 4px; }
a.back:hover { text-decoration: underline; }
.spacer { flex: 1; }

.tabs { display: inline-flex; background: var(--bg); border: 1px solid var(--border); border-radius: 7px; padding: 2px; gap: 2px; }
.tabs button { border: none; background: transparent; color: var(--muted); padding: 4px 12px; border-radius: 5px; font-weight: 600; }
.tabs button.active { background: #232a36; color: var(--text); }

button {
  font: 12px var(--mono); color: var(--text); background: #1e222b; border: 1px solid var(--border);
  border-radius: 6px; padding: 4px 10px; cursor: pointer;
}
button:hover { border-color: var(--muted); background: #262b36; }
button.active-toggle { border-color: rgba(56,189,248,.5); color: var(--blue); background: rgba(56,189,248,.1); }
button.primary { background: #1f3326; border-color: rgba(34,197,94,.45); color: var(--green); }
button.primary:hover { background: #264230; }

/* Views */
.view { display: none; flex: 1; min-height: 0; flex-direction: column; }
.view.active { display: flex; }

/* ---------------- Pipeline (RISC-V style) view ---------------- */
.pipe-legend {
  display: flex; align-items: center; gap: 14px; flex-wrap: wrap;
  padding: 6px 16px; background: var(--panel2); border-bottom: 1px solid var(--border);
  font-size: 11px; color: var(--muted);
}
.lg { display: inline-flex; align-items: center; gap: 6px; }
.pill-demo {
  display: inline-block; padding: 1px 6px; border-radius: 4px; font-size: 10px; font-weight: 700;
}
.pipe-wrap {
  flex: 1; overflow: auto; position: relative; background: var(--bg);
}
table.pipe {
  border-collapse: separate; border-spacing: 0; width: max-content; font-size: 11.5px;
}
table.pipe th, table.pipe td {
  border-right: 1px solid rgba(255,255,255,.05);
  border-bottom: 1px solid rgba(255,255,255,.05);
  padding: 0; white-space: nowrap; vertical-align: middle;
}

/* Sticky left code columns */
.col-idx { position: sticky; left: 0; z-index: 3; width: 34px; min-width: 34px; text-align: right;
  padding: 0 7px !important; background: var(--panel); color: var(--dim); }
.col-code { position: sticky; left: 34px; z-index: 3; width: 230px; min-width: 230px;
  padding: 0 10px !important; background: var(--panel); color: var(--text); }
.col-note { position: sticky; left: 264px; z-index: 3; width: 170px; min-width: 170px;
  padding: 0 10px !important; background: var(--panel); color: var(--muted);
  border-right: 2px solid var(--border) !important; font-size: 10.5px; }

/* Sticky top header rows */
thead tr.hdr-clk th {
  position: sticky; top: 0; z-index: 4; height: 38px; background: #181d25;
  border-bottom: 1px solid var(--border);
}
thead tr.hdr-clk th.col-idx,
thead tr.hdr-clk th.col-code,
thead tr.hdr-clk th.col-note { z-index: 6; background: #181d25; text-align: left; font-size: 10.5px; color: var(--muted); }
thead tr.hdr-clk th.col-idx { text-align: right; }

thead tr.hdr-pin th, thead tr.hdr-pin td {
  position: sticky; top: 38px; z-index: 4; height: 30px; background: #141920;
  border-bottom: 2px solid var(--border);
}
thead tr.hdr-pin th.col-idx,
thead tr.hdr-pin th.col-code,
thead tr.hdr-pin th.col-note { z-index: 6; background: #141920; }

.clk-th {
  width: 58px; min-width: 58px; text-align: center; cursor: pointer;
}
.clk-th:hover { background: #1f2631 !important; }
.clk-th.selected { background: rgba(56,189,248,.16) !important; }
.clk-th .cnum { display: block; font-size: 10.5px; font-weight: 700; color: var(--text); }
.clk-th .ctik { display: block; font-size: 9px; color: var(--muted); font-weight: 400; }

.gap-th, .gap-td {
  width: 44px; min-width: 44px; text-align: center; background: #101216 !important;
  color: var(--dim); font-size: 9px; border-right: 1px dashed var(--border) !important;
  border-left: 1px dashed var(--border);
}
.gap-th { cursor: pointer; }
.gap-th:hover { color: var(--blue); }

/* Pin output data strip */
.pin-cell {
  text-align: center; position: relative; height: 30px;
}
.pin-lvl {
  display: inline-block; width: 100%; height: 100%; line-height: 30px; font-size: 10px;
}
.pin-lvl.hi { background: rgba(34,197,94,.08); color: rgba(34,197,94,.55); }
.pin-lvl.lo { background: transparent; color: var(--dim); }
.pin-fire {
  display: inline-flex; flex-direction: column; align-items: center; justify-content: center;
  width: calc(100% - 6px); height: 24px; border-radius: 4px; font-size: 10px; font-weight: 700;
  background: rgba(34,197,94,.22); border: 1px solid rgba(34,197,94,.6); color: var(--green);
  line-height: 1.05;
}
.pin-fire.val0 { background: rgba(56,189,248,.16); border-color: rgba(56,189,248,.55); color: var(--blue); }
.pin-fire.late { background: rgba(239,68,68,.24); border-color: var(--red); color: var(--red); }
.pin-fire small { font-size: 8px; opacity: .85; font-weight: 500; }

/* Pipeline body rows */
tbody tr { height: 28px; }
tbody tr:hover td { background-color: rgba(255,255,255,.025); }
tbody tr:hover td.col-idx,
tbody tr:hover td.col-code,
tbody tr:hover td.col-note { background-color: #1c222c; }
tbody tr.row-sel td { background-color: rgba(250,204,21,.06); }
tbody tr.row-sel td.col-idx,
tbody tr.row-sel td.col-code,
tbody tr.row-sel td.col-note { background-color: #232833; }

.ins-pc { color: var(--dim); font-size: 10px; margin-right: 6px; }
.ins-timed { color: var(--yellow); }
.note-data { color: var(--green); }
.note-time { color: var(--yellow); }
.note-osr { color: var(--blue); font-weight: 600; }

.stage-td {
  width: 58px; min-width: 58px; height: 28px; text-align: center; position: relative; padding: 2px !important;
}
.stage-td.col-hl { background: rgba(56,189,248,.07); }

.st {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  height: 22px; border-radius: 4px; font-size: 10px; font-weight: 700; line-height: 1.05;
  position: relative; overflow: hidden; cursor: pointer;
}
.st-ex { background: rgba(56,189,248,.22); border: 1px solid rgba(56,189,248,.6); color: var(--blue); }
.st-stall { background: rgba(245,158,11,.15); border: 1px dashed rgba(245,158,11,.55); color: var(--amber); font-size: 9px; }
.st-arm { background: rgba(250,204,21,.18); border: 1px solid rgba(250,204,21,.6); color: var(--yellow); }
.st-out { background: rgba(34,197,94,.22); border: 1px solid rgba(34,197,94,.7); color: var(--green); }
.st-out.val0 { background: rgba(34,197,94,.13); border-color: rgba(34,197,94,.55); color: #86efac; }
.st-out.late { background: rgba(239,68,68,.26); border-color: var(--red); color: var(--red); }
.st-imm { background: rgba(20,184,166,.18); border: 1px solid rgba(20,184,166,.55); color: var(--teal); }
.st-smp { background: rgba(245,158,11,.22); border: 1px solid var(--amber); color: var(--amber); }
.st small { font-size: 8px; opacity: .88; font-weight: 500; }

/* Sub-clock tick position marker inside OUT cell */
.sub-mark {
  position: absolute; top: 0; bottom: 0; width: 2px; background: var(--yellow); opacity: .9;
  pointer-events: none;
}

/* Queue & Stall horizontal bridge connectors */
.q-line {
  height: 4px; margin: 0 -2px; background: rgba(167,139,250,.45); border-radius: 2px;
  position: relative; cursor: pointer;
}
.q-line.gap {
  background: repeating-linear-gradient(90deg, rgba(167,139,250,.55) 0 4px, transparent 4px 8px);
}
.stall-line.gap {
  height: 4px; margin: 0 -2px;
  background: repeating-linear-gradient(90deg, rgba(245,158,11,.55) 0 4px, transparent 4px 8px);
}

/* ---------------- Timeline view ---------------- */
.controls {
  display: flex; align-items: center; gap: 8px; padding: 8px 16px;
  background: var(--panel2); border-bottom: 1px solid var(--border);
}
/* The clock bar: our own, so a drag is one pointer capture and the thumb moves with the mouse */
.scrub { flex: 1; position: relative; height: 22px; margin: 0 8px; cursor: pointer; touch-action: none; outline: none; }
.scrub::before { content: ""; position: absolute; left: 0; right: 0; top: 9px; height: 4px;
  border-radius: 2px; background: var(--border); }
.scrub-fill { position: absolute; left: 0; top: 9px; height: 4px; border-radius: 2px; background: var(--blue); }
.scrub-thumb { position: absolute; top: 4px; width: 14px; height: 14px; margin-left: -7px;
  border-radius: 50%; background: var(--blue); }
.scrub:hover .scrub-thumb, .scrub.drag .scrub-thumb { box-shadow: 0 0 0 4px rgba(56,189,248,.25); }
.tl-main { display: grid; grid-template-rows: auto 1fr; flex: 1; min-height: 0; }
#sidebar {
  display: flex; flex-direction: column; border-top: 1px solid var(--border);
  background: var(--panel); min-height: 0;
}
.regs {
  display: flex; flex-wrap: wrap; gap: 4px 18px; padding: 6px 16px;
  border-bottom: 1px solid var(--border); font-size: 11.5px;
}
.reg span { color: var(--muted); margin-right: 6px; }
.reg b { font-weight: 700; }
.reg.c-blue b { color: var(--blue); }
.reg.c-yellow b { color: var(--yellow); }
.reg.c-purple b { color: var(--purple); }
.reg.c-amber b { color: var(--amber); }
.reg.c-red b { color: var(--red); }
#stall-banner { margin-left: auto; color: var(--amber); }
#code { flex: 1; overflow: auto; padding: 6px 0; }
.code-row {
  display: grid; grid-template-columns: 32px 72px 1fr; gap: 8px; padding: 1px 16px;
  cursor: pointer; border-left: 3px solid transparent; white-space: pre;
}
.code-row:hover { background: rgba(255,255,255,.03); }
.code-row.active { background: rgba(250,204,21,.13); border-left-color: var(--yellow); }
.code-row .pc { color: var(--dim); text-align: right; }
.code-row .lbl { color: var(--muted); overflow: hidden; text-overflow: ellipsis; }
.code-row .ins { color: var(--text); }
.code-row .cmt { color: var(--muted); }
#viewport { position: relative; overflow: hidden; background: var(--bg); cursor: grab; }
#viewport:active { cursor: grabbing; }
#canvas { width: 100%; height: 100%; display: block; }

#tooltip {
  position: fixed; pointer-events: none; display: none; z-index: 100;
  background: #1b2029; border: 1px solid var(--border); border-radius: 6px;
  padding: 8px 10px; font-size: 11px; line-height: 1.5; max-width: 340px;
  box-shadow: 0 8px 24px rgba(0,0,0,.55);
}
.hint { color: var(--muted); font-size: 10.5px; margin-left: auto; }

/* ---------------- Light theme ---------------- */
body.light {
  --bg: #ffffff; --panel: #f6f8fa; --panel2: #eef1f4; --border: #d0d7de;
  --text: #1f2328; --muted: #57606a; --dim: #8c959f;
  --yellow: #9a6700; --blue: #0969da; --green: #1a7f37;
  --purple: #8250df; --red: #cf222e; --amber: #bc4c00; --teal: #0f766e;
}
body.light .tabs button.active { background: #ffffff; box-shadow: 0 1px 2px rgba(0,0,0,.12); }
body.light button { background: #f6f8fa; }
body.light button:hover { background: #eaeef2; }
body.light button.primary { background: #dafbe1; border-color: rgba(26,127,55,.4); }
body.light button.primary:hover { background: #c6f1d0; }
body.light table.pipe th, body.light table.pipe td {
  border-right-color: rgba(0,0,0,.06); border-bottom-color: rgba(0,0,0,.06);
}
body.light thead tr.hdr-clk th { background: #eef1f4; }
body.light thead tr.hdr-pin th, body.light thead tr.hdr-pin td { background: #f6f8fa; }
body.light .clk-th:hover { background: #e2e7ec !important; }
body.light .gap-th, body.light .gap-td { background: #f3f4f6 !important; }
body.light .pin-lvl.hi { background: rgba(26,127,55,.08); color: rgba(26,127,55,.7); }
body.light tbody tr:hover td { background-color: rgba(0,0,0,.025); }
body.light tbody tr:hover td.col-idx,
body.light tbody tr:hover td.col-code,
body.light tbody tr:hover td.col-note { background-color: #eaeef2; }
body.light tbody tr.row-sel td { background-color: rgba(154,103,0,.07); }
body.light tbody tr.row-sel td.col-idx,
body.light tbody tr.row-sel td.col-code,
body.light tbody tr.row-sel td.col-note { background-color: #fff8c5; }
body.light .st-ex { background: rgba(9,105,218,.12); border-color: rgba(9,105,218,.55); }
body.light .st-stall { background: rgba(188,76,0,.08); border-color: rgba(188,76,0,.5); }
body.light .st-arm { background: rgba(212,167,44,.2); border-color: rgba(154,103,0,.55); }
body.light .st-out { background: rgba(26,127,55,.14); border-color: rgba(26,127,55,.6); }
body.light .st-out.val0 { background: rgba(26,127,55,.07); border-color: rgba(26,127,55,.45); color: #1a7f37; }
body.light .st-imm { background: rgba(15,118,110,.1); border-color: rgba(15,118,110,.5); }
body.light .pin-fire { background: rgba(26,127,55,.14); border-color: rgba(26,127,55,.6); }
body.light .pin-fire.val0 { background: rgba(9,105,218,.1); border-color: rgba(9,105,218,.5); }
body.light .sub-mark { background: #bf8700; }
body.light .q-line { background: rgba(130,80,223,.4); }
body.light .code-row:hover { background: rgba(0,0,0,.03); }
body.light .code-row.active { background: #fff8c5; }
body.light #tooltip { background: #ffffff; box-shadow: 0 8px 24px rgba(140,149,159,.35); }
</style>
</head>
<body>
<header>
  <a id="back" class="back" href="" style="display:none" title="Back to the editor">← Editor</a>
  <h1 id="hdr-title"></h1>
  <span class="badge" id="hdr-clk"></span>
  <span class="badge" id="hdr-tx"></span>
  <span class="badge" id="hdr-rx"></span>
  <span class="badge" id="hdr-late"></span>
  <div class="tabs">
    <button id="tab-pipe" class="active">Pipeline</button>
    <button id="tab-tl">Timeline</button>
  </div>
  <div class="spacer"></div>
  <div id="pipe-actions" style="display:flex;gap:8px;align-items:center">
    <button id="btn-compact" class="active-toggle" title="Collapse long idle clock gaps">Compact gaps</button>
  </div>
  <div id="tl-actions" style="display:none;gap:6px;align-items:center">
    <button id="btn-zoom-out" title="Zoom out (-)">−</button>
    <button id="btn-zoom-in" title="Zoom in (+)">+</button>
    <button id="btn-fit" title="Fit the whole run (0)">Fit</button>
  </div>
  <button id="btn-export" title="Download this view as SVG, in the current theme">SVG ↓</button>
  <button id="btn-theme" title="Light or dark theme">☀ Light</button>
</header>

<!-- Pipeline View (default) -->
<section id="view-pipe" class="view active">
  <div class="pipe-legend">
    <span>1 column = 1 clock = 256 ticks</span>
    <span class="lg"><span class="pill-demo st-ex">EX</span> executes</span>
    <span class="lg"><span class="pill-demo st-stall">STALL</span> waits</span>
    <span class="lg"><span style="display:inline-block;width:18px;height:4px;background:rgba(167,139,250,.65);border-radius:2px"></span> queued</span>
    <span class="lg"><span class="pill-demo st-arm">ARM</span> delay line armed</span>
    <span class="lg"><span class="pill-demo st-out">OUT 1</span> the pin changes; the yellow bar is the tick</span>
    <span class="hint">hover for ticks · click a clock to open it in Timeline</span>
  </div>
  <div class="pipe-wrap" id="pipe-wrap">
    <table class="pipe" id="pipe-table"></table>
  </div>
</section>

<!-- Timeline View -->
<section id="view-tl" class="view">
  <div class="controls" id="controls">
    <button id="btn-start" title="First clock">⏮</button>
    <button id="btn-back" title="Step back 1 clock (←)">◀</button>
    <button id="btn-play" title="Play / Pause (Space)">▶ Play</button>
    <button id="btn-fwd" title="Step forward 1 clock (→)">▶</button>
    <button id="btn-end" title="Last clock">⏭</button>
    <button id="btn-prev-edge" title="Previous scheduled edge (p)">◀ edge</button>
    <button id="btn-next-edge" title="Next scheduled edge (n)">edge ▶</button>
    <div id="scrubber" class="scrub" title="Drag to move through the run"><div class="scrub-fill"></div><div class="scrub-thumb"></div></div>
    <span id="clk-readout" style="min-width:150px;text-align:right;color:var(--blue)"></span>
  </div>
  <div class="tl-main">
    <section id="viewport" title="Drag the blue line to move the cursor · drag elsewhere to pan · scroll to zoom · click to put the cursor there">
      <canvas id="canvas"></canvas>
    </section>
    <aside id="sidebar">
      <div class="regs" id="regs"></div>
      <div id="code"></div>
    </aside>
  </div>
</section>

<div id="tooltip"></div>

<script>
const D = __DATA_JSON__;

// ---------------- Theme ----------------
// Drawing code is written in dark colors; in light theme tc() maps them, for the canvas
// (through the fillStyle/strokeStyle setters) and for exported SVG (themeSvg()).
const LIGHT_MAP = {
  "#121316": "#ffffff", "#161b22": "#f6f8fa", "#282a30": "#d0d7de", "#101216": "#f3f4f6",
  "#e0e0e0": "#1f2328", "#64748b": "#57606a", "#334155": "#8c959f", "#475569": "#8c959f",
  "#facc15": "#9a6700", "#38bdf8": "#0969da", "#22c55e": "#1a7f37", "#a78bfa": "#8250df",
  "#ef4444": "#cf222e", "#f59e0b": "#bc4c00", "#14b8a6": "#0f766e", "#86efac": "#1a7f37",
  "rgba(255,255,255,0.06)": "rgba(0,0,0,0.08)", "rgba(255,255,255,0.04)": "rgba(0,0,0,0.06)",
};
let lightTheme = (localStorage.getItem("ts-theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark")) === "light";
function tc(c) { return (lightTheme && typeof c === "string" && LIGHT_MAP[c.toLowerCase()]) || c; }
function themeSvg(svg) {
  if (!lightTheme) return svg;
  for (const [d, l] of Object.entries(LIGHT_MAP)) svg = svg.split(d).join(l).split(d.toUpperCase()).join(l);
  return svg;
}
function applyTheme() {
  document.body.classList.toggle("light", lightTheme);
  document.getElementById("btn-theme").textContent = lightTheme ? "☾ Dark" : "☀ Light";
}
applyTheme();

let activeTab = "pipe";
let compactGaps = true;
let selectedRowIdx = -1;
let selectedClk = -1;

// Timeline state
let curClk = 0;
let playing = false;
let rafId = null;

const allEdgeTicks = D.pins.flatMap(p => p.edges.map(e => e[0]));
const timedActs = D.actions.filter(a => a.kind === "timed" && a.latch === 0);
const allPts = [...allEdgeTicks, ...timedActs.map(a => a.tTarget)];
if (D.finalT !== null && allPts.length) {
  const mx = Math.max(...allPts), mn = Math.min(...allPts);
  if (D.finalT >= mx && D.finalT - mx <= Math.max(mx - mn, 256 * 20) * 0.5) allPts.push(D.finalT);
}
const minT = allPts.length ? Math.max(0, Math.min(...allPts) - Math.max(Math.max(...allPts) - Math.min(...allPts), 256 * 16) * 0.04) : 0;
const maxT = allPts.length ? Math.max(...allPts) + Math.max(Math.max(...allPts) - Math.min(...allPts), 256 * 16) * 0.05 : Math.max(D.totalClocks, 20) * 256;
let viewT0 = minT, viewT1 = maxT;

const actionByTarget = new Map();
for (const a of D.actions) {
  if (a.latch === 0) actionByTarget.set(a.tTarget, a);
}

function stateAt(clk) {
  const arr = D.clocks;
  if (!arr.length) return [clk, 0, null, null, 0, 0, 0, 0, 0, "", 0, []];
  let lo = 0, hi = arr.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (arr[mid][0] <= clk) lo = mid; else hi = mid - 1;
  }
  return arr[lo];
}

function fmtNs(ticks) {
  const ns = (ticks / 256) * (1e9 / D.clockHz);
  if (Math.abs(ns) >= 1e6) return (ns / 1e6).toFixed(3) + " ms";
  if (Math.abs(ns) >= 1e3) return (ns / 1e3).toFixed(2) + " µs";
  return ns.toFixed(1) + " ns";
}

function esc(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function chooseStep(spanClks, target = 8) {
  const raw = Math.max(spanClks / target, 0.5);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * mag >= raw) return m * mag;
  return 10 * mag;
}

function pinLevelAt(pin, tick) {
  let lv = pin.init;
  for (const [et, ev] of pin.edges) {
    if (et <= tick) lv = ev; else break;
  }
  return lv;
}

function singleBitOf(mask, val) {
  if (mask && (mask & (mask - 1)) === 0) {
    const idx = Math.round(Math.log2(mask));
    return (val >> idx) & 1;
  }
  return val;
}

// Header badges
document.getElementById("hdr-title").textContent = D.name;
if (D.back) { const b = document.getElementById("back"); b.href = D.back; b.style.display = ""; }
document.getElementById("hdr-clk").textContent = (D.clockHz / 1e6) + " MHz · 256 ticks/clk";
document.getElementById("hdr-tx").textContent = D.txWords.length
  ? "TX: " + D.txWords.map(w => w <= 0xFF ? `0b${w.toString(2).padStart(8,"0")} (0x${w.toString(16).toUpperCase().padStart(2,"0")})` : `0x${w.toString(16).toUpperCase()}`).join(", ")
  : `${D.totalClocks} clocks`;
const rxBadge = document.getElementById("hdr-rx");
rxBadge.textContent = D.rxWords.length
  ? "RX: " + D.rxWords.slice(0, 8).map(w => `0x${w.toString(16).toUpperCase().padStart(2,"0")}`).join(", ") + (D.rxWords.length > 8 ? ` … (${D.rxWords.length})` : "")
  : "";
rxBadge.style.display = D.rxWords.length ? "" : "none";
const lateBadge = document.getElementById("hdr-late");
lateBadge.textContent = D.lateCount ? `${D.lateCount} LATE` : "0 late";
lateBadge.className = "badge " + (D.lateCount ? "bad" : "ok");

// Tooltip helper
const tooltip = document.getElementById("tooltip");
function showTip(ev, html) {
  tooltip.innerHTML = html;
  tooltip.style.display = "block";
  const w = tooltip.offsetWidth || 260, h = tooltip.offsetHeight || 80;
  tooltip.style.left = Math.min(window.innerWidth - w - 12, Math.max(8, ev.clientX + 14)) + "px";
  tooltip.style.top = Math.min(window.innerHeight - h - 12, Math.max(8, ev.clientY + 14)) + "px";
}
function hideTip() { tooltip.style.display = "none"; }

// ============================================================================
// PIPELINE VIEW (RISC-V style)
// ============================================================================

let pipeCols = [];

function buildPipeColumns() {
  const rows = D.execRows;
  if (!rows.length) return [];

  if (!compactGaps) {
    let maxC = 0;
    for (const r of rows) {
      if (r.clkExec !== null) maxC = Math.max(maxC, r.clkExec);
      if (r.tTarget !== null) maxC = Math.max(maxC, Math.floor(r.tTarget / 256));
    }
    const cap = Math.min(maxC, 220);
    const cols = [];
    for (let c = 0; c <= cap; c++) cols.push({ kind: "clk", clk: c });
    if (maxC > cap) cols.push({ kind: "gap", from: cap + 1, to: maxC, count: maxC - cap });
    return cols;
  }

  const pts = new Set();
  for (const r of rows) {
    pts.add(r.clkStart);
    if (r.clkExec !== null) {
      pts.add(r.clkExec);
      if (r.clkExec - r.clkStart <= 4) {
        for (let c = r.clkStart; c <= r.clkExec; c++) pts.add(c);
      } else {
        pts.add(r.clkStart + 1);
        pts.add(r.clkExec - 1);
      }
    } else {
      pts.add(r.clkStart + 1);
    }
    if (r.writeKind === "timed" && r.tTarget !== null) {
      const cf = Math.floor(r.tTarget / 256);
      pts.add(cf);
      if (cf - 1 > (r.clkExec ?? -1)) pts.add(cf - 1);
    } else if (r.writeKind === "immediate" && r.clkExec !== null) {
      pts.add(r.clkExec + 1);
    }
    if (r.sampleTick !== null) {
      pts.add(Math.floor(r.sampleTick / 256));
    }
  }
  const sorted = [...pts].filter(c => c >= 0).sort((a, b) => a - b);
  const cols = [];
  for (let i = 0; i < sorted.length; i++) {
    const c = sorted[i];
    if (i > 0) {
      const prev = sorted[i - 1];
      const diff = c - prev - 1;
      if (diff > 0 && diff <= 3) {
        for (let k = prev + 1; k < c; k++) cols.push({ kind: "clk", clk: k });
      } else if (diff > 3) {
        cols.push({ kind: "gap", from: prev + 1, to: c - 1, count: diff });
      }
    }
    cols.push({ kind: "clk", clk: c });
  }
  return cols;
}

function renderPipeline() {
  const table = document.getElementById("pipe-table");
  const rows = D.execRows;
  pipeCols = buildPipeColumns();
  const primaryPin = D.pins[0] || null;

  // Map fire clocks -> timed row for pin strip
  const fireByClk = new Map();
  for (const r of rows) {
    if (r.writeKind === "timed" && r.latch === 0 && r.tTarget !== null) {
      const cf = Math.floor(r.tTarget / 256);
      fireByClk.set(cf, r);
    }
  }

  let html = "<thead>";
  // Row 1: Clock & ticks header
  html += `<tr class="hdr-clk">`;
  html += `<th class="col-idx">#</th>`;
  html += `<th class="col-code">Instruction (1 clk = 256 ticks)</th>`;
  html += `<th class="col-note">Data / Effect</th>`;
  for (const col of pipeCols) {
    if (col.kind === "gap") {
      html += `<th class="gap-th" data-gap="1" title="Click to toggle compact/linear">···<br>${col.count} clk</th>`;
    } else {
      const sel = col.clk === selectedClk ? " selected" : "";
      html += `<th class="clk-th${sel}" data-clk="${col.clk}"><span class="cnum">clk ${col.clk}</span><span class="ctik">${col.clk * 256}t</span></th>`;
    }
  }
  html += `</tr>`;

  // Row 2: Pin Data Output strip (aligned directly with clock columns!)
  if (primaryPin) {
    html += `<tr class="hdr-pin">`;
    html += `<th class="col-idx" style="color:${tc(primaryPin.color)}">OUT</th>`;
    html += `<th class="col-code" style="color:${tc(primaryPin.color)};font-weight:700">${esc(primaryPin.name)} — data on wire</th>`;
    html += `<th class="col-note" style="color:var(--muted)">bit @ exact tick</th>`;
    for (const col of pipeCols) {
      if (col.kind === "gap") {
        html += `<td class="gap-td">···</td>`;
      } else {
        const fire = fireByClk.get(col.clk);
        if (fire) {
          const bv = singleBitOf(fire.pinMask, fire.pinVal);
          const sub = fire.tTarget - col.clk * 256;
          const cls = fire.late ? "late" : (bv === 0 ? "val0" : "");
          html += `<td class="pin-cell"><span class="pin-fire ${cls}" data-tip-fire="${fire.idx}">${bv}<small>+${sub}t</small></span></td>`;
        } else {
          const lv = pinLevelAt(primaryPin, col.clk * 256 + 128);
          html += `<td class="pin-cell"><span class="pin-lvl ${lv ? "hi" : "lo"}">${lv}</span></td>`;
        }
      }
    }
    html += `</tr>`;
  }
  html += "</thead><tbody>";

  // Body: one row per executed instruction
  for (const r of rows) {
    const ins = D.listing[r.pc] || { code: `pc=${r.pc}`, line: 0 };
    const isTimed = ins.code.includes("@t");
    const rowCls = r.idx === selectedRowIdx ? "row-sel" : "";
    const noteCls = r.note.startsWith("OSR") ? "note-osr"
      : (r.note.startsWith("T←") ? "note-time" : (r.note.startsWith("pin←") ? "note-data" : ""));

    const clkFire = (r.writeKind === "timed" && r.tTarget !== null) ? Math.floor(r.tTarget / 256) : null;
    const subTicks = (r.writeKind === "timed" && r.tTarget !== null) ? (r.tTarget - clkFire * 256) : 0;
    const clkArm = (clkFire !== null && r.clkExec !== null && clkFire - 1 > r.clkExec) ? (clkFire - 1) : null;
    const immOutClk = (r.writeKind === "immediate" && r.clkExec !== null) ? (r.clkExec + 1) : null;

    html += `<tr class="${rowCls}" data-row="${r.idx}">`;
    html += `<td class="col-idx">${r.idx}</td>`;
    html += `<td class="col-code"><span class="ins-pc">${String(r.pc).padStart(2," ")}</span><span class="${isTimed ? "ins-timed" : ""}">${esc(ins.code)}</span></td>`;
    html += `<td class="col-note ${noteCls}">${esc(r.note)}</td>`;

    for (const col of pipeCols) {
      if (col.kind === "gap") {
        // Bridge stall or queue cleanly across compressed gaps
        const stallAcross = r.clkStart < col.from && (r.clkExec === null || r.clkExec > col.to);
        const queueAcross = r.writeKind === "timed" && r.clkExec !== null && clkFire !== null
          && r.clkExec < col.from && (clkArm ?? clkFire) > col.to;
        if (stallAcross) {
          html += `<td class="gap-td"><div class="stall-line gap" title="Stalled across ${col.count} clocks"></div></td>`;
        } else if (queueAcross) {
          html += `<td class="gap-td"><div class="q-line gap" title="Waiting in 4-entry queue across ${col.count} clocks"></div></td>`;
        } else {
          html += `<td class="gap-td"></td>`;
        }
        continue;
      }

      const c = col.clk;
      const hl = c === selectedClk ? " col-hl" : "";
      let cell = "";

      if (r.clkExec === null) {
        if (c >= r.clkStart) {
          cell = `<div class="st st-stall" data-cell="${r.idx}:${c}:STALL">STALL</div>`;
        }
      } else if (c >= r.clkStart && c < r.clkExec) {
        cell = `<div class="st st-stall" data-cell="${r.idx}:${c}:STALL">${r.stall || "STALL"}</div>`;
      } else if (c === r.clkExec) {
        cell = `<div class="st st-ex" data-cell="${r.idx}:${c}:EX">EX</div>`;
      } else if (r.writeKind === "timed" && clkFire !== null) {
        if (c === clkFire) {
          const bv = singleBitOf(r.pinMask, r.pinVal);
          const cls = r.late ? "late" : (bv === 0 ? "val0" : "");
          const pct = Math.min(96, Math.max(4, (subTicks / 256) * 100));
          const lbl = r.late ? `LATE ${bv}` : `OUT ${bv}`;
          cell = `<div class="st st-out ${cls}" data-cell="${r.idx}:${c}:OUT">`
            + `<span class="sub-mark" style="left:${pct.toFixed(1)}%"></span>`
            + `${lbl}<small>+${subTicks}t</small></div>`;
        } else if (c === clkArm) {
          cell = `<div class="st st-arm" data-cell="${r.idx}:${c}:ARM">ARM</div>`;
        } else if (c > r.clkExec && c < (clkArm ?? clkFire)) {
          cell = `<div class="q-line" data-cell="${r.idx}:${c}:Q"></div>`;
        }
      } else if (c === immOutClk) {
        const bv = singleBitOf(r.pinMask, r.pinVal);
        const lbl = r.latch ? `DIR ${bv}` : `OUT ${bv}`;
        cell = `<div class="st st-imm" data-cell="${r.idx}:${c}:IMM">${lbl}</div>`;
      } else if (r.sampleTick !== null && c === Math.floor(r.sampleTick / 256)) {
        cell = `<div class="st st-smp" data-cell="${r.idx}:${c}:SMP">IN ${r.sampleVal}</div>`;
      }

      html += `<td class="stage-td${hl}">${cell}</td>`;
    }
    html += `</tr>`;
  }
  html += "</tbody>";
  table.innerHTML = html;
}

// Pipeline interactions (delegated on table)
const pipeTable = document.getElementById("pipe-table");
pipeTable.addEventListener("mousemove", e => {
  const cellEl = e.target.closest("[data-cell]");
  if (cellEl) {
    const [rIdx, cStr, stage] = cellEl.dataset.cell.split(":");
    const r = D.execRows[Number(rIdx)];
    const c = Number(cStr);
    const ins = D.listing[r.pc] || { code: `pc=${r.pc}`, line: "?" };
    const lines = [
      `<b style="color:var(--yellow)">${esc(ins.code)}</b> <span style="color:var(--muted)">(PC ${r.pc}, line ${ins.line})</span>`,
      `clock: <b>clk ${c}</b> (${c * 256} ticks · ${fmtNs(c * 256)})`,
    ];
    if (stage === "EX") {
      lines.push(`stage: <b style="color:var(--blue)">EX</b> — executes in 1 clock (256 ticks)`);
      if (r.note) lines.push(`effect: <b>${esc(r.note)}</b>`);
      if (r.writeKind === "timed") {
        lines.push(`lead time: <b>${(r.lead / 256).toFixed(2)} clk</b> (${r.lead} ticks) · ${r.late ? '<b style="color:var(--red)">LATE (&lt; 2 clk)</b>' : '<b style="color:var(--green)">ON TIME (≥ 2 clk)</b>'}`);
      }
    } else if (stage === "STALL") {
      lines.push(`stage: <b style="color:var(--amber)">STALL (${r.stall || "WAIT"})</b> — waiting before executing`);
    } else if (stage === "Q") {
      lines.push(`stage: <b style="color:var(--purple)">QUEUE</b> — waiting in 4-entry hardware queue until T = ${r.tTarget}t`);
    } else if (stage === "ARM") {
      const sub = r.tTarget % 256;
      lines.push(`stage: <b style="color:var(--yellow)">ARM</b> — delay line loads tap for +${sub} ticks (${fmtNs(sub)})`);
    } else if (stage === "OUT") {
      const sub = r.tTarget % 256;
      const bv = singleBitOf(r.pinMask, r.pinVal);
      lines.push(`stage: <b style="color:var(--green)">PIN OUT = ${bv}</b> at exact tick <b>${r.tTarget}</b> (clk ${c} + ${sub} ticks = ${fmtNs(r.tTarget)})`);
      lines.push(`issued at clk ${r.clkExec} · lead ${(r.lead / 256).toFixed(2)} clk`);
    } else if (stage === "IMM") {
      const bv = singleBitOf(r.pinMask, r.pinVal);
      lines.push(`stage: <b style="color:var(--teal)">IMMEDIATE</b> — applies at rising edge of clk ${c} (${c * 256} ticks), value ${bv}`);
    }
    showTip(e, lines.join("<br>"));
    return;
  }
  const fireEl = e.target.closest("[data-tip-fire]");
  if (fireEl) {
    const r = D.execRows[Number(fireEl.dataset.tipFire)];
    const bv = singleBitOf(r.pinMask, r.pinVal);
    const cf = Math.floor(r.tTarget / 256), sub = r.tTarget - cf * 256;
    const ins = D.listing[r.pc] || { code: "" };
    showTip(e,
      `<b style="color:var(--green)">Data out: ${bv}</b><br>`
      + `exact instant: <b>${r.tTarget} ticks</b> (clk ${cf} + ${sub}t · ${fmtNs(r.tTarget)})<br>`
      + `scheduled by: <code>${esc(ins.code)}</code> at clk ${r.clkExec}`
    );
    return;
  }
  hideTip();
});
pipeTable.addEventListener("mouseleave", hideTip);
pipeTable.addEventListener("click", e => {
  const gap = e.target.closest("[data-gap]");
  if (gap) { toggleCompact(); return; }
  const th = e.target.closest("th[data-clk]");
  if (th) {
    const c = Number(th.dataset.clk);
    selectedClk = c;
    setClock(c);
    if (D.view === "pipeline") renderPipeline(); else switchTab("tl");
    return;
  }
  const tr = e.target.closest("tr[data-row]");
  if (tr) {
    const idx = Number(tr.dataset.row);
    selectedRowIdx = (selectedRowIdx === idx) ? -1 : idx;
    const r = D.execRows[idx];
    if (r && r.clkExec !== null) selectedClk = r.clkExec;
    renderPipeline();
  }
});

function toggleCompact() {
  compactGaps = !compactGaps;
  document.getElementById("btn-compact").classList.toggle("active-toggle", compactGaps);
  document.getElementById("btn-compact").textContent = compactGaps ? "Compact gaps" : "Linear clocks";
  renderPipeline();
}
document.getElementById("btn-compact").onclick = toggleCompact;

// Export Pipeline SVG
function exportPipelineSvg() {
  const rows = D.execRows;
  const cols = pipeCols;
  const colW = 54, gapW = 36, leftW = 340, topH = 92, rowH = 24, pad = 12;
  const gridW = cols.reduce((s, c) => s + (c.kind === "gap" ? gapW : colW), 0);
  const W = leftW + gridW + pad * 2;
  const H = topH + rows.length * rowH + pad;
  const f = v => (+v.toFixed(1)).toString();

  const p = [];
  p.push(`<rect x="0.5" y="0.5" width="${W-1}" height="${H-1}" rx="8" fill="#121316" stroke="#282a30"/>`);
  p.push(`<text x="16" y="24" fill="#e0e0e0" font-size="13" font-weight="700">${esc(D.name)} — Instruction Pipeline</text>`);
  p.push(`<text x="16" y="40" fill="#64748b" font-size="10">${D.clockHz/1e6} MHz · 1 column = 1 clock (256 ticks) · EX (blue), ARM (yellow), OUT (green)</text>`);

  const xs = [];
  let x = leftW + pad;
  for (const col of cols) {
    const w = col.kind === "gap" ? gapW : colW;
    xs.push({ x, w, col });
    if (col.kind === "gap") {
      p.push(`<rect x="${x}" y="52" width="${w}" height="${H - 52 - pad}" fill="#101216"/>`);
      p.push(`<text x="${x + w/2}" y="70" fill="#475569" font-size="8.5" text-anchor="middle">···</text>`);
      p.push(`<text x="${x + w/2}" y="82" fill="#475569" font-size="8" text-anchor="middle">${col.count}c</text>`);
    } else {
      p.push(`<line x1="${x}" y1="52" x2="${x}" y2="${H - pad}" stroke="rgba(255,255,255,0.06)"/>`);
      p.push(`<text x="${x + w/2}" y="68" fill="#e0e0e0" font-size="9.5" font-weight="700" text-anchor="middle">c${col.clk}</text>`);
      p.push(`<text x="${x + w/2}" y="81" fill="#64748b" font-size="8" text-anchor="middle">${col.clk * 256}t</text>`);
    }
    x += w;
  }
  p.push(`<line x1="${pad}" y1="${topH}" x2="${W - pad}" y2="${topH}" stroke="#282a30"/>`);

  rows.forEach((r, ri) => {
    const y = topH + ri * rowH;
    const ins = D.listing[r.pc] || { code: `pc=${r.pc}` };
    p.push(`<line x1="${pad}" y1="${y + rowH}" x2="${W - pad}" y2="${y + rowH}" stroke="rgba(255,255,255,0.04)"/>`);
    p.push(`<text x="${pad + 18}" y="${y + 16}" fill="#475569" font-size="9.5" text-anchor="end">${r.idx}</text>`);
    p.push(`<text x="${pad + 28}" y="${y + 16}" fill="${ins.code.includes("@t") ? "#facc15" : "#e0e0e0"}" font-size="10">${esc(ins.code)}</text>`);
    p.push(`<text x="${leftW}" y="${y + 16}" fill="#64748b" font-size="9" text-anchor="end">${esc(r.note)}</text>`);

    const clkFire = (r.writeKind === "timed" && r.tTarget !== null) ? Math.floor(r.tTarget / 256) : null;
    const sub = (r.writeKind === "timed" && r.tTarget !== null) ? (r.tTarget - clkFire * 256) : 0;
    const clkArm = (clkFire !== null && r.clkExec !== null && clkFire - 1 > r.clkExec) ? (clkFire - 1) : null;

    for (const { x: cx, w: cw, col } of xs) {
      if (col.kind === "gap") {
        const qa = r.writeKind === "timed" && r.clkExec !== null && clkFire !== null && r.clkExec < col.from && (clkArm ?? clkFire) > col.to;
        const sa = r.clkStart < col.from && (r.clkExec === null || r.clkExec > col.to);
        if (qa) p.push(`<line x1="${cx}" y1="${y + 12}" x2="${cx + cw}" y2="${y + 12}" stroke="#a78bfa" stroke-width="2" stroke-dasharray="3 3" stroke-opacity="0.7"/>`);
        else if (sa) p.push(`<line x1="${cx}" y1="${y + 12}" x2="${cx + cw}" y2="${y + 12}" stroke="#f59e0b" stroke-width="2" stroke-dasharray="3 3" stroke-opacity="0.7"/>`);
        continue;
      }
      const c = col.clk;
      const bx = cx + 3, bw = cw - 6, by = y + 3, bh = rowH - 6;
      if (r.clkExec === null && c >= r.clkStart) {
        p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="#f59e0b" fill-opacity="0.16" stroke="#f59e0b" stroke-opacity="0.6"/>`);
        p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="#f59e0b" font-size="8.5" font-weight="700" text-anchor="middle">STALL</text>`);
      } else if (r.clkExec !== null && c >= r.clkStart && c < r.clkExec) {
        p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="#f59e0b" fill-opacity="0.16" stroke="#f59e0b" stroke-opacity="0.6"/>`);
        p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="#f59e0b" font-size="8.5" font-weight="700" text-anchor="middle">${esc(r.stall || "STALL")}</text>`);
      } else if (c === r.clkExec) {
        p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="#38bdf8" fill-opacity="0.22" stroke="#38bdf8"/>`);
        p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="#38bdf8" font-size="9" font-weight="700" text-anchor="middle">EX</text>`);
      } else if (r.writeKind === "timed" && clkFire !== null) {
        if (c === clkFire) {
          const bv = singleBitOf(r.pinMask, r.pinVal);
          const colr = r.late ? "#ef4444" : "#22c55e";
          p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="${colr}" fill-opacity="0.22" stroke="${colr}"/>`);
          p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="${colr}" font-size="8.5" font-weight="700" text-anchor="middle">${r.late ? "LATE" : "OUT " + bv}${sub ? "+" + sub : ""}</text>`);
        } else if (c === clkArm) {
          p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="#facc15" fill-opacity="0.18" stroke="#facc15"/>`);
          p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="#facc15" font-size="8.5" font-weight="700" text-anchor="middle">ARM</text>`);
        } else if (c > r.clkExec && c < (clkArm ?? clkFire)) {
          p.push(`<line x1="${cx}" y1="${y + 12}" x2="${cx + cw}" y2="${y + 12}" stroke="#a78bfa" stroke-width="2.5" stroke-opacity="0.55"/>`);
        }
      } else if (r.writeKind === "immediate" && r.clkExec !== null && c === r.clkExec + 1) {
        const bv = singleBitOf(r.pinMask, r.pinVal);
        p.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${bh}" rx="3" fill="#14b8a6" fill-opacity="0.18" stroke="#14b8a6"/>`);
        p.push(`<text x="${cx + cw/2}" y="${y + 15}" fill="#14b8a6" font-size="8.5" font-weight="700" text-anchor="middle">${r.latch ? "DIR " : "OUT "}${bv}</text>`);
      }
    }
  });

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" font-family="'SF Mono', Menlo, Consolas, monospace">\n` + p.join("\n") + `\n</svg>\n`;
  downloadSvg(svg, D.name.replace(/[^a-zA-Z0-9._-]+/g, "_") + "_pipeline.svg");
}

function downloadSvg(svgText, filename) {
  svgText = themeSvg(svgText);
  const blob = new Blob([svgText], { type: "image/svg+xml" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

// ============================================================================
// TIMELINE VIEW
// ============================================================================

const scrubber = document.getElementById("scrubber");
const scrubFill = scrubber.querySelector(".scrub-fill"), scrubThumb = scrubber.querySelector(".scrub-thumb");
function showScrub() {
  const pct = (D.totalClocks > 1 ? curClk / (D.totalClocks - 1) : 0) * 100 + "%";
  scrubFill.style.width = pct; scrubThumb.style.left = pct;
}
const clkAt = e => {
  const r = scrubber.getBoundingClientRect();
  return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * (D.totalClocks - 1);
};
// Pressed on the bar, the drag belongs to the whole window until the button is released:
// only the pointer's horizontal position counts, wherever it goes.
scrubber.addEventListener("pointerdown", e => {
  if (e.button !== 0) return;
  e.preventDefault();
  scrubber.classList.add("drag");
  document.body.style.cursor = "grabbing";
  document.body.style.userSelect = "none";
  setClock(clkAt(e));
});
window.addEventListener("pointermove", e => {
  if (!scrubber.classList.contains("drag")) return;
  if (!(e.buttons & 1)) { endScrub(); return; }        // released outside the window
  setClock(clkAt(e));
});
function endScrub() {
  scrubber.classList.remove("drag");
  document.body.style.cursor = document.body.style.userSelect = "";
}
for (const t of ["pointerup", "pointercancel", "blur"]) window.addEventListener(t, endScrub);

const codeEl = document.getElementById("code");
const codeRows = [];
for (const s of D.listing) {
  const row = document.createElement("div");
  row.className = "code-row";
  row.innerHTML = `<span class="pc">${s.pc}</span><span class="lbl">${esc(s.label)}</span><span class="ins">${esc(s.code)}${s.comment ? ' <span class="cmt">; ' + esc(s.comment) + '</span>' : ''}</span>`;
  row.addEventListener("click", () => {
    const after = D.clocks.find(r => r[0] > curClk && r[1] === s.pc);
    const first = D.clocks.find(r => r[1] === s.pc);
    const target = after || first;
    if (target) setClock(target[0]);
  });
  codeEl.appendChild(row);
  codeRows.push(row);
}

const STALL_TEXT = {
  "": "running",
  "PULL": "stalled: waiting for TX FIFO (pull block)",
  "PUSH": "stalled: RX FIFO full (push block)",
  "QUEUE": "stalled: timed-write queue full (4/4)",
  "RETRY": "stalled: waiting for slot / sample instant",
  "WAIT_EVENT": "stalled: waiting for input edge event",
  "WAIT_COND": "stalled: waiting for condition",
  "IRQ": "stalled: waiting for IRQ",
};

function updateSidebar() {
  const st = stateAt(curClk);
  const [_, pc, T, E, x, y, osr, isr, qLen, stall, late] = st;
  const nowTicks = curClk * 256;
  document.getElementById("clk-readout").textContent = `clk ${curClk} (${fmtNs(nowTicks)})`;

  const regs = [
    ["now", `${nowTicks} ticks`, "c-blue"],
    ["T (cursor)", T !== null ? `${T} ticks (${(T/256).toFixed(2)} clk)` : "—", "c-yellow"],
    ["X", `${x} (0x${x.toString(16)})`, ""],
    ["Y", `${y}`, ""],
    ["QUEUE", `${qLen} / 4`, "c-purple"],
    ["OSR / ISR", `0x${osr.toString(16).padStart(2,"0")} / 0x${isr.toString(16).padStart(2,"0")}`, ""],
  ];
  if (E !== null) regs.push(["E (event)", `${E} ticks`, "c-amber"]);
  if (late) regs.push(["LATE", "FLAG SET!", "c-red"]);

  document.getElementById("regs").innerHTML = regs.map(
    ([k, v, cls]) => `<div class="reg ${cls}"><span>${k}</span><b>${v}</b></div>`
  ).join("") + `<div id="stall-banner"></div>`;

  const sb = document.getElementById("stall-banner");
  sb.textContent = STALL_TEXT[stall] || ("stalled: " + stall);
  sb.style.color = stall ? "var(--amber)" : "var(--green)";
  codeRows.forEach((r, i) => r.classList.toggle("active", i === pc));
  const row = codeRows[pc];
  if (row) {                                   // keep the running line in sight
    const top = row.offsetTop - codeEl.offsetTop, h = codeEl.clientHeight;
    if (top < codeEl.scrollTop || top > codeEl.scrollTop + h - 20) codeEl.scrollTop = top - h / 3;
  }
}

const viewport = document.getElementById("viewport");
const canvas = document.getElementById("canvas");
const ctx = canvas.getContext("2d");
for (const prop of ["fillStyle", "strokeStyle"]) {
  const d = Object.getOwnPropertyDescriptor(CanvasRenderingContext2D.prototype, prop);
  Object.defineProperty(ctx, prop, { get() { return d.get.call(this); }, set(v) { d.set.call(this, tc(v)); } });
}
const LEFT = 104, RIGHT = 24, TOP = 54, PIN_H = 54, PIN_GAP = 26, Q_H = 54;
let hitTargets = [];

function layoutGeometry() {
  const W = viewport.clientWidth, H = viewport.clientHeight;
  const plotW = Math.max(W - LEFT - RIGHT, 100);
  const yPins = TOP + 34;
  const yQueue = yPins + D.pins.length * (PIN_H + PIN_GAP) + 12;
  const yAxis = yQueue + Q_H + 16;
  return { W, H, plotW, yPins, yQueue, yAxis };
}
viewport.style.height = (layoutGeometry().yAxis + 40) + "px";   // the plot's height; the code takes the rest
function xOf(t, plotW) { return LEFT + (t - viewT0) / (viewT1 - viewT0) * plotW; }
function tOf(x, plotW) { return viewT0 + (x - LEFT) / plotW * (viewT1 - viewT0); }

// Every change (scrubber, play, pan, zoom) asks for a frame; the drawing runs once per frame,
// so a fast drag never queues up redraws.
let framePending = 0, sidebarPending = false;
function drawTimeline() {
  if (!framePending) framePending = requestAnimationFrame(() => {
    framePending = 0;
    if (sidebarPending) { sidebarPending = false; updateSidebar(); }
    drawTimelineNow();
  });
}

function drawTimelineNow() {
  if (activeTab !== "tl") return;
  const dpr = window.devicePixelRatio || 1;
  const g = layoutGeometry();
  if (g.W < 10 || g.H < 10) return;
  if (canvas.width !== Math.round(g.W * dpr) || canvas.height !== Math.round(g.H * dpr)) {
    canvas.width = Math.round(g.W * dpr);
    canvas.height = Math.round(g.H * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#121316";
  ctx.fillRect(0, 0, g.W, g.H);

  const st = stateAt(curClk);
  const [_, pc, T, E, xVal, yVal, osr, isr, qLen, stall, late, qTargets] = st;
  const nowTicks = curClk * 256;
  hitTargets = [];

  const stepClk = chooseStep((viewT1 - viewT0) / 256, Math.max(5, Math.floor(g.plotW / 110)));
  const k0 = Math.ceil((viewT0 / 256) / stepClk);
  for (let k = k0; k * stepClk <= viewT1 / 256 + 1e-6; k++) {
    const c = k * stepClk, gx = xOf(c * 256, g.plotW);
    ctx.strokeStyle = "rgba(255,255,255,0.06)";
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(gx, TOP - 8); ctx.lineTo(gx, g.yAxis - 4); ctx.stroke();
    ctx.fillStyle = "#64748b"; ctx.textAlign = "center";
    ctx.font = "10px 'SF Mono', Menlo, Consolas, monospace";
    ctx.fillText((Number.isInteger(c) ? c : c.toFixed(1)) + " clk", gx, g.yAxis + 12);
    ctx.fillStyle = "#334155"; ctx.font = "9px 'SF Mono', Menlo, Consolas, monospace";
    ctx.fillText(fmtNs(c * 256), gx, g.yAxis + 24);
  }

  ctx.textAlign = "right";
  ctx.font = "bold 10px 'SF Mono', Menlo, Consolas, monospace";
  ctx.fillStyle = "#facc15"; ctx.fillText("CURSOR T", LEFT - 12, TOP + 10);
  ctx.font = "9px 'SF Mono', Menlo, Consolas, monospace";
  ctx.fillStyle = "#64748b"; ctx.fillText("scheduled @t", LEFT - 12, TOP + 22);

  for (const a of timedActs) {
    if (a.tTarget < viewT0 || a.tTarget > viewT1) continue;
    const ax = xOf(a.tTarget, g.plotW), col = a.late ? "#ef4444" : "#facc15";
    ctx.strokeStyle = col; ctx.globalAlpha = 0.25; ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(ax, TOP + 24); ctx.lineTo(ax, g.yAxis - 6); ctx.stroke();
    ctx.setLineDash([]); ctx.globalAlpha = 0.9; ctx.fillStyle = col;
    ctx.beginPath(); ctx.moveTo(ax - 4, TOP + 13); ctx.lineTo(ax + 4, TOP + 13); ctx.lineTo(ax, TOP + 21); ctx.closePath(); ctx.fill();
    ctx.globalAlpha = 1;
  }

  for (const qt of qTargets) {
    if (qt < viewT0 || qt > viewT1) continue;
    const qx = xOf(qt, g.plotW);
    ctx.strokeStyle = "#a78bfa"; ctx.lineWidth = 1.5; ctx.setLineDash([4, 3]);
    ctx.beginPath(); ctx.moveTo(qx, TOP + 24); ctx.lineTo(qx, g.yQueue + Q_H); ctx.stroke();
    ctx.setLineDash([]); ctx.fillStyle = "#a78bfa"; ctx.fillRect(qx - 3, TOP + 22, 6, 6);
  }

  D.pins.forEach((pin, idx) => {
    const py = g.yPins + idx * (PIN_H + PIN_GAP), hi = py + 8, lo = py + PIN_H - 6, mid = (hi + lo) / 2;
    ctx.textAlign = "right"; ctx.font = "bold 11px 'SF Mono', Menlo, Consolas, monospace";
    ctx.fillStyle = pin.color; ctx.fillText(pin.name, LEFT - 12, mid);
    ctx.font = "9px 'SF Mono', Menlo, Consolas, monospace"; ctx.fillStyle = "#64748b"; ctx.fillText("1 / 0", LEFT - 12, mid + 12);
    ctx.strokeStyle = "rgba(255,255,255,0.06)"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(LEFT, hi); ctx.lineTo(g.W - RIGHT, hi); ctx.moveTo(LEFT, lo); ctx.lineTo(g.W - RIGHT, lo); ctx.stroke();

    let lvl = pin.init, prevEdgeT = null;
    for (const [et, ev] of pin.edges) if (et <= viewT0) { lvl = ev; prevEdgeT = et; }
    const pts = [[xOf(viewT0, g.plotW), lvl ? hi : lo]];
    const visEdges = [];
    for (const [et, ev] of pin.edges) {
      if (et <= viewT0) continue;
      if (et > viewT1) break;
      const ex = xOf(et, g.plotW);
      pts.push([ex, lvl ? hi : lo], [ex, ev ? hi : lo]);
      visEdges.push([et, lvl, ev, prevEdgeT]);
      lvl = ev; prevEdgeT = et;
    }
    pts.push([xOf(viewT1, g.plotW), lvl ? hi : lo]);

    ctx.fillStyle = pin.color; ctx.globalAlpha = 0.11;
    ctx.beginPath(); ctx.moveTo(xOf(viewT0, g.plotW), lo);
    for (const [px, py2] of pts) ctx.lineTo(px, py2);
    ctx.lineTo(xOf(viewT1, g.plotW), lo); ctx.closePath(); ctx.fill(); ctx.globalAlpha = 1;
    ctx.strokeStyle = pin.color; ctx.lineWidth = 2;
    ctx.beginPath(); pts.forEach(([px, py2], i) => i ? ctx.lineTo(px, py2) : ctx.moveTo(px, py2)); ctx.stroke();

    let lastLblX = -1e9;
    for (const [et, oldV, newV, pT] of visEdges) {
      const ex = xOf(et, g.plotW), act = actionByTarget.get(et), isLate = act && act.late;
      hitTargets.push({ x: ex, y: mid, r: 10, pin, et, oldV, newV, prevT: pT, act });
      if (isLate) { ctx.fillStyle = "#ef4444"; ctx.beginPath(); ctx.arc(ex, mid, 4.5, 0, Math.PI * 2); ctx.fill(); }
      if (ex - lastLblX >= 52) {
        ctx.fillStyle = isLate ? "#ef4444" : "#64748b"; ctx.textAlign = "center";
        ctx.font = "9px 'SF Mono', Menlo, Consolas, monospace"; ctx.fillText(String(et), ex, lo + 14);
        lastLblX = ex;
      }
    }
  });

  const qHi = g.yQueue + 6, qLo = g.yQueue + Q_H - 4, qMid = (qHi + qLo) / 2;
  ctx.textAlign = "right"; ctx.font = "bold 10.5px 'SF Mono', Menlo, Consolas, monospace";
  ctx.fillStyle = "#a78bfa"; ctx.fillText("QUEUE", LEFT - 12, qMid);
  ctx.font = "9px 'SF Mono', Menlo, Consolas, monospace"; ctx.fillStyle = "#64748b"; ctx.fillText("0..4 entries", LEFT - 12, qMid + 12);
  for (const lv of [0, 2, 4]) {
    const gy = qLo - (lv / 4) * (qLo - qHi);
    ctx.strokeStyle = "rgba(255,255,255,0.06)"; ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(LEFT, gy); ctx.lineTo(g.W - RIGHT, gy); ctx.stroke();
  }
  const qPts = []; let lastQ = 0;
  for (const row of D.clocks) {
    const ct = row[0] * 256, ql = row[8];
    if (ct < viewT0) { lastQ = ql; continue; }
    if (!qPts.length) qPts.push([xOf(viewT0, g.plotW), qLo - (lastQ / 4) * (qLo - qHi)]);
    if (ct > viewT1) break;
    if (ql !== lastQ) { const cx = xOf(ct, g.plotW); qPts.push([cx, qLo - (lastQ / 4) * (qLo - qHi)], [cx, qLo - (ql / 4) * (qLo - qHi)]); lastQ = ql; }
  }
  if (!qPts.length) qPts.push([xOf(viewT0, g.plotW), qLo - (lastQ / 4) * (qLo - qHi)]);
  qPts.push([xOf(viewT1, g.plotW), qLo - (lastQ / 4) * (qLo - qHi)]);
  ctx.fillStyle = "#a78bfa"; ctx.globalAlpha = 0.16;
  ctx.beginPath(); ctx.moveTo(xOf(viewT0, g.plotW), qLo);
  for (const [px, py2] of qPts) ctx.lineTo(px, py2);
  ctx.lineTo(xOf(viewT1, g.plotW), qLo); ctx.closePath(); ctx.fill(); ctx.globalAlpha = 1;
  ctx.strokeStyle = "#a78bfa"; ctx.lineWidth = 1.6;
  ctx.beginPath(); qPts.forEach(([px, py2], i) => i ? ctx.lineTo(px, py2) : ctx.moveTo(px, py2)); ctx.stroke();

  if (nowTicks >= viewT0 && nowTicks <= viewT1) {
    const nx = xOf(nowTicks, g.plotW);
    ctx.strokeStyle = "#38bdf8"; ctx.lineWidth = 1.8;
    ctx.beginPath(); ctx.moveTo(nx, 24); ctx.lineTo(nx, g.yAxis - 4); ctx.stroke();
    ctx.fillStyle = "#38bdf8"; ctx.textAlign = "center"; ctx.font = "bold 10px 'SF Mono', Menlo, Consolas, monospace";
    ctx.fillText("now", nx, 18);
  }
  if (T !== null && T >= viewT0 && T <= viewT1) {
    const tx = xOf(T, g.plotW);
    ctx.fillStyle = "#facc15";
    ctx.beginPath(); ctx.moveTo(tx - 6, 26); ctx.lineTo(tx + 6, 26); ctx.lineTo(tx, 36); ctx.closePath(); ctx.fill();
    ctx.textAlign = "center"; ctx.font = "bold 10.5px 'SF Mono', Menlo, Consolas, monospace";
    ctx.fillText("T", tx, 20);
  }
}

function setClock(c) {
  curClk = Math.max(0, Math.min(D.totalClocks - 1, Math.round(c)));
  showScrub();
  const now = curClk * 256, span = viewT1 - viewT0, edge = span * 0.05;   // the view follows the cursor
  if (!scrubbing && now > viewT1 - edge) { viewT1 = now + edge; viewT0 = viewT1 - span; }
  if (!scrubbing && now < viewT0 + edge) { viewT0 = Math.max(minT, now - edge); viewT1 = viewT0 + span; }
  sidebarPending = true;
  drawTimeline();
}

function togglePlay() {
  playing = !playing;
  document.getElementById("btn-play").textContent = playing ? "⏸ Pause" : "▶ Play";
  if (playing) {
    const step = () => {
      if (!playing) return;
      if (curClk >= D.totalClocks - 1) { togglePlay(); return; }
      setClock(curClk + Math.max(1, Math.floor((viewT1 - viewT0) / 256 / 240)));
      rafId = requestAnimationFrame(step);
    };
    rafId = requestAnimationFrame(step);
  } else if (rafId) cancelAnimationFrame(rafId);
}

function zoomAt(factor, centerT) {
  const span = (viewT1 - viewT0) * factor;
  const clamped = Math.max(256 * 8, Math.min((maxT - minT) * 2, span));
  const frac = (centerT - viewT0) / (viewT1 - viewT0);
  viewT0 = centerT - frac * clamped; viewT1 = viewT0 + clamped;
  drawTimeline();
}

// On the plot: grab the blue "now" line to move the cursor, drag anywhere else to pan,
// click to put the cursor there.
let dragging = false, dragX0 = 0, dragT0 = 0, dragT1 = 0, moved = false, scrubbing = false;
function nearNow(mx) {
  return Math.abs(mx - xOf(curClk * 256, layoutGeometry().plotW)) <= 8;
}
viewport.addEventListener("mousedown", e => {
  e.preventDefault();                                    // no text selection while dragging
  const mx = e.clientX - viewport.getBoundingClientRect().left;
  if (nearNow(mx)) { scrubbing = true; return; }
  dragging = true; moved = false; dragX0 = e.clientX; dragT0 = viewT0; dragT1 = viewT1;
});
window.addEventListener("mousemove", e => {
  if (activeTab !== "tl") return;
  const rect = viewport.getBoundingClientRect();
  const mx = e.clientX - rect.left, my = e.clientY - rect.top;
  if (scrubbing) {
    const g = layoutGeometry();
    setClock(tOf(Math.max(LEFT, Math.min(g.W - RIGHT, mx)), g.plotW) / 256);
    hideTip();
    return;
  }
  const cur = !dragging && my >= 0 && my <= rect.height && mx >= 0 && mx <= rect.width && nearNow(mx) ? "ew-resize" : "";
  if (viewport.style.cursor !== cur) viewport.style.cursor = cur;
  if (dragging) {
    const dx = e.clientX - dragX0;
    if (Math.abs(dx) > 3) moved = true;
    const g = layoutGeometry();
    const dt = -dx / g.plotW * (dragT1 - dragT0);
    viewT0 = dragT0 + dt; viewT1 = dragT1 + dt;
    drawTimeline();
    return;
  }
  if (mx < 0 || my < 0 || mx > rect.width || my > rect.height) { hideTip(); return; }
  let best = null, bestD = 14;
  for (const h of hitTargets) { const d = Math.hypot(h.x - mx, h.y - my); if (d < bestD) { best = h; bestD = d; } }
  if (best) {
    const { pin, et, oldV, newV, prevT, act } = best;
    const lines = [
      `<b style="color:${tc(pin.color)}">${esc(pin.name)}: ${oldV} → ${newV}</b>`,
      `instant: <b>${et} ticks</b> (${(et/256).toFixed(3)} clk · ${fmtNs(et)})`,
    ];
    if (prevT !== null) lines.push(`Δ prev: <b>+${et - prevT} ticks</b> (${((et-prevT)/256).toFixed(3)} clk · ${fmtNs(et-prevT)})`);
    if (act) {
      const s = D.listing[act.pc];
      const tag = act.kind === "timed" ? (act.late ? `<b style="color:#ef4444">LATE</b>` : `<b style="color:#22c55e">ON TIME</b>`) : `<b style="color:#38bdf8">IMMEDIATE</b>`;
      lines.push(`source: <code>${esc(s ? s.code : "pc=" + act.pc)}</code> (line ${s ? s.line : "?"})`);
      lines.push(`issued: clk ${act.clkIssued} · lead ${(act.lead/256).toFixed(2)} clk · ${tag}`);
    }
    showTip(e, lines.join("<br>"));
  } else hideTip();
});
window.addEventListener("mouseup", e => {
  if (dragging && !moved && activeTab === "tl") {
    const rect = viewport.getBoundingClientRect(), mx = e.clientX - rect.left, g = layoutGeometry();
    if (mx >= LEFT && mx <= g.W - RIGHT) setClock(tOf(mx, g.plotW) / 256);
  }
  dragging = false; scrubbing = false;
});
viewport.addEventListener("wheel", e => {
  e.preventDefault();
  const rect = viewport.getBoundingClientRect(), g = layoutGeometry();
  zoomAt(e.deltaY > 0 ? 1.25 : 0.8, tOf(e.clientX - rect.left, g.plotW));
}, { passive: false });

function exportTimelineSvg() {
  const W = 800, LEFT_S = 108, RIGHT_S = 24, plotW = W - LEFT_S - RIGHT_S;
  const HDR = 46, CUR_H = 48, P_H = 52, P_GAP = 28, AXIS_H = 34;
  const yPins = HDR + CUR_H;
  const yAx = yPins + D.pins.length * P_H + Math.max(0, D.pins.length - 1) * P_GAP + 24;
  const H = yAx + AXIS_H;
  const sx = t => LEFT_S + (t - viewT0) / (viewT1 - viewT0) * plotW;
  const f = v => (+v.toFixed(2)).toString();

  const p = [];
  p.push(`<rect x="0.5" y="0.5" width="${W-1}" height="${H-1}" rx="8" fill="#121316" stroke="#282a30"/>`);
  p.push(`<text x="18" y="24" fill="#e0e0e0" font-size="12.5" font-weight="700">${esc(D.name)}</text>`);
  p.push(`<text x="18" y="39" fill="#64748b" font-size="10">${D.clockHz/1e6} MHz · ${timedActs.length} timed writes · ${D.lateCount} late</text>`);
  p.push(`<line x1="14" y1="${HDR+1}" x2="${W-14}" y2="${HDR+1}" stroke="#282a30"/>`);

  const stepClk = chooseStep((viewT1 - viewT0) / 256, 7);
  for (let k = Math.ceil((viewT0 / 256) / stepClk); k * stepClk <= viewT1 / 256 + 1e-6; k++) {
    const c = k * stepClk, gx = sx(c * 256);
    const anc = gx - LEFT_S < 18 ? "start" : ((W - RIGHT_S) - gx < 18 ? "end" : "middle");
    p.push(`<line x1="${f(gx)}" y1="${yPins-10}" x2="${f(gx)}" y2="${yAx-4}" stroke="rgba(255,255,255,0.06)"/>`);
    p.push(`<text x="${f(gx)}" y="${yAx+10}" fill="#64748b" font-size="9.5" text-anchor="${anc}">${c} clk</text>`);
    p.push(`<text x="${f(gx)}" y="${yAx+22}" fill="#334155" font-size="8.5" text-anchor="${anc}">${esc(fmtNs(c*256))}</text>`);
  }
  p.push(`<text x="${LEFT_S-14}" y="${yAx+10}" fill="#64748b" font-size="9.5" font-weight="700" text-anchor="end">TIME</text>`);
  p.push(`<text x="${LEFT_S-12}" y="${HDR+34}" fill="#facc15" font-size="10" font-weight="700" text-anchor="end">CURSOR T</text>`);
  for (const a of timedActs) {
    if (a.tTarget < viewT0 || a.tTarget > viewT1) continue;
    const tx = sx(a.tTarget), col = a.late ? "#ef4444" : "#facc15";
    p.push(`<line x1="${f(tx)}" y1="${HDR+46}" x2="${f(tx)}" y2="${yAx-6}" stroke="${col}" stroke-dasharray="3 3" stroke-opacity="0.42"/>`);
    p.push(`<polygon points="${f(tx-5)},${HDR+35.5} ${f(tx+5)},${HDR+35.5} ${f(tx)},${HDR+44}" fill="${col}"/>`);
  }
  D.pins.forEach((pin, idx) => {
    const py = yPins + idx * (P_H + P_GAP), hi = py + 8, lo = py + P_H - 6, mid = (hi + lo) / 2;
    p.push(`<text x="${LEFT_S-12}" y="${f(mid)}" fill="${pin.color}" font-size="10.5" font-weight="700" text-anchor="end">${esc(pin.name)}</text>`);
    p.push(`<line x1="${LEFT_S}" y1="${f(lo)}" x2="${W-RIGHT_S}" y2="${f(lo)}" stroke="rgba(255,255,255,0.06)"/>`);
    let lvl = pin.init;
    for (const [et, ev] of pin.edges) if (et <= viewT0) lvl = ev;
    const pts = [[sx(viewT0), lvl ? hi : lo]];
    let lastLx = -1e9;
    for (const [et, ev] of pin.edges) {
      if (et <= viewT0) continue;
      if (et > viewT1) break;
      const ex = sx(et);
      pts.push([ex, lvl ? hi : lo], [ex, ev ? hi : lo]);
      lvl = ev;
      if (ex - lastLx >= 48) {
        p.push(`<text x="${f(ex)}" y="${f(lo+14)}" fill="#64748b" font-size="8.5" text-anchor="middle">${et}</text>`);
        lastLx = ex;
      }
    }
    pts.push([sx(viewT1), lvl ? hi : lo]);
    const poly = [[sx(viewT0), lo], ...pts, [sx(viewT1), lo]].map(([a,b]) => `${f(a)},${f(b)}`).join(" ");
    const d = pts.map(([a,b],i) => `${i?"L":"M"}${f(a)},${f(b)}`).join(" ");
    p.push(`<polygon points="${poly}" fill="${pin.color}" fill-opacity="0.11"/>`);
    p.push(`<path d="${d}" fill="none" stroke="${pin.color}" stroke-width="2"/>`);
  });

  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" font-family="'SF Mono', Menlo, Consolas, monospace">\n` + p.join("\n") + `\n</svg>\n`;
  downloadSvg(svg, D.name.replace(/[^a-zA-Z0-9._-]+/g, "_") + "_timeline.svg");
}

// Tabs & bindings
function switchTab(tab) {
  activeTab = tab;
  document.getElementById("tab-pipe").classList.toggle("active", tab === "pipe");
  document.getElementById("tab-tl").classList.toggle("active", tab === "tl");
  document.getElementById("view-pipe").classList.toggle("active", tab === "pipe");
  document.getElementById("view-tl").classList.toggle("active", tab === "tl");
  document.getElementById("pipe-actions").style.display = tab === "pipe" ? "flex" : "none";
  document.getElementById("tl-actions").style.display = tab === "tl" ? "flex" : "none";
  hideTip();
  if (tab === "tl") { sidebarPending = true; drawTimeline(); }
}

document.getElementById("tab-pipe").onclick = () => switchTab("pipe");
document.getElementById("tab-tl").onclick = () => switchTab("tl");
// One view only: "timeline" (embedded in the web editor, which shows the program's name and
// facts itself) or "pipeline" (the web's Pipeline page); "both" keeps the two tabs.
if (D.view === "timeline") {
  switchTab("tl");
  const ctl = document.getElementById("controls");
  ctl.append(document.getElementById("tl-actions"), document.getElementById("btn-export"));
  document.querySelector("header").style.display = "none";
} else if (D.view === "pipeline") {
  document.querySelector(".tabs").style.display = "none";
  document.querySelector(".pipe-legend .hint").textContent = "hover for ticks · click a clock or a row to mark it";
} else if (location.hash === "#timeline") switchTab("tl");
// The page that embeds this one sets its theme.
window.tsTheme = light => { lightTheme = light; applyTheme(); renderPipeline(); drawTimeline(); };
document.getElementById("btn-export").onclick = () => activeTab === "pipe" ? exportPipelineSvg() : exportTimelineSvg();

document.getElementById("btn-start").onclick = () => setClock(0);
document.getElementById("btn-end").onclick = () => setClock(D.totalClocks - 1);
document.getElementById("btn-back").onclick = () => setClock(curClk - 1);
document.getElementById("btn-fwd").onclick = () => setClock(curClk + 1);
document.getElementById("btn-play").onclick = togglePlay;
document.getElementById("btn-zoom-in").onclick = () => zoomAt(0.65, (viewT0 + viewT1) / 2);
document.getElementById("btn-zoom-out").onclick = () => zoomAt(1.5, (viewT0 + viewT1) / 2);
document.getElementById("btn-fit").onclick = () => { viewT0 = minT; viewT1 = maxT; drawTimeline(); };
document.getElementById("btn-next-edge").onclick = () => { const n = D.actions.find(a => a.clkIssued > curClk); if (n) setClock(n.clkIssued); };
document.getElementById("btn-prev-edge").onclick = () => { const p = [...D.actions].reverse().find(a => a.clkIssued < curClk); if (p) setClock(p.clkIssued); };

window.addEventListener("keydown", e => {
  if (e.target.tagName === "INPUT") return;
  if (activeTab !== "tl") return;
  if (e.key === "ArrowRight") setClock(curClk + (e.shiftKey ? 10 : 1));
  else if (e.key === "ArrowLeft") setClock(curClk - (e.shiftKey ? 10 : 1));
  else if (e.key === " ") { e.preventDefault(); togglePlay(); }
  else if (e.key === "+" || e.key === "=") zoomAt(0.7, (viewT0 + viewT1) / 2);
  else if (e.key === "-") zoomAt(1.4, (viewT0 + viewT1) / 2);
  else if (e.key === "0") { viewT0 = minT; viewT1 = maxT; drawTimeline(); }
  else if (e.key === "n") document.getElementById("btn-next-edge").click();
  else if (e.key === "p") document.getElementById("btn-prev-edge").click();
});
window.addEventListener("resize", drawTimeline);

document.getElementById("btn-theme").onclick = () => {
  lightTheme = !lightTheme;
  localStorage.setItem("ts-theme", lightTheme ? "light" : "dark");
  applyTheme();
  renderPipeline();
  drawTimeline();
};

renderPipeline();
setClock(0);
</script>
</body>
</html>
"""


def render_html(trace: TraceData, title: str | None = None, back: str | None = None,
                view: str = "both") -> str:
    """Render a self-contained interactive HTML debugger (Pipeline + Timeline + Export SVG).
    back: a link to show as "← Editor" (the web editor), or None.
    view: "both" (two tabs), "timeline" (no header: the web editor embeds it) or "pipeline"."""
    payload = {
        "name": title or trace.source_path,
        "back": back,
        "view": view,
        "clockHz": trace.clock_hz,
        "txWords": trace.tx_words,
        "rxWords": trace.rx_words,
        "totalClocks": trace.total_clocks,
        "finalT": trace.final_T,
        "lateCount": trace.late_count,
        "unit": trace.unit,
        "listing": [
            {"pc": s.pc, "line": s.line_num, "label": s.label, "code": s.code, "comment": s.comment}
            for s in trace.listing
        ],
        "pins": [
            {
                "id": p,
                "name": trace.pin_names.get(p, f"PIN {p}"),
                "color": PIN_COLORS[i % len(PIN_COLORS)],
                "init": trace.init_levels.get(p, 0),
                "edges": trace.pin_edges.get(p, []),
            }
            for i, p in enumerate(trace.pins)
        ],
        "actions": [
            {
                "kind": a.kind,
                "tTarget": a.t_target,
                "tIssued": a.t_issued,
                "clkIssued": a.clk_issued,
                "pc": a.pc,
                "latch": a.latch,
                "mask": a.mask,
                "val": a.val,
                "late": a.late,
                "lead": a.lead_ticks,
            }
            for a in trace.actions
        ],
        "samples": [
            {
                "tSample": s.t_sample,
                "clk": s.clk_taken,
                "pc": s.pc,
                "inBase": s.in_base,
                "count": s.count,
                "val": s.val,
                "late": s.late,
            }
            for s in trace.samples
        ],
        "execRows": [
            {
                "idx": r.idx,
                "pc": r.pc,
                "clkStart": r.clk_start,
                "clkExec": r.clk_exec,
                "stall": r.stall_reason,
                "note": r.note,
                "writeKind": r.write_kind,
                "tTarget": r.t_target,
                "pinMask": r.pin_mask,
                "pinVal": r.pin_val,
                "latch": r.latch,
                "late": r.late,
                "lead": r.lead_ticks,
                "sampleTick": r.sample_tick,
                "sampleVal": r.sample_val,
            }
            for r in trace.exec_rows
        ],
        "clocks": compress_clocks_for_html(trace.clocks),
    }
    data_json = json.dumps(payload, separators=(",", ":"))
    page_title = escape(f"Ticksplitter Pipeline & Timeline — {payload['name']}")
    return HTML_TEMPLATE.replace("__PAGE_TITLE__", page_title).replace("__DATA_JSON__", data_json)


# ------------------------------------------------------------------------------ CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Run a Ticksplitter .asm program and generate a timeline (SVG and/or interactive HTML)."
    )
    ap.add_argument("program", type=Path, help="Path to the .asm program")
    ap.add_argument("--tx", default="", help="Words to push into TX FIFO (comma/space separated, e.g. 0x55 or 0x55,0xA3)")
    ap.add_argument("--edges", default="", help="Edges played on input pins: 'instant pin level' (ticks), ';'-separated, or @file with one per line")
    ap.add_argument("--tx-delay", type=int, default=0, help="Clocks to wait before pushing --tx words")
    ap.add_argument("--cycles", type=int, default=None, help="Clocks to simulate (default: auto-stop after activity)")
    ap.add_argument("--pins", default="", help="Comma-separated pin numbers to display (default: auto-detect)")
    ap.add_argument("--pin-names", default="", help="Custom labels like '0=TX,3=RX'")
    ap.add_argument("--pullups", type=lambda s: int(s, 0), default=0, help="Pin pull-up bitmask (e.g. 0x3)")
    ap.add_argument("--set", dest="overrides", action="append", help="Override config register, e.g. --set x=820")
    ap.add_argument("--t0", type=float, default=None, help="SVG window start in clocks")
    ap.add_argument("--t1", type=float, default=None, help="SVG window end in clocks")
    ap.add_argument("--width", type=int, default=800, help="SVG width in pixels (default: 800)")
    ap.add_argument("--title", default=None, help="Custom diagram title")
    ap.add_argument("--queue", action="store_true", help="Include hardware queue depth track in SVG")
    ap.add_argument("--svg", type=Path, default=None, help="Write static SVG to this path")
    ap.add_argument("--html", type=Path, default=None, help="Write interactive HTML debugger to this path")
    args = ap.parse_args(argv)

    if not args.svg and not args.html:
        args.html = Path(args.program.stem + "_timeline.html")

    explicit_pins = [int(p.strip()) for p in args.pins.split(",") if p.strip()] or None
    trace = capture_trace(
        src_path=args.program,
        tx_words=parse_words(args.tx),
        cycles=args.cycles,
        pullups=args.pullups,
        overrides=parse_overrides(args.overrides),
        explicit_pins=explicit_pins,
        pin_names=parse_pin_names(args.pin_names),
        tx_delay=args.tx_delay,
        edges=parse_edges(args.edges),
    )

    if args.svg:
        args.svg.parent.mkdir(parents=True, exist_ok=True)
        args.svg.write_text(render_svg(
            trace,
            width=args.width,
            t0_clk=args.t0,
            t1_clk=args.t1,
            title=args.title,
            show_queue=args.queue,
        ))
        print(f"Wrote SVG:  {args.svg}")

    if args.html:
        args.html.parent.mkdir(parents=True, exist_ok=True)
        args.html.write_text(render_html(trace, title=args.title))
        print(f"Wrote HTML: {args.html}")

    print(
        f"Trace: {trace.source_path} · {trace.total_clocks} clocks · "
        f"{len(trace.actions)} writes ({sum(1 for a in trace.actions if a.kind == 'timed')} timed) · "
        f"{trace.late_count} late · {len(trace.rx_words)} words received"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
