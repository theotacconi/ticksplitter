#!/usr/bin/env python3
"""draw.py - the learner's blind round's draw (PREREG.md, Draw): drand's quicknet beacon at
round ROUND ranks the pool's recordings by sha256(randomness + path); the first K are drawn.

    python3 flex/learn/draw.py              # fetches the round (it exists from 2026-12-01 21:00 UTC)
    python3 flex/learn/draw.py <randomness> # or from its value, to check a published draw offline
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

CHAIN = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"   # quicknet, 3 s a round
ROUND = 34451812                                                            # 2026-12-01 21:00:00 UTC
K = 10
POOL = [line.split()[0] for line in (Path(__file__).resolve().parent / "pool.txt").read_text().splitlines()]

if __name__ == "__main__":
    if len(sys.argv) > 1:
        rnd = sys.argv[1]
    else:
        with urllib.request.urlopen(f"https://api.drand.sh/{CHAIN}/public/{ROUND}", timeout=30) as r:
            beacon = json.load(r)
        assert beacon["round"] == ROUND, beacon
        rnd = beacon["randomness"]
    ranked = sorted(POOL, key=lambda path: hashlib.sha256((rnd + path).encode()).hexdigest())
    print(f"round {ROUND}, randomness {rnd}")
    print("drawn:\n" + "\n".join(ranked[:K]))
