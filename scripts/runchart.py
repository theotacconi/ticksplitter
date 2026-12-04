"""runchart.py - a program's run as data for the debugger (web/pipeline.html): the program's lines,
every instruction's clocks (one row per instruction, no unrolling), the timed writes with their
place in the 4-entry queue, the queue's length, the pins' edges at their tick, the registers in
every clock and the quiet stretches the page may fold.

    data(trace) -> dict          # what web/sim_web.py hands the page in the browser
    page(trace) -> str           # the page with the run inside (scripts/timeline.py --html)
"""
from __future__ import annotations

STALLS = ["", "PULL", "PUSH", "QUEUE", "RETRY", "WAIT_EVENT", "WAIT_COND", "IRQ"]
FOLD_MIN = 8                       # a quiet stretch this long or longer can be folded


def data(tr) -> dict:
    """A run for web/pipeline.html, the zoomable viewer: the program's lines, every instruction's
    clocks (no unrolling: one row per instruction), the timed writes with their place in the
    queue, the queue's length, the pins' edges, the state in every clock, the quiet stretches."""
    writes = [r for r in tr.exec_rows if r.write_kind == "timed" and r.clk_exec is not None]
    inq: dict[int, list[int]] = {}
    for c in tr.clocks:
        for t in c[11] or ():
            inq.setdefault(t, []).append(c[0])
    end = tr.total_clocks
    for p in tr.pins:
        for t, _ in tr.pin_edges.get(p, []):
            end = max(end, t // 256 + 2)
    in_pins = {p for p in tr.pins if not any(r.pin_mask >> p & 1 for r in tr.exec_rows if r.write_kind)}

    ws, free = [], [0] * 4
    for r in writes:
        cl = inq.get(r.t_target, [])
        a, b = (min(cl), max(cl)) if cl else (r.clk_exec + 1, r.clk_exec)
        lane = next((k for k in range(4) if free[k] <= a), 0)
        free[lane] = b + 1
        pins = [p for p in tr.pins if r.pin_mask >> p & 1] if r.latch == 0 else []
        ws.append([r.pc, r.clk_exec, r.t_target, pins[0] if pins else -1, a, b, lane])
    windex = {id(r): i for i, r in enumerate(writes)}
    # pc, first clock, the clock it runs (-1: still waiting), why it waits, its timed write (-1),
    # an untimed write's instant (-1), an @t sample's instant (-1), late
    ex = [[r.pc, r.clk_start, -1 if r.clk_exec is None else r.clk_exec,
           STALLS.index(r.stall_reason) if r.stall_reason in STALLS else 0, windex.get(id(r), -1),
           r.t_target if r.write_kind == "immediate" and r.t_target is not None else -1,
           r.sample_tick if r.sample_tick is not None else -1, int(bool(r.late))]
          for r in tr.exec_rows]

    queue, prev = [], None                  # [clock, length] where the length changes
    for c in tr.clocks:
        n = len(c[11] or ())
        if n != prev:
            queue.append([c[0], n])
            prev = n
    busy = {0}
    for r in tr.exec_rows:
        busy.add(r.clk_start)
        if r.clk_exec is not None:
            busy.add(r.clk_exec)
    busy |= {c for c, _ in queue}
    for p in tr.pins:
        busy |= {t // 256 for t, _ in tr.pin_edges.get(p, [])}
    busy |= {r.t_target // 256 for r in writes} | {s.t_sample // 256 for s in tr.samples}
    shown = sorted({c + d for c in busy for d in range(-2, 3) if 0 <= c + d < end} | {end - 1})
    folds = [[a + 1, b - 1] for a, b in zip(shown, shown[1:]) if b - a - 1 >= FOLD_MIN]

    return {
        "name": tr.name, "clock_hz": tr.clock_hz, "clocks": tr.total_clocks, "end": end,
        "late": tr.late_count, "rx": [f"0x{w:04x}" for w in tr.rx_words], "errors": tr.errors,
        "lines": [[sl.pc, sl.label, sl.code] for sl in tr.listing],
        "ex": ex, "writes": ws, "queue": queue, "folds": folds, "stalls": STALLS,
        "pins": [{"pin": p, "name": tr.pin_names.get(p, f"pin {p}").replace("PIN ", "pin "),
                  "input": p in in_pins, "init": tr.init_levels.get(p, 0),
                  "edges": tr.pin_edges.get(p, [])} for p in tr.pins],
        "samples": [[s.t_sample, s.in_base] for s in tr.samples],
        "T": [c[2] for c in tr.clocks], "E": [c[3] for c in tr.clocks],
        "X": [c[4] for c in tr.clocks], "Y": [c[5] for c in tr.clocks],
    }


def page(tr, back: str = "https://theotacconi.github.io/ticksplitter/") -> str:
    """web/pipeline.html with the run inside: a page that opens anywhere, with no Python."""
    import json
    from pathlib import Path
    template = (Path(__file__).resolve().parents[1] / "web" / "pipeline.html").read_text()
    d = data(tr)
    d["back"] = back
    blob = json.dumps(d, separators=(",", ":")).replace("</", "<\\/")
    return template.replace("<body>", f'<body>\n<script id="ts-data" type="application/json">{blob}</script>', 1)
