#!/usr/bin/env python3
"""timeline.py - Timeline visualizer and debugger for any Ticksplitter .asm program.

Runs a program on the cycle-accurate Python model (Bench + StateMachine), records every pin edge
to the exact tick together with the internal SM state (PC, T, now, X, Y, timed-write queue,
stalls, late flags, input samples), and exports:

  - a clean static SVG (--svg) ready for READMEs, docs, and blog posts
  - a self-contained zoomable viewer (--html): the program on the left, each instruction's clocks
    on its row, the timed-write queue and the pins below; from the whole run down to the ticks of
    one clock (web/pipeline.html with the run inside, drawn by scripts/runchart.py's data).

Examples:
    python3 scripts/timeline.py programs/uart/uart_tx.asm --tx 0x55 \\
        --svg uart_tx.svg --html uart_tx.html

    python3 scripts/timeline.py programs/ws2812/ws2812.asm --tx 0xAA,0x55 \\
        --html /tmp/ws2812.html

    # a receiver: edges played on its input pin, 'instant pin level' in ticks (or --edges @file)
    python3 scripts/timeline.py programs/skew/skew.asm \\
        --edges "5157 5 1; 5257 4 1; 15560 5 0; 15666 4 0" --html /tmp/skew.html

The same viewer, with an editor in front, runs in the browser: web/, on
https://theotacconi.github.io/ticksplitter/.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from html import escape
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
BG, PANEL, BORDER = "#141210", "#1a1714", "#2e2821"
TEXT, MUTED, DIM, RAIL = "#e6e1d6", "#9a9388", "#4a4036", "rgba(255,255,255,0.06)"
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

def render_html(trace: TraceData, back: str = "https://theotacconi.github.io/ticksplitter/") -> str:
    """The zoomable viewer (web/pipeline.html) with this run inside: one file, no Python needed."""
    import runchart
    return runchart.page(trace, back=back)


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
    ap.add_argument("--html", type=Path, default=None, help="Write the zoomable viewer (one HTML file) to this path")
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
        args.html.write_text(render_html(trace))
        print(f"Wrote HTML: {args.html}")

    print(
        f"Trace: {trace.source_path} · {trace.total_clocks} clocks · "
        f"{len(trace.actions)} writes ({sum(1 for a in trace.actions if a.kind == 'timed')} timed) · "
        f"{trace.late_count} late · {len(trace.rx_words)} words received"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
