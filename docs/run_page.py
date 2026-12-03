"""Builds docs/uart_tx_run.html: uart_tx.asm sending one byte at 115200 baud, on the model.

A still page (a little JavaScript only highlights a write under the pointer). A bit is 434 clocks
and the program spends nearly all of them waiting, so the chart shows only the clocks where
something happens, one column each, and folds every stretch where nothing changes into one column
that says how many clocks it holds. In the shown clocks: which instruction runs and which waits,
the 4 places of the queue with every timed write numbered from the clock it enters to the tick it
reaches the pin, and the pin. The README links it; Pages serves it.

    python3 docs/run_page.py
"""
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts")]
import timeline  # noqa: E402

BYTE = 0x35
LISTING = ["set pins, 1", "set pindirs, 1", "pull block", "time at least now + 768ticks",
           "set pins, 0 @t", "set y, 7", "time + x", "out pins, 1 @t", "jmp y--, bit",
           "time + x", "set pins, 1 @t", "time + x"]
WAITS = {"PULL": "waits: no byte from the host", "QUEUE": "waits: the queue is full"}
# one colour per write, neighbours far apart; readable on the dark and the light theme
COLOURS = ["#e8590c", "#1c7ed6", "#2f9e44", "#ae3ec9", "#f08c00", "#0c8599", "#d6336c",
           "#5f3dc4", "#74b816", "#c92a2a"]

CW, GAP, ROW, LEFT = 13, 46, 18, 230     # px a clock, px a folded stretch, px a row, px of labels
PAD = 1                                  # clocks shown around each one where something happens


