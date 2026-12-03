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
import runchart  # noqa: E402
import timeline  # noqa: E402

BYTE = 0x35
LISTING = ["set pins, 1", "set pindirs, 1", "pull block", "time at least now + 768ticks",
           "set pins, 0 @t", "set y, 7", "time + x", "out pins, 1 @t", "jmp y--, bit",
           "time + x", "set pins, 1 @t", "time + x"]


def build() -> str:
    src = (ROOT / "programs/uart/uart_tx.asm").read_text()
    tr = timeline.capture_trace("uart_tx.asm", [BYTE], cycles=4000, source=src)
    svg = runchart.chart(tr)["svg"]
    writes = [r for r in tr.exec_rows if r.write_kind == "timed"]
    names = ["start bit"] + [f"bit {k}" for k in range(8)] + ["stop bit"]
    level = [0] + [(BYTE >> k) & 1 for k in range(8)] + [1]
    inq = {r.t_target: [c[0] for c in tr.clocks if r.t_target in c[11]] for r in writes}
    rows = []
    for i, r in enumerate(writes):
        n, cl = i + 1, inq[r.t_target]
        lead = r.t_target / 256 - r.clk_exec
        rows.append(f'<tr class="w" data-w="{n}"><td><b style="color:{runchart.COLOURS[i]}">{n}</b></td>'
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
  /* The palette of the site (web/index.html), after theotacconi.pages.dev. */
  :root { --bg: #141210; --surface: #1a1714; --border: #2e2821; --text: #e6e1d6; --muted: #9a9388;
          --link: #ffb000; --blue: #38bdf8; --green: #22c55e; --amber: #f59e0b; --red: #ef4444;
          --mono: ui-monospace, 'SF Mono', Menlo, Consolas, monospace; color-scheme: dark; }
  body { margin: 0; background: var(--bg); color: var(--text); line-height: 1.6;
         font: 15px/1.6 -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif; }
  header { display: flex; gap: 18px; align-items: baseline; padding: 14px 24px; border-bottom: 1px solid var(--border); }
  header h1 { font-size: 16px; margin: 0; flex: 1; font-weight: 600; }
  a { color: var(--link); text-decoration: none; } a:hover { text-decoration: underline; }
  code { font: 13px var(--mono); }
  main { padding: 8px 24px 40px; }
  p, ul { max-width: 720px; } li { margin: 4px 0; }
  .scroll { overflow-x: auto; overscroll-behavior-x: contain; width: fit-content; max-width: 100%;
            border: 1px solid var(--border); border-radius: 8px; padding: 8px 0; margin: 18px 0; background: #0e0c0a; }
  .dim .w:not(.on) { opacity: .18; }
  table { border-collapse: collapse; margin: 10px 0; font: 13px var(--mono); font-variant-numeric: tabular-nums; }
  td, th { padding: 4px 16px 4px 0; text-align: left; }
  th { color: var(--muted); font-weight: 400; border-bottom: 1px solid var(--border); }
  .key { color: var(--muted); font-size: 13px; }
  .key span { display: inline-block; width: 11px; height: 11px; border-radius: 2px; vertical-align: -1px; margin: 0 4px 0 14px; }
</style>
</head>
<body>
<header>
  <h1>Ticksplitter · how a program runs</h1>
  <a href="./">Simulator</a>
  <a href="https://github.com/theotacconi/ticksplitter#a-program">README</a>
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
<span style="background:var(--amber);opacity:.42"></span>waits in this clock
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

<p>The same view for any program, zoomable down to the ticks of one clock, is the <a href="uart_tx_pipeline.html">viewer</a>,
made by <code>scripts/timeline.py</code>; write and run your own in the <a href="./">simulator</a>.</p>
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
</script>
</body>
</html>
"""

if __name__ == "__main__":
    (ROOT / "docs" / "uart_tx_run.html").write_text(build())
    print("docs/uart_tx_run.html")
