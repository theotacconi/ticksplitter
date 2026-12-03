"""Builds docs/uart_tx_run.html: uart_tx.asm sending one byte, clock by clock, on the model.

A still page (a little JavaScript only highlights a write under the pointer): which instruction
runs in each clock and which waits, every timed write numbered from the clock it enters the queue
to the tick it reaches the pin, and the pin. The README links it; Pages serves it.

    python3 docs/run_page.py
"""
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts")]
import timeline  # noqa: E402

BIT = 820                     # .x in units of 2 ticks: 1640 ticks, 6.4 clocks, so a byte fits
BYTE = 0x35
CLOCKS = 68
LISTING = ["set pins, 1", "set pindirs, 1", "pull block", "time at least now + 768ticks",
           "set pins, 0 @t", "set y, 7", "time + x", "out pins, 1 @t", "jmp y--, bit",
           "time + x", "set pins, 1 @t", "time + x"]
WAITS = {"PULL": "waits: no byte from the host yet", "QUEUE": "waits: the queue is full"}
# one colour per write, neighbours far apart; readable on the dark and the light theme
COLOURS = ["#e8590c", "#1c7ed6", "#2f9e44", "#ae3ec9", "#f08c00", "#0c8599", "#d6336c",
           "#5f3dc4", "#74b816", "#c92a2a"]

CW, ROW, LEFT = 13, 18, 230           # px a clock, px a row, px of labels


