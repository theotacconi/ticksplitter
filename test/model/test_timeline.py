"""test_timeline.py - scripts/timeline.py, the viewer's data (scripts/runchart.py) and the browser's
run (web/sim_web.py) agree with the model: a transmitter's edges at their instants, a receiver's
words from played edges.

    python3 test/model/test_timeline.py
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "web")]
import runchart  # noqa: E402
import sim_web  # noqa: E402
import timeline  # noqa: E402

SKEW_EDGES = "5157 5 1; 5257 4 1; 15560 5 0; 15666 4 0"


class Timeline(unittest.TestCase):
    def test_uart_tx_edges_on_the_bit_grid(self):
        tr = timeline.capture_trace(ROOT / "programs/uart/uart_tx.asm", [0xD7])
        edges = tr.pin_edges[0]
        self.assertEqual(tr.late_count, 0)
        self.assertEqual(edges[1][0], 2048)                       # the start bit
        bit = 111112
        for t, _ in edges[2:]:
            self.assertEqual((t - 2048) % bit, 0)                 # every edge on the bit grid

    def test_parse_edges(self):
        self.assertEqual(timeline.parse_edges("15666 4 0; 5157,5,1\n5257 4 1 # comment"),
                         [(5157, 5, 1), (5257, 4, 1), (15666, 4, 0)])
        with self.assertRaises(ValueError):
            timeline.parse_edges("5157 5")

    def test_receiver_words_from_played_edges(self):
        tr = timeline.capture_trace(ROOT / "programs/skew/skew.asm", [],
                                    edges=timeline.parse_edges(SKEW_EDGES))
        self.assertEqual(tr.rx_words, [0x8163, 0x169])            # 100 ticks rising, 106 falling
        self.assertEqual(tr.pin_edges[5], [(5157, 1), (15560, 0)])

    def test_browser_run_and_viewer_page(self):
        ex = sim_web.example("skew")
        out = sim_web.trace(ex["source"], ex["words"], None, ex["edges"], name="skew.asm")
        self.assertEqual(out["received"], ["0x8163", "0x0169"])
        self.assertEqual(out["pins"]["5"], [(5157, 1), (15560, 0)])
        self.assertEqual((out["late"], out["errors"]), (0, []))
        d = out["data"]
        self.assertEqual(d["rx"], ["0x8163", "0x0169"])
        self.assertEqual(len(d["T"]), d["clocks"])
        self.assertEqual([p["pin"] for p in d["pins"] if p["input"]], [4, 5])
        tr = timeline.capture_trace(ROOT / "programs/uart/uart_tx.asm", [0x35], cycles=4000)
        page = timeline.render_html(tr)
        self.assertIn('<script id="ts-data" type="application/json">', page)
        self.assertEqual(page.count("<canvas"), 3)
        self.assertEqual(len(runchart.data(tr)["writes"]), 10)          # start, 8 bits, stop


if __name__ == "__main__":
    unittest.main()
