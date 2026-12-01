#!/usr/bin/env python3
"""tick_in (src/tick_in.v) on the tick line's model (src/tick_line.v), in Icarus: every edge at the
pin comes out exactly once, in order, and the time it gives (the bank's freezing edge minus
k + 1.5 taps) is within half a tap of the true one. Taps of the fast, typical and slow corners
(routed, G1); edges far apart and edges in consecutive halves.

    python3 test/tick/test_tick.py
"""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(os.environ.get("TS_SRC", ROOT / "src"))       # or a mutated copy (test/lockstep/mutation.py)
CORNERS = {"fast": 0.0458, "typ": 0.0683, "slow": 0.1086}


def run(tap: float, min_gap: float, span: float, n: int, seed: int) -> tuple[list, list]:
    with tempfile.TemporaryDirectory() as d:
        out, vvp = Path(d) / "log.txt", Path(d) / "tb.vvp"
        defs = {"TAP": tap, "MIN_GAP": min_gap, "SPAN": span, "NEDGES": n, "SEED": seed, "OUT": f'"{out}"'}
        subprocess.run(["iverilog", "-g2005", "-o", str(vvp), *[f"-D{k}={v}" for k, v in defs.items()],
                        str(SRC / "tick_line.v"), str(SRC / "tick_in.v"),
                        str(Path(__file__).with_name("tb_tick.v"))], check=True)
        subprocess.run(["vvp", "-n", str(vvp)], check=True, capture_output=True)
        rows = [line.split() for line in out.read_text().splitlines()]
    edges = [float(r[1]) for r in rows if r[0] == "E"]
    events = [(float(r[1]), int(r[2])) for r in rows if r[0] == "V"]
    return edges, events


class TickIn(unittest.TestCase):
    def check(self, min_gap: float, span: float, seed: int) -> None:
        for corner, tap in CORNERS.items():
            with self.subTest(corner=corner):
                edges, events = run(tap, min_gap, span, 400, seed)
                self.assertEqual(len(events), len(edges))
                worst = max(abs((close - (k + 1.5) * tap) - te) for te, (close, k) in zip(edges, events))
                self.assertLessEqual(worst, tap / 2 + 1e-4, f"{corner}: worst error {worst * 1000:.1f} ps")

    def test_far_apart(self):
        self.check(min_gap=11.0, span=60.0, seed=1)

    def test_consecutive_halves(self):
        self.check(min_gap=10.6, span=3.0, seed=2)


if __name__ == "__main__":
    unittest.main()
