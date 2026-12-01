#!/usr/bin/env python3
"""selftest_run.py - programs/selftest on the board: on each pio pin, the chip places an edge at
every fraction of a clock, both polarities, and times it back on the same pad (no wire but the
pad's own; the Pico's pins are inputs throughout). Per pin and polarity: the latency (the
output's and the input's together), the scale against the fraction (1: the placer and the input
line agree), and the worst residual off that line.

    python3 board/selftest_run.py              # the Pico on /dev/ttyACM0, pio 0-7
    python3 board/selftest_run.py 0 5          # some pins
    python3 board/selftest_run.py --model      # the Python model: latency 0, scale 1, a tick
    python3 board/selftest_run.py --json .scratch/selftest.json    # and the delays, for
                                               # test/silicon/compare.py
    python3 board/selftest_run.py --words out.txt  # fit what rp2350/selftest_pins.py printed

Nothing else is written.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from board import Board, Model, Serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "programs" / "selftest"))
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL, REF_FALL, REF_RISE, STATUS        # noqa: E402
from host import Host                                    # noqa: E402
from loopback import release                             # noqa: E402
from peripherals import CLK                              # noqa: E402
from selftest import BIDIR, RUNS, delays, fit, for_pin   # noqa: E402


def run(host: Host, pin: int) -> dict[str, list[int]]:
    """The delays of a pin's edges, by polarity and fraction, in ticks."""
    runs = {}
    for f0 in RUNS:
        host.write(0, CTRL, 0x10)
        host.load(0, assemble(for_pin(pin)), x=f0)
        host.start(0b01)
        if not host.wait_rx(0, 128, 20000):
            raise SystemExit(f"pio {pin}: {host.rx_level(0)} of 128 words")
        runs[f0] = host.drain(0)
        if host.read(0, STATUS)[0] & 0xC0:
            raise SystemExit(f"pio {pin}: late or overrun (STATUS {host.read(0, STATUS)[0]:#06x})")
    release(host)                                        # the pad an input again
    return delays(runs)


def show(pin: int, delays: dict[str, list[int]], tick_ns: float) -> None:
    """A pin's row for each polarity: latency, scale, worst residual."""
    for name, ys in delays.items():
        lat, scale, res = fit(ys)
        worst = max(range(256), key=lambda f: abs(res[f]))
        print(f"  {pin:3d}  {name}  {lat * tick_ns:6.2f} ns  {scale:7.4f}  "
              f"{res[worst] * tick_ns:+6.2f} ns at f = {worst}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("pins", nargs="*", type=int, default=list(BIDIR))
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="the bridge's SCLK")
    ap.add_argument("--model", action="store_true", help="the Python model, not the Pico")
    ap.add_argument("--json", type=Path, help="write REF and every pin's delays (ticks) there")
    ap.add_argument("--words", type=Path, help="the RP2350's runs (rp2350/selftest_pins.py), no board")
    args = ap.parse_args()
    tick_ns = 1e9 / CLK / 256
    if args.words:                                       # the pins' lines, then power_on's REF line
        out = {"delays": {}}
        lines = [json.loads(line) for line in args.words.read_text().splitlines() if line.startswith("{")]
        for r in lines:
            if "pin" in r:
                out["delays"][r["pin"]] = delays({int(x): w for x, w in r["runs"].items()})
            else:
                out |= r
        tick_ns = 1e9 / out.get("clock_hz", CLK) / 256
        print(f"  pin  edge   latency    scale   residual (a tick {tick_ns * 1e3:.0f} ps)")
        for pin, d in out["delays"].items():
            show(pin, d, tick_ns)
        if args.json:
            args.json.write_text(json.dumps(out, indent=1))
        return 0
    board = Board(Model() if args.model else Serial(args.port), args.hz)
    if not args.model:
        board.port.ask("x")                              # the Pico's pins: inputs
    host = Host(board)
    print(f"  pin  edge   latency    scale   residual (a tick {tick_ns * 1e3:.0f} ps)")
    out = {"clock_hz": CLK, "ref_rise": host.read(0, REF_RISE)[0], "ref_fall": host.read(0, REF_FALL)[0],
           "delays": {}}
    try:
        for pin in args.pins:
            out["delays"][pin] = run(host, pin)
            show(pin, out["delays"][pin], tick_ns)
    finally:
        release(host)
        if not args.model:
            board.port.ask("x")
    if args.json:
        args.json.write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
