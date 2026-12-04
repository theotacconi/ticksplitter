"""runchart.py - a program's run as one still chart: instructions in their clocks, the timed-write
queue in its 4 places, the pins at their ticks.

Programs spend most clocks waiting, so the chart has one column for each clock where something
happens (an instruction runs or starts waiting, the queue changes, a pin changes, a sample is
taken) and the clocks around it, and folds each stretch where nothing changes into one hatched
column that says how many clocks it holds. Each timed write is numbered and coloured: its cell in
the clock its instruction runs, its bar from the clock it enters the queue to the clock it leaves,
its instant (a diamond) on its pin, and how many ticks into its clock that instant falls.

    chart(trace) -> {"svg": str, "cols": [...], "rows": [...], "truncated": bool}

`cols` gives each column's first and last clock, its x and width, and the state there (pc, T, X,
Y, queue length, why the SM waits) for a page to show under the pointer; `rows` the pc of each
instruction row. Used by web/ (the simulator's home page) and docs/run_page.py.
"""
from __future__ import annotations

from html import escape

COLOURS = ["#e8590c", "#1c7ed6", "#2f9e44", "#ae3ec9", "#f08c00", "#0c8599", "#d6336c",
           "#5f3dc4", "#74b816", "#c92a2a"]
WAITS = {"PULL": "waits for a word from the host (TX FIFO empty)",
         "PUSH": "waits: the RX FIFO is full",
         "QUEUE": "waits: the timed-write queue is full",
         "RETRY": "waits for its instant",
         "WAIT_EVENT": "waits for an input edge",
         "WAIT_COND": "waits for its condition",
         "IRQ": "waits for the IRQ flag to clear"}

CW, GAP, ROW = 13, 44, 18          # px a clock, px a folded stretch, px a row
PAD = 1                            # clocks shown on each side of one where something happens

# The chart carries its own style, so any page can show it; a page may set the variables.
STYLE = """
.rc text { font: 11px var(--mono, ui-monospace, 'SF Mono', Menlo, Consolas, monospace); fill: var(--text, #e6e1d6); }
.rc .num { fill: var(--muted, #9a9388); font-size: 10px; }
.rc .full { fill: var(--red, #ef4444); font-size: 10px; font-weight: 700; }
.rc .head { fill: var(--muted, #9a9388); font-size: 10px; letter-spacing: .08em; }
.rc .lab { fill: var(--muted, #9a9388); }
.rc .col { fill: var(--col, rgba(255, 210, 140, .035)); }
.rc .hatch { stroke: var(--border, #2e2821); stroke-width: 2; }
.rc .run { fill: var(--blue, #38bdf8); }
.rc .wait { fill: var(--amber, #f59e0b); opacity: .42; }
.rc .wn { fill: #fff; font-size: 10px; font-weight: 700; }
.rc .tick { font-size: 10px; font-weight: 700; }
.rc .pin { fill: none; stroke: var(--green, #22c55e); stroke-width: 2; stroke-linejoin: round; }
.rc .pin.in { stroke: var(--muted, #9a9388); }
.rc .smp { fill: var(--text, #e6e1d6); }
.rc .cur { fill: var(--link, #ffb000); opacity: .16; }
.rc .currow { fill: var(--link, #ffb000); opacity: .09; }
.rc .w { transition: opacity .1s; }
.rc.dim .w:not(.on) { opacity: .18; }
"""


def f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def _rect_path(rects) -> str:
    return " ".join(f"M{f(x)},{f(y)}h{f(w)}v{f(h)}h{f(-w)}z" for x, y, w, h in rects)