def f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def build() -> str:
    src = (ROOT / "programs/uart/uart_tx.asm").read_text()
    tr = timeline.capture_trace("uart_tx.asm", [BYTE], cycles=4000, source=src)
    writes = [r for r in tr.exec_rows if r.write_kind == "timed"]
    last = max(r.t_target for r in writes) // 256 + 3          # the stop bit on the pin, and a little

    names = ["start bit"] + [f"bit {k}" for k in range(8)] + ["stop bit"]
    level = [0] + [(BYTE >> k) & 1 for k in range(8)] + [1]
    inq = {r.t_target: [c[0] for c in tr.clocks if r.t_target in c[11]] for r in writes}
    queue = {c[0]: tuple(c[11]) for c in tr.clocks}

    # the clocks where something happens: an instruction runs, the queue changes, the pin changes
    busy = {r.clk_exec for r in tr.exec_rows if r.clk_exec is not None}
    busy |= {r.clk_start for r in tr.exec_rows}
    busy |= {c for c in range(1, last) if queue.get(c) != queue.get(c - 1)}
    busy |= {t // 256 for t, _ in tr.pin_edges[0]} | {r.t_target // 256 for r in writes}
    shown = {c + d for c in busy for d in range(-PAD, PAD + 1) if 0 <= c + d < last}
    # the columns: a shown clock, or a folded stretch (first, last) of clocks where nothing changes
    cols, c = [], 0
    while c < last:
        if c in shown:
            cols.append((c, c))
            c += 1
        else:
            e = c
            while e + 1 < last and e + 1 not in shown:
                e += 1
            if e == c:                   # one lone clock: just show it
                cols.append((c, c))
            else:
                cols.append((c, e))
            c = e + 1
    xs, px = [], LEFT
    for a, b in cols:
        xs.append(px)
        px += CW if a == b else GAP
    width = px + 14
    where = {}                           # clock -> (x, width of its column)
    for (a, b), x0 in zip(cols, xs):
        for k in range(a, b + 1):
            where[k] = (x0, CW if a == b else GAP)
    X = lambda clk: where[clk][0]                                  # left edge of a clock's column
    XE = lambda clk: where[clk][0] + where[clk][1]                 # its right edge
    XT = lambda ticks: X(ticks // 256) + (ticks % 256) / 256 * CW  # an instant, inside its clock

    n_rows = len(LISTING)
    top = 30
    ins_top = top
    q_top = ins_top + n_rows * ROW + 30
    occ_top = q_top + 4 * ROW + 6
    pin_top = occ_top + ROW + 26
    pin_h = 34
    height = pin_top + pin_h + 44
    s = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
         f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="uart_tx.asm sending one byte, '
         f'clock by clock, with the quiet stretches folded">']
    # the columns: shown clocks shaded every other one, folded stretches hatched and counted
    s.append('<defs><pattern id="fold" width="6" height="6" patternUnits="userSpaceOnUse" '
             'patternTransform="rotate(45)"><line x1="0" y1="0" x2="0" y2="6" class="hatch"/></pattern></defs>')
    shade, prev_label = 0, -99
    for (a, b), x0 in zip(cols, xs):
        if a == b:
            if shade % 2 == 0:
                s.append(f'<rect class="col" x="{x0}" y="{top - 4}" width="{CW}" height="{height - top - 30}"/>')
            shade += 1
            first_of_run = (a - 1) not in where or where[a - 1][1] == GAP
            if first_of_run or (a % 4 == 0 and x0 - prev_label > 26):
                for y in (top - 10, height - 20):
                    s.append(f'<text class="num" x="{x0}" y="{y}">{a}</text>')
                prev_label = x0
        else:
            shade = 0
            s.append(f'<rect fill="url(#fold)" x="{x0 + 3}" y="{top - 4}" width="{GAP - 6}" height="{height - top - 30}"/>')
            for y in (top - 10, height - 20):
                s.append(f'<text class="fold" x="{x0 + GAP / 2}" y="{y}" text-anchor="middle">⋯</text>')
            s.append(f'<text class="fold" x="{x0 + GAP / 2}" y="{height - 6}" text-anchor="middle">{b - a + 1}</text>')
    s.append(f'<text class="num" x="{LEFT - 8}" y="{top - 10}" text-anchor="end">clock</text>')
    s.append(f'<text class="num" x="{LEFT - 8}" y="{height - 6}" text-anchor="end">clocks folded</text>')

    def label(y: float, txt: str, cls: str = "lbl") -> None:
        s.append(f'<text class="{cls}" x="{LEFT - 8}" y="{f(y)}" text-anchor="end">{escape(txt)}</text>')

    # the instructions: a cell for each clock an instruction runs in or waits in
    s.append(f'<text class="head" x="8" y="{ins_top - 10}">the program</text>')
    for k, ins in enumerate(LISTING):
        label(ins_top + k * ROW + 13, ins)
    numbers = {r.t_target: i + 1 for i, r in enumerate(writes)}
    for r in tr.exec_rows:
        y = ins_top + r.pc * ROW + 2
        end = min(r.clk_exec if r.clk_exec is not None else last, last)
        done = set()
        for c in range(r.clk_start, end):
            x0, w = where[c]
            if x0 in done:
                continue
            done.add(x0)
            folded = f"{cols[xs.index(x0)][1] - cols[xs.index(x0)][0] + 1} clocks" if w == GAP else f"clock {c}"
            s.append(f'<rect class="wait" x="{x0 + 1}" y="{y}" width="{w - 2}" height="{ROW - 4}" rx="2">'
                     f'<title>{folded}: {escape(LISTING[r.pc])}\n{WAITS.get(r.stall_reason, "waits")}</title></rect>')
        if r.clk_exec is None or r.clk_exec >= last:
            continue
        c = r.clk_exec
        if r.write_kind == "timed":
            n = numbers[r.t_target]
            s.append(f'<g class="w" data-w="{n}"><rect x="{X(c)}" y="{y - 1}" width="{CW}" height="{ROW - 2}" '
                     f'rx="2" fill="{COLOURS[n - 1]}"/><text class="wn" x="{f(X(c) + CW / 2)}" y="{y + 11}" '
                     f'text-anchor="middle">{n}</text><title>clock {c}: {escape(LISTING[r.pc])}\n'
                     f'runs, and puts write {n} in the queue</title></g>')
        else:
            s.append(f'<rect class="run" x="{X(c) + 1}" y="{y}" width="{CW - 2}" height="{ROW - 4}" rx="2">'
                     f'<title>clock {c}: {escape(LISTING[r.pc])}\nruns</title></rect>')
    pull = next(r for r in tr.exec_rows if r.pc == 2)
    s.append(f'<text class="note amber" x="{f(XE(pull.clk_exec) + 4)}" y="{ins_top + 2 * ROW + 13}">'
             f'← waits for the byte</text>')
    full = next(r for r in tr.exec_rows if r.stall_reason == "QUEUE")
    s.append(f'<text class="note amber" x="{f(X(full.clk_start))}" y="{ins_top + (full.pc - 2) * ROW + 13}">'
             f'↓ the queue is full: out waits</text>')

    # the queue: its 4 places; each write in the first free one, from the clock it enters to the
    # clock it leaves (the one before its instant), then its instant on the pin
    s.append(f'<text class="head" x="8" y="{q_top - 10}">the queue</text>')
    for k in range(4):
        label(q_top + k * ROW + 13, f"place {k + 1}", "num")
    free = [0] * 4
    for i, r in enumerate(writes):
        n, col = i + 1, COLOURS[i]
        cl = inq[r.t_target]
        a, b = min(cl), max(cl)
        lane = next(k for k in range(4) if free[k] <= a)
        free[lane] = b + 1
        y = q_top + lane * ROW
        x0, x1, xt = X(a), XE(b), XT(r.t_target)
        s.append(f'<g class="w" data-w="{n}">')
        s.append(f'<rect x="{f(x0 + 1.5)}" y="{y + 3}" width="{f(x1 - x0 - 3)}" height="{ROW - 6}" rx="3" '
                 f'fill="{col}" opacity="0.85"/>')
        s.append(f'<text class="wn" x="{f(x0 + 5)}" y="{y + 13}">{n}</text>')
        s.append(f'<line x1="{f(x1)}" y1="{y + ROW / 2}" x2="{f(xt)}" y2="{y + ROW / 2}" stroke="{col}" '
                 f'stroke-width="1.5" stroke-dasharray="2 2"/>')
        s.append(f'<path d="M{f(xt)},{y + 3} l4,{ROW / 2 - 3} l-4,{ROW / 2 - 3} l-4,-{ROW / 2 - 3}z" fill="{col}"/>')
        s.append(f'<line x1="{f(xt)}" y1="{y + ROW - 3}" x2="{f(xt)}" y2="{pin_top}" stroke="{col}" '
                 f'stroke-width="1" stroke-dasharray="1 3" opacity="0.7"/>')
        s.append(f'<text class="tick" x="{f(xt)}" y="{pin_top + pin_h + 13}" text-anchor="middle" '
                 f'style="fill:{col}">+{r.t_target % 256}</text>')
        s.append(f'<title>write {n}: {names[i]} = {level[i]}\nruns at clock {r.clk_exec}, '
                 f'in the queue in clocks {a} to {b}\nreaches the pin at {r.t_target} ticks '
                 f'= clock {r.t_target // 256} + {r.t_target % 256} ticks</title></g>')
    label(occ_top + 13, "writes in the queue")
    for (a, b), x0 in zip(cols, xs):
        v = len(queue.get(a, ()))
        w = CW if a == b else GAP
        s.append(f'<text class="{"full" if v == 4 else "num"}" x="{f(x0 + w / 2)}" y="{occ_top + 13}" '
                 f'text-anchor="middle">{v}</text>')

    # the pin, its edges at their ticks
    hi, lo = pin_top + 4, pin_top + pin_h
    s.append(f'<text class="head" x="8" y="{pin_top - 10}">the pin</text>')
    label((hi + lo) / 2 + 4, "pin 0 (tx)", "lbl green")
    label(pin_top + pin_h + 13, "ticks into its clock", "num")
    pts, lvl = [(LEFT, lo)], 0
    for t, v in tr.pin_edges[0]:
        if t // 256 >= last:
            break
        pts += [(XT(t), hi if lvl else lo), (XT(t), hi if v else lo)]
        lvl = v
    pts.append((px, hi if lvl else lo))
    d = " ".join(f"{'M' if k == 0 else 'L'}{f(a)},{f(b)}" for k, (a, b) in enumerate(pts))
    s.append(f'<path class="pin" d="{d}"/>')
    s.append("</svg>")
    svg = "\n".join(s)

    rows = []
    for i, r in enumerate(writes):
        n, cl = i + 1, inq[r.t_target]
        lead = r.t_target / 256 - r.clk_exec
        rows.append(f'<tr class="w" data-w="{n}"><td><b style="color:{COLOURS[i]}">{n}</b></td>'
                    f'<td>{names[i]} = {level[i]}</td><td><code>{escape(LISTING[r.pc])}</code></td>'
                    f'<td>{r.clk_exec}</td><td>{min(cl)} to {max(cl)}</td>'
                    f'<td>clock {r.t_target // 256} + {r.t_target % 256}</td>'
                    f'<td>{lead:.1f}</td></tr>')
    return PAGE.replace("{svg}", svg).replace("{rows}", "\n".join(rows))


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Ticksplitter: how a program runs</title>
<style>
  /* The palette of the site (web/index.html) and of docs/figures. */
  :root { --bg: #121316; --panel: #161b22; --border: #282a30; --text: #e0e0e0; --muted: #64748b;
          --blue: #38bdf8; --green: #22c55e; --amber: #f59e0b; --red: #ef4444; --col: #1a1d23;
          --mono: 'SF Mono', Menlo, Monaco, Consolas, 'Courier New', monospace; }
  body.light { --bg: #ffffff; --panel: #f6f8fa; --border: #d0d7de; --text: #1f2328; --muted: #57606a;
               --blue: #0969da; --green: #1a7f37; --amber: #bc4c00; --red: #cf222e; --col: #f1f3f5; }
  body { margin: 0; background: var(--bg); color: var(--text); font: 13px/1.55 var(--mono); }
  header { display: flex; gap: 14px; align-items: center; padding: 9px 16px; background: var(--panel);
           border-bottom: 1px solid var(--border); }
  header h1 { font-size: 14px; margin: 0; flex: 1; }
  a { color: var(--blue); text-decoration: none; } a:hover { text-decoration: underline; }
  button { font: 12px var(--mono); color: var(--text); background: var(--bg); border: 1px solid var(--border);
           border-radius: 6px; padding: 3px 10px; cursor: pointer; }
  main { padding: 16px; }
  p, ul { max-width: 900px; } li { margin: 3px 0; }
  .scroll { overflow-x: auto; width: fit-content; max-width: 100%; border: 1px solid var(--border); border-radius: 6px; padding: 8px 0; margin: 14px 0; }
  svg text { font: 11px var(--mono); fill: var(--text); }
  svg .num { fill: var(--muted); font-size: 10px; } svg .full { fill: var(--red); font-size: 10px; font-weight: 700; }
  svg .head { fill: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: .08em; }
  svg .col { fill: var(--col); }
  svg .run { fill: var(--blue); } svg .wait { fill: var(--amber); opacity: .45; }
  svg .wn { fill: #fff; font-size: 10px; font-weight: 700; }
  svg .note { font-size: 10.5px; } svg .amber { fill: var(--amber); } svg .green { fill: var(--green); font-weight: 700; }
  svg .fold { fill: var(--muted); font-size: 10px; } svg .hatch { stroke: var(--border); stroke-width: 2; }
  svg .tick { font-size: 10px; font-weight: 700; }
  svg .pin { fill: none; stroke: var(--green); stroke-width: 2; stroke-linejoin: round; }
  .w { transition: opacity .1s; } .dim .w:not(.on) { opacity: .18; }
  table { border-collapse: collapse; margin: 10px 0; } td, th { padding: 3px 12px 3px 0; text-align: left; }
  th { color: var(--muted); font-weight: 400; border-bottom: 1px solid var(--border); }
  tr.w { cursor: default; }
  .key span { display: inline-block; width: 11px; height: 11px; border-radius: 2px; vertical-align: -1px; margin: 0 4px 0 14px; }
</style>
</head>
<body>
<script>if ((localStorage.getItem("ts-theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark")) === "light") document.body.classList.add("light");</script>
<header>
  <h1>Ticksplitter · how a program runs</h1>
  <a href="./">Simulator</a>
  <a href="https://github.com/theotacconi/ticksplitter#a-program">README</a>
  <button id="theme">Theme</button>
</header>
<main>
<p>This is <a href="https://github.com/theotacconi/ticksplitter/blob/main/programs/uart/uart_tx.asm">uart_tx.asm</a>,
the UART transmitter of the README, sending the byte <code>0x35</code> at 115200 baud on the model.
A bit is 434 clocks and 8 ticks, and the program spends nearly all of them waiting. So the chart
shows one column for each clock where something happens, and folds each stretch where nothing
changes into one hatched column, with the number of clocks it holds at the bottom.</p>

<p>Keep two kinds of time apart:</p>
<ul>
  <li><b>Instructions run on the clock.</b> Each column is a clock. Every instruction takes one clock
  (a blue cell), except two kinds that can wait (amber): <code>pull block</code> waits for a byte from
  the host, and a timed write (<code>@t</code>) waits when the queue already holds 4 writes.</li>
  <li><b>Pin changes run on ticks</b>, 256 to a clock. A timed write doesn't touch the pin: it
  enters the queue with its instant (a numbered cell), waits in one of its 4 places (a bar of its
  colour), leaves it the clock before its instant, and the pin changes at the instant (◆), anywhere
  inside a clock: the number under the pin says how many ticks into its clock.</li>
</ul>

<div class="scroll" id="chart">
{svg}
</div>
<p class="key"><span style="background:var(--blue)"></span>runs in this clock
<span style="background:var(--amber);opacity:.45"></span>waits in this clock
<span style="background:#1c7ed6"></span>a write in the queue ◆ its instant on the pin.
Point at a write to follow it.</p>

<p>The program runs far ahead of the pin. In its first 20 clocks it queues the start bit and four
data bits; then the queue is full and <code>out</code> waits, more than 400 clocks, until the oldest write
leaves, the clock before its instant. Then it runs three instructions, queues the next bit and waits
again. Each write sits in the queue for about four bits, and the last one, the stop bit, is queued
at clock 2177, long before it reaches the pin at clock
3914. The only rule is that each write enters at least 2 clocks before its instant; the last column
says by how much each one did.</p>

<table id="writes">
<tr><th>#</th><th>write</th><th>instruction</th><th>runs at clock</th><th>in the queue, clocks</th>
<th>reaches the pin at</th><th>clocks early</th></tr>
{rows}
</table>

<p>Look at the instants: the instructions always run on a clock, the edges don't. A bit is 434
clocks and 8 ticks, so each edge falls 8 ticks further into its clock than the one before: +0, +8,
+16... A clocked chip would have to put them all at +0, and the byte would drift by a clock every
32 bits.</p>

<p>The same view for any program, with its pipeline stages, is on the <a href="uart_tx_pipeline.html">pipeline
page</a>, made by <code>scripts/timeline.py</code>; write and run your own in the <a href="./">simulator</a>.</p>
</main>
<script>
// Pointing at a write lights it up everywhere: its instruction, its bar, its instant, its row.
const page = document.querySelector("main");
for (const el of document.querySelectorAll(".w")) {
  el.addEventListener("mouseenter", () => {
    page.classList.add("dim");
    for (const o of document.querySelectorAll(`.w[data-w="${el.dataset.w}"]`)) o.classList.add("on");
  });
  el.addEventListener("mouseleave", () => {
    page.classList.remove("dim");
    for (const o of document.querySelectorAll(".w.on")) o.classList.remove("on");
  });
}
document.getElementById("theme").onclick = () => {
  const light = document.body.classList.toggle("light");
  localStorage.setItem("ts-theme", light ? "light" : "dark");
};
</script>
</body>
</html>
"""

if __name__ == "__main__":
    (ROOT / "docs" / "uart_tx_run.html").write_text(build())
    print("docs/uart_tx_run.html")
