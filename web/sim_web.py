"""sim_web.py - the browser simulator's Python side (web/index.html and web/pipeline.html run it
in Pyodide): a program on the chip model (sim/model/chip.py, one SM as on the Tiny Tapeout chip),
the host's words, edges played on input pins, and back the pins' changes at their exact tick
instants (run), or the whole pipeline clock by clock (pipeline: scripts/timeline.py's page).

    python3 web/sim_web.py uart_tx          # an example, from the command line
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "test" / "shared"), str(ROOT / "sim" / "model"), str(ROOT / "scripts")]
from bench import Bench, EdgeScript     # noqa: E402

# name: program, the host's TX words, edges played (instant in ticks, pin, level), clocks, pull-ups,
# what to look at
EXAMPLES = {
    "uart_tx": dict(
        program="programs/uart/uart_tx.asm", words=[0x55, 0x0F], clocks=9500,
        note="115200 baud from 50 MHz: a bit is 434.03125 clocks. Every edge lands on its instant "
             "to the tick, with no drift; a clocked chip would round each bit to 434 or 435 clocks."),
    "ws2812": dict(
        program="programs/ws2812/ws2812.asm", words=[0x00FF, 0x8000, 0x0000], clocks=1600,
        note="WS2812 LEDs: 1.25 us a bit, its high time 0.4 or 0.8 us, placed in ticks."),
    "spi_master": dict(
        program="programs/spi/spi_master.asm", words=[0xA500, 0x3C00], clocks=600,
        note="SPI master, mode 0, 4 MHz: MOSI on pin 0, SCK on pin 1, CS_N on pin 2; a word's "
             "byte is in bits 15:8. MOSI and SCK are timed outputs: every edge on its tick."),
    "skew": dict(
        program="programs/skew/skew.asm", words=[], clocks=400,
        edges=[(20 * 256 + 37, 5, 1), (20 * 256 + 137, 4, 1), (60 * 256 + 200, 5, 0), (61 * 256 + 50, 4, 0)],
        note="Time measured: a rising edge reaches pin 5, then pin 4 100 ticks later; the falling "
             "one, 106 ticks later. Each word back is one edge: bit 15 the level, bits 14:0 the delay "
             "+ 255, in ticks (0x8163: rising, 100 ticks)."),
}


def run(source: str, words: list[int], clocks: int, edges: list | None = None, pullups: int = 0) -> dict:
    """Run `source` and return the pins' tick-exact changes, the RX words and any errors."""
    bench = Bench(n_sm=1, pullups=pullups)
    bench.load(0, source)
    if edges:
        steps: dict[int, dict[int, int]] = {}
        for t, pin, lv in sorted(edges):
            steps.setdefault(t, {})[pin] = lv
        first = {pin: 1 - lv for _, pin, lv in sorted(edges, reverse=True)}
        bench.add(EdgeScript([(0, first)] + sorted(steps.items())))
    bench.send(0, words)
    bench.start(1)
    bench.run(clocks)
    pins = {p: bench.ticks(p) for p in range(16) if len(bench.ticks(p)) > 1 or bench.wave(p).count("1")}
    return {"clocks": clocks, "pins": {str(p): v for p, v in pins.items()},
            "received": [f"0x{w:04x}" for w in bench.received[0]], "errors": bench.errors()}


def pipeline(source: str, words: list[int], clocks: int, edges: list | None = None,
             pullups: int = 0, name: str = "program.asm", back: str | None = None) -> str:
    """The same run as scripts/timeline.py's interactive page: every clock, the pipeline and pins."""
    import timeline
    trace = timeline.capture_trace(name, words, cycles=min(clocks, 50000), pullups=pullups,
                                   edges=[tuple(e) for e in edges or []], source=source)
    return timeline.render_html(trace, back=back)


def example(name: str) -> dict:
    ex = dict(EXAMPLES[name])
    ex["source"] = (ROOT / ex.pop("program")).read_text()
    return ex


if __name__ == "__main__":
    ex = example(sys.argv[1] if len(sys.argv) > 1 else "uart_tx")
    out = run(ex["source"], ex["words"], ex["clocks"], ex.get("edges"))
    print(json.dumps({k: (v if k != "pins" else {p: e[:8] for p, e in v.items()}) for k, v in out.items()}))