def chart(tr, max_cols: int = 360) -> dict:
    states = {c[0]: c for c in tr.clocks}
    writes = [r for r in tr.exec_rows if r.write_kind == "timed" and r.clk_exec is not None]
    inq = {}
    for c in tr.clocks:
        for t in c[11] or ():
            inq.setdefault(t, []).append(c[0])
    queue = {c[0]: tuple(c[11] or ()) for c in tr.clocks}

    end = tr.total_clocks
    for p in tr.pins:
        for t, _ in tr.pin_edges.get(p, []):
            end = max(end, t // 256 + 2)
    busy = {0}
    for r in tr.exec_rows:
        busy.add(r.clk_start)
        if r.clk_exec is not None:
            busy.add(r.clk_exec)
    busy |= {c for c in range(1, end) if queue.get(c, ()) != queue.get(c - 1, ())}
    for p in tr.pins:
        busy |= {t // 256 for t, _ in tr.pin_edges.get(p, [])}
    busy |= {r.t_target // 256 for r in writes}
    busy |= {s.t_sample // 256 for s in tr.samples}
    shown = {c + d for c in busy for d in range(-PAD, PAD + 1) if 0 <= c + d < end}

    # the columns: (first, last) clock; one clock, or a folded stretch
    cols, c, truncated = [], 0, False
    n_shown = 0
    while c < end:
        if c in shown or c + 1 >= end or c + 1 in shown:
            cols.append((c, c))
            n_shown += 1
            c += 1
        else:
            e = c
            while e + 1 < end and e + 1 not in shown:
                e += 1
            cols.append((c, e))
            c = e + 1
        if n_shown >= max_cols:
            truncated = c < end
            break
    last = cols[-1][1] + 1                    # clocks drawn: 0 .. last - 1

    # the instruction rows, in program order, labelled with their source line
    lines = {sl.pc: sl for sl in tr.listing}
    pcs = sorted({r.pc for r in tr.exec_rows if r.clk_start < last})
    label = {pc: (lines[pc].code if pc in lines else f"pc {pc}") for pc in pcs}
    lw = max([len(v) for v in label.values()] + [len(tr.pin_names.get(p, "")) for p in tr.pins] + [18])
    left = min(320, 22 + int(min(lw, 40) * 6.7))
    width_labels = left

    xs, px = [], left
    for a, b in cols:
        xs.append(px)
        px += CW if a == b else GAP
    width = px + 16
    where = {}
    for (a, b), x0 in zip(cols, xs):
        for k in range(a, b + 1):
            where[k] = (x0, CW if a == b else GAP)
    X = lambda clk: where[min(clk, last - 1)][0]
    XE = lambda clk: sum(where[min(clk, last - 1)])
    XT = lambda ticks: X(ticks // 256) + (ticks % 256) / 256 * where[min(ticks // 256, last - 1)][1]

    pin_rows = [p for p in tr.pins]
    in_pins = {p for p in pin_rows if not any(r.pin_mask >> p & 1 for r in tr.exec_rows if r.write_kind)}
    top = 30
    ins_top = top
    lanes = 4 if writes else 0              # no timed write: no queue to draw
    q_top = ins_top + len(pcs) * ROW + 30
    occ_top = q_top + lanes * ROW + 6
    pin_top = (occ_top + ROW + 28) if lanes else q_top
    PIN_H, PIN_GAP = 30, 22
    height = pin_top + len(pin_rows) * (PIN_H + PIN_GAP) + 34
    body_h = height - top - 26

    s = [f'<svg class="rc" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
         f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="the run, clock by clock">',
         f"<style>{STYLE}</style>",
         '<defs><pattern id="rc-fold" width="6" height="6" patternUnits="userSpaceOnUse" '
         'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" class="hatch"/></pattern></defs>']

    shade, folds, prev = [], [], -99
    k = 0
    for (a, b), x0 in zip(cols, xs):
        if a == b:
            if k % 2 == 0:
                shade.append((x0, top - 4, CW, body_h))
            k += 1
            first = a == 0 or where[a - 1][1] == GAP
            if first or (a % 4 == 0 and x0 - prev > 30):
                for y in (top - 10, height - 18):
                    s.append(f'<text class="num" x="{x0}" y="{y}">{a}</text>')
                prev = x0
        else:
            k = 0
            folds.append((x0 + 3, top - 4, GAP - 6, body_h))
            for y in (top - 10, height - 18):
                s.append(f'<text class="num" x="{f(x0 + GAP / 2)}" y="{y}" text-anchor="middle">⋯</text>')
            s.append(f'<text class="num" x="{f(x0 + GAP / 2)}" y="{height - 5}" text-anchor="middle">{b - a + 1}</text>')
    s.append(f'<path class="col" d="{_rect_path(shade)}"/>')
    s.append(f'<path fill="url(#rc-fold)" d="{_rect_path(folds)}"/>')
    s.append(f'<text class="num" x="{left - 8}" y="{top - 10}" text-anchor="end">clock</text>')
    s.append(f'<text class="num" x="{left - 8}" y="{height - 5}" text-anchor="end">clocks folded</text>')
    s.append(f'<rect id="rc-row" class="currow" x="0" y="0" width="{width}" height="{ROW}" visibility="hidden"/>')
    s.append(f'<rect id="rc-col" class="cur" x="0" y="{top - 4}" width="{CW}" height="{body_h}" visibility="hidden"/>')

    def lbl(y, txt, cls="lab"):
        s.append(f'<text class="{cls}" x="{left - 8}" y="{f(y)}" text-anchor="end">{escape(txt)}</text>')

    # the program: a cell for each clock an instruction runs (blue) or waits (amber)
    s.append(f'<text class="head" x="8" y="{ins_top - 10}">PROGRAM</text>')
    row_of = {pc: i for i, pc in enumerate(pcs)}
    for pc in pcs:
        txt = label[pc]
        lbl(ins_top + row_of[pc] * ROW + 13, txt if len(txt) <= 40 else txt[:39] + "…", "")
    number = {id(r): i + 1 for i, r in enumerate(writes)}
    runs, waits, cells = [], [], []
    for r in tr.exec_rows:
        if r.clk_start >= last:
            continue
        y = ins_top + row_of[r.pc] * ROW + 2
        stop = min(r.clk_exec if r.clk_exec is not None else last, last)
        seen = set()
        for c in range(r.clk_start, stop):
            x0, w = where[c]
            if x0 not in seen:
                seen.add(x0)
                waits.append((x0 + 1, y, w - 2, ROW - 4))
        if r.clk_exec is None or r.clk_exec >= last:
            continue
        if id(r) in number:
            n = number[id(r)]
            col = COLOURS[(n - 1) % len(COLOURS)]
            num = f'<text class="wn" x="{f(X(r.clk_exec) + CW / 2)}" y="{y + 11}" text-anchor="middle">{n}</text>' if n < 100 else ""
            cells.append(f'<g class="w" data-w="{n}"><rect x="{X(r.clk_exec)}" y="{y - 1}" width="{CW}" '
                         f'height="{ROW - 2}" rx="2" fill="{col}"/>{num}</g>')
        else:
            runs.append((X(r.clk_exec) + 1, y, CW - 2, ROW - 4))
    s.append(f'<path class="wait" d="{_rect_path(waits)}"/>')
    s.append(f'<path class="run" d="{_rect_path(runs)}"/>')
    s += cells

    # the queue: its 4 places, each write in the first free one
    if lanes:
        s.append(f'<text class="head" x="8" y="{q_top - 10}">QUEUE</text>')
    for k in range(lanes):
        lbl(q_top + k * ROW + 13, f"place {k + 1}", "num")
    free = [0] * 4
    pin_y = {p: pin_top + i * (PIN_H + PIN_GAP) for i, p in enumerate(pin_rows)}
    tick_x = {p: -99 for p in pin_rows}
    for r in writes:
        if r.clk_exec >= last:
            break
        n = number[id(r)]
        col = COLOURS[(n - 1) % len(COLOURS)]
        cl = inq.get(r.t_target, [])
        a, b = (min(cl), max(cl)) if cl else (r.clk_exec + 1, r.clk_exec)
        lane = next((k for k in range(4) if free[k] <= a), 0)
        free[lane] = b + 1
        y = q_top + lane * ROW
        g = [f'<g class="w" data-w="{n}">']
        if b >= a:
            x0, x1 = X(a), XE(min(b, last - 1))
            g.append(f'<rect x="{f(x0 + 1.5)}" y="{y + 3}" width="{f(max(2, x1 - x0 - 3))}" height="{ROW - 6}" '
                     f'rx="3" fill="{col}" opacity=".85"/>')
            if n < 1000 and x1 - x0 > 22:
                g.append(f'<text class="wn" x="{f(x0 + 5)}" y="{y + 13}">{n}</text>')
        else:
            x1 = XE(r.clk_exec)
        if r.t_target // 256 < last:
            xt = XT(r.t_target)
            g.append(f'<line x1="{f(x1)}" y1="{y + ROW / 2}" x2="{f(xt)}" y2="{y + ROW / 2}" stroke="{col}" '
                     f'stroke-width="1.5" stroke-dasharray="2 2"/>')
            g.append(f'<path d="M{f(xt)},{y + 3}l4,{ROW / 2 - 3}l-4,{ROW / 2 - 3}l-4,{3 - ROW / 2}z" fill="{col}"/>')
            pins = [p for p in pin_rows if r.pin_mask >> p & 1] if r.latch == 0 else []
            if pins:
                p = pins[0]
                g.append(f'<line x1="{f(xt)}" y1="{y + ROW - 3}" x2="{f(xt)}" y2="{pin_y[p]}" stroke="{col}" '
                         f'stroke-width="1" stroke-dasharray="1 3" opacity=".7"/>')
                if xt - tick_x[p] > 24:
                    g.append(f'<text class="tick" x="{f(xt)}" y="{pin_y[p] + PIN_H + 13}" text-anchor="middle" '
                             f'style="fill:{col}">+{r.t_target % 256}</text>')
                    tick_x[p] = xt
        g.append("</g>")
        s += g
    occ = []
    if lanes:
        lbl(occ_top + 13, "writes in the queue")
    for (a, b), x0 in zip(cols, xs) if lanes else ():
        v = len(queue.get(a, ()))
        w = CW if a == b else GAP
        occ.append(f'<text class="{"full" if v == 4 else "num"}" x="{f(x0 + w / 2)}" y="{occ_top + 13}" '
                   f'text-anchor="middle">{v}</text>')
    s += occ

    # the pins, their edges at their ticks; samples as dots
    s.append(f'<text class="head" x="8" y="{pin_top - 12}">PINS</text>')
    for p in pin_rows:
        y0 = pin_y[p]
        hi, lo = y0 + 3, y0 + PIN_H
        name = tr.pin_names.get(p, f"pin {p}")
        lbl((hi + lo) / 2 + 4, name.replace("PIN ", "pin ") + (" in" if p in in_pins else ""))
        lvl = tr.init_levels.get(p, 0)
        pts = [(left, hi if lvl else lo)]
        for t, v in tr.pin_edges.get(p, []):
            if t // 256 >= last:
                break
            pts += [(XT(t), hi if lvl else lo), (XT(t), hi if v else lo)]
            lvl = v
        pts.append((XE(last - 1), hi if lvl else lo))
        d = " ".join(f"{'M' if i == 0 else 'L'}{f(a)},{f(b)}" for i, (a, b) in enumerate(pts))
        s.append(f'<path class="pin{" in" if p in in_pins else ""}" d="{d}"/>')
        if p in in_pins:                      # an input edge: how many ticks into its clock
            for t, _ in tr.pin_edges.get(p, []):
                if t // 256 < last and XT(t) - tick_x[p] > 24:
                    s.append(f'<text class="num" x="{f(XT(t))}" y="{lo + 13}" text-anchor="middle">+{t % 256}</text>')
                    tick_x[p] = XT(t)
    for sm in tr.samples:
        if sm.t_sample // 256 < last and sm.in_base in pin_y:
            y0 = pin_y[sm.in_base]
            s.append(f'<circle class="smp" cx="{f(XT(sm.t_sample))}" cy="{y0 + PIN_H / 2 + 1.5}" r="2.6"/>')
    s.append("</svg>")

    out_cols = []
    for (a, b), x0 in zip(cols, xs):
        st = states.get(a)
        if st:
            out_cols.append([a, b, x0, CW if a == b else GAP, st[1], st[2], st[4], st[5], st[8],
                             WAITS.get(st[9], st[9] and f"waits ({st[9]})" or ""), st[10]])
        else:
            out_cols.append([a, b, x0, CW if a == b else GAP, None, None, None, None, 0, "", 0])
    return {"svg": "\n".join(s), "cols": out_cols, "rows": pcs, "row_top": ins_top, "row_h": ROW,
            "labels": [label[pc] for pc in pcs], "truncated": truncated, "last": last,
            "left": width_labels}


# ------------------------------------------------------------------ the viewer (web/pipeline.html)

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
