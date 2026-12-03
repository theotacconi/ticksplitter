"""sim_web.py - the browser simulator's Python side (web/index.html and web/pipeline.html run it
in Pyodide): a program on the chip model (sim/model/chip.py, one SM as on the Tiny Tapeout chip),
given its inputs (the host's words to the TX FIFO, edges played on input pins), recorded by
scripts/timeline.py; back come its outputs (the pins' changes at their tick, the words it pushed to
the host) and either the chart of the run (scripts/runchart.py, the home page) or timeline.py's
page (the Pipeline).

    python3 web/sim_web.py uart_tx          # an example, from the command line
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test" / "shared"), str(ROOT / "sim" / "model"), str(ROOT / "scripts")]
import runchart                          # noqa: E402
import timeline                          # noqa: E402

MAX_CLOCKS = 50000

# name: program, the host's TX words, edges played (instant in ticks, pin, level), what to look at.
# No clocks: the run stops once the program has nothing left to do.
EXAMPLES = {
    "uart_tx": dict(
        program="programs/uart/uart_tx.asm", words=[0x55, 0x0F],
        note="115200 baud from 50 MHz: a bit is 434.03125 clocks. Every edge lands on its instant "
             "to the tick, with no drift; a clocked chip would round each bit to 434 or 435 clocks."),
    "ws2812": dict(
        program="programs/ws2812/ws2812.asm", words=[0x00FF, 0x8000, 0x0000],
        note="WS2812 LEDs: 1.25 us a bit, its high time 0.4 or 0.8 us, placed in ticks."),
    "spi_master": dict(
        program="programs/spi/spi_master.asm", words=[0xA500, 0x3C00],
        note="SPI master, mode 0, 4 MHz: MOSI on pin 0, SCK on pin 1, CS_N on pin 2; a word's "
             "byte is in bits 15:8. MOSI and SCK are timed outputs: every edge on its tick."),
    "skew": dict(
        program="programs/skew/skew.asm", words=[],
        edges=[(20 * 256 + 37, 5, 1), (20 * 256 + 137, 4, 1), (60 * 256 + 200, 5, 0), (61 * 256 + 50, 4, 0)],
        note="Time measured: a rising edge reaches pin 5, then pin 4 100 ticks later; the falling "
             "one, 106 ticks later. Each word back is one edge: bit 15 the level, bits 14:0 the delay "
             "+ 255, in ticks (0x8163: rising, 100 ticks)."),
}


def trace(source: str, words: list[int], clocks: int | None = None, edges: list | None = None,
          pullups: int = 0, name: str = "program.asm", view: str = "chart") -> dict:
    """Run `source` once: the outputs, and the chart of the run (`view` chart) or timeline.py's
    page (`view`: timeline, pipeline or both)."""
    tr = timeline.capture_trace(name, words, cycles=min(clocks, MAX_CLOCKS) if clocks else None,
                                pullups=pullups, edges=[tuple(e) for e in edges or []], source=source)
    out = {"clocks": tr.total_clocks, "late": tr.late_count,
           "pins": {str(p): tr.pin_edges.get(p, []) for p in tr.pins},
           "received": [f"0x{w:04x}" for w in tr.rx_words], "errors": tr.errors}
    if view == "chart":
        out["chart"] = runchart.chart(tr)
    else:
        out["html"] = timeline.render_html(tr, back="index.html" if view == "pipeline" else None, view=view)
    return out


def example(name: str) -> dict:
    ex = dict(EXAMPLES[name])
    ex["source"] = (ROOT / ex.pop("program")).read_text()
    return ex


if __name__ == "__main__":
    ex = example(sys.argv[1] if len(sys.argv) > 1 else "uart_tx")
    out = trace(ex["source"], ex["words"], ex.get("clocks"), ex.get("edges"))
    print(json.dumps({k: (v if k != "pins" else {p: e[:8] for p, e in v.items()})
                      for k, v in out.items() if k not in ("html", "chart")}))