def f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def build() -> str:
    src = (ROOT / "programs/uart/uart_tx.asm").read_text().replace(".x 55556", f".x {BIT}")
    tr = timeline.capture_trace("uart_tx.asm", [BYTE], cycles=CLOCKS + 2, source=src)

    writes = [r for r in tr.exec_rows if r.write_kind == "timed"]
    names = ["start bit"] + [f"bit {k}" for k in range(8)] + ["stop bit"]
    level = [0] + [(BYTE >> k) & 1 for k in range(8)] + [1]
    inq = {r.t_target: [c[0] for c in tr.clocks if r.t_target in c[11]] for r in writes}
    qlen = {c[0]: len(c[11]) for c in tr.clocks}

    x = lambda clk: LEFT + clk * CW
    n_rows = len(LISTING)
    top = 26
    ins_top = top
    q_top = ins_top + n_rows * ROW + 30
    occ_top = q_top + len(writes) * ROW + 6
    pin_top = occ_top + ROW + 26
    pin_h = 34
    height = pin_top + pin_h + 28
    width = x(CLOCKS) + 14
    s = [f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
         f'xmlns="http://www.w3.org/2000/svg" role="img" aria-label="uart_tx.asm sending one byte, '
         f'clock by clock">']
    # the clocks: a column each, shaded every other one, numbered on top and at the bottom
    for c in range(CLOCKS):
        if c % 2 == 0:
            s.append(f'<rect class="col" x="{x(c)}" y="{top - 4}" width="{CW}" height="{height - top - 14}"/>')
    for c in range(0, CLOCKS + 1, 2):
        for y in (top - 9, height - 4):
            s.append(f'<text class="num" x="{f(x(c))}" y="{y}" text-anchor="middle">{c}</text>')
    s.append(f'<text class="num" x="{LEFT - 8}" y="{top - 9}" text-anchor="end">clock</text>')

    def label(y: float, txt: str, cls: str = "lbl", **kw) -> None:
        s.append(f'<text class="{cls}" x="{LEFT - 8}" y="{f(y)}" text-anchor="end">{escape(txt)}</text>')

    # the instructions: a cell for each clock an instruction runs in, or waits in
    s.append(f'<text class="head" x="8" y="{ins_top - 9}">the program</text>')
    for k, ins in enumerate(LISTING):
        label(ins_top + k * ROW + 13, ins)
    numbers = {r.t_target: i + 1 for i, r in enumerate(writes)}
    for r in tr.exec_rows:
        y = ins_top + r.pc * ROW + 2
        end = r.clk_exec if r.clk_exec is not None else CLOCKS
        for c in range(r.clk_start, min(end, CLOCKS)):
            s.append(f'<rect class="wait" x="{x(c) + 1}" y="{y}" width="{CW - 2}" height="{ROW - 4}" rx="2">'
                     f'<title>clock {c}: {escape(LISTING[r.pc])}\n{WAITS.get(r.stall_reason, "waits")}</title></rect>')
        if r.clk_exec is None or r.clk_exec >= CLOCKS:
            continue
        c = r.clk_exec
        if r.write_kind == "timed":
            n = numbers[r.t_target]
            col = COLOURS[n - 1]
            s.append(f'<g class="w" data-w="{n}"><rect x="{x(c)}" y="{y - 1}" width="{CW}" height="{ROW - 2}" '
                     f'rx="2" fill="{col}"/><text class="wn" x="{f(x(c) + CW / 2)}" y="{y + 11}" '
                     f'text-anchor="middle">{n}</text><title>clock {c}: {escape(LISTING[r.pc])}\n'
                     f'runs, and puts write {n} in the queue</title></g>')
        else:
            s.append(f'<rect class="run" x="{x(c) + 1}" y="{y}" width="{CW - 2}" height="{ROW - 4}" rx="2">'
                     f'<title>clock {c}: {escape(LISTING[r.pc])}\nruns</title></rect>')
    # notes on the side of the waits
    pull = next(r for r in tr.exec_rows if r.pc == 2)
    s.append(f'<text class="note amber" x="{f(x(pull.clk_exec + 1) + 4)}" y="{ins_top + 2 * ROW + 13}">'
             f'← waits for the byte</text>')
    full = next(r for r in tr.exec_rows if r.stall_reason == "QUEUE")
    s.append(f'<text class="note amber" x="{f(x(full.clk_exec + 1) + 4)}" y="{ins_top + full.pc * ROW + 13}">'
             f'← the queue is full: waits</text>')

    # the writes: one row each, from the clock it enters the queue to the tick it reaches the pin
    s.append(f'<text class="head" x="8" y="{q_top - 9}">the queue</text>')
    for i, r in enumerate(writes):
        n, col = i + 1, COLOURS[i]
        y = q_top + i * ROW
        t = r.t_target / 256
        cl = inq[r.t_target]
        s.append(f'<g class="w" data-w="{n}">')
        s.append(f'<text class="lbl" x="{LEFT - 8}" y="{y + 13}" text-anchor="end">'
                 f'<tspan fill="{col}" font-weight="700">{n}</tspan> {names[i]} = {level[i]}</text>')
        if cl:
            a, b = min(cl), max(cl) + 1
            s.append(f'<rect x="{x(a) + 1}" y="{y + 3}" width="{(b - a) * CW - 2}" height="{ROW - 6}" rx="3" '
                     f'fill="{col}" opacity="0.85"/>')
            s.append(f'<line x1="{x(b)}" y1="{y + ROW / 2}" x2="{f(x(t))}" y2="{y + ROW / 2}" stroke="{col}" '
                     f'stroke-width="1.5" stroke-dasharray="2 2"/>')
        s.append(f'<path d="M{f(x(t))},{y + 3} l4,{ROW / 2 - 3} l-4,{ROW / 2 - 3} l-4,-{ROW / 2 - 3}z" fill="{col}"/>')
        s.append(f'<line x1="{f(x(t))}" y1="{y + ROW - 3}" x2="{f(x(t))}" y2="{pin_top}" stroke="{col}" '
                 f'stroke-width="1" stroke-dasharray="1 3" opacity="0.7"/>')
        s.append(f'<title>write {n}: {names[i]} = {level[i]}\nruns at clock {r.clk_exec}, '
                 f'in the queue in clocks {min(cl)} to {max(cl)}\nreaches the pin at {r.t_target} ticks '
                 f'= clock {r.t_target // 256} + {r.t_target % 256} ticks</title></g>')
    # how many writes are in the queue, clock by clock
    label(occ_top + 13, "writes in the queue")
    for c in range(CLOCKS):
        v = qlen.get(c, 0)
        cls = "full" if v == 4 else "num"
        s.append(f'<text class="{cls}" x="{f(x(c) + CW / 2)}" y="{occ_top + 13}" text-anchor="middle">{v}</text>')

    # the pin, its edges at their ticks
    hi, lo = pin_top + 4, pin_top + pin_h
    s.append(f'<text class="head" x="8" y="{pin_top - 9}">the pin</text>')
    label((hi + lo) / 2 + 4, "pin 0 (tx)", "lbl green")
    pts, lvl = [(x(0), lo)], 0
    for t, v in tr.pin_edges[0]:
        c = t / 256
        if c > CLOCKS:
            break
        pts += [(x(c), hi if lvl else lo), (x(c), hi if v else lo)]
        lvl = v
    pts.append((x(CLOCKS), hi if lvl else lo))
    d = " ".join(f"{'M' if k == 0 else 'L'}{f(px)},{f(py)}" for k, (px, py) in enumerate(pts))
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
                    f'<td>{r.t_target}</td><td>clock {r.t_target // 256} + {r.t_target % 256}</td>'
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
  main { padding: 16px; max-width: 1180px; }
  p, ul { max-width: 900px; } li { margin: 3px 0; }
  .scroll { overflow-x: auto; border: 1px solid var(--border); border-radius: 6px; padding: 8px 0; margin: 14px 0; }
  svg text { font: 11px var(--mono); fill: var(--text); }
  svg .num { fill: var(--muted); font-size: 10px; } svg .full { fill: var(--red); font-size: 10px; font-weight: 700; }
  svg .head { fill: var(--muted); font-size: 10px; text-transform: uppercase; letter-spacing: .08em; }
  svg .col { fill: var(--col); }
  svg .run { fill: var(--blue); } svg .wait { fill: var(--amber); opacity: .45; }
  svg .wn { fill: #fff; font-size: 10px; font-weight: 700; }
  svg .note { font-size: 10.5px; } svg .amber { fill: var(--amber); } svg .green { fill: var(--green); font-weight: 700; }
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
the UART transmitter of the README, sending the byte <code>0x35</code> on the model. To fit a byte on
the screen we cut the bit to 1640 ticks, 6.4 clocks; the real one is 434.03 clocks, and nothing
else changes.</p>

<p>Keep two kinds of time apart:</p>
<ul>
  <li><b>Instructions run on the clock.</b> Each column is a clock. Every instruction takes one clock
  (a blue cell), except two kinds that can wait (amber): <code>pull block</code> waits for a byte from
  the host, and a timed write (<code>@t</code>) waits when the queue already holds 4 writes.</li>
  <li><b>Pin changes run on ticks</b>, 256 to a clock. A timed write doesn't touch the pin: it
  enters the queue with its instant (a numbered cell), waits there (a bar of its colour), leaves it the
  clock before its instant, and the pin changes at the instant (◆), anywhere inside a clock.</li>
</ul>

<div class="scroll" id="chart">
{svg}
</div>
<p class="key"><span style="background:var(--blue)"></span>runs in this clock
<span style="background:var(--amber);opacity:.45"></span>waits in this clock
<span style="background:#1c7ed6"></span>a write in the queue ◆ its instant on the pin.
Point at a write to follow it.</p>

<p>The program runs ahead of the pin: the loop takes 3 clocks a bit, the bit lasts 6.4 (or 434),
so after 4 bits the queue is full and <code>out</code> waits for a place. From then on a write enters
the queue when an older one leaves. The only thing that matters is that each write enters at least
2 clocks before its instant; the last column says by how much each one did.</p>

<table id="writes">
<tr><th>#</th><th>write</th><th>instruction</th><th>runs at clock</th><th>in the queue, clocks</th>
<th>instant, ticks</th><th>= clock + ticks</th><th>clocks early</th></tr>
{rows}
</table>

<p>Look at the last two columns: the instructions always run on a clock, the instants don't. Each bit
is 1640 ticks, 6 clocks and 104 ticks, so each edge falls 104 ticks further into its clock than the
one before (wrapping round at 256). With the real bit, 434 clocks and 8 ticks, it's 8 ticks a bit.</p>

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
