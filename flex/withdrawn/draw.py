#!/usr/bin/env python3
"""draw.py - the held-out round's draw (PREREG.md, Draw): drand's quicknet beacon at round
ROUND ranks the pool by sha256(randomness + name); the first K are drawn.

    python3 flex/draw.py              # fetches the round (it exists from 2026-12-01 18:00 UTC)
    python3 flex/draw.py <randomness> # or from its value, to check a published draw offline
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

CHAIN = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"   # quicknet, 3 s a round
ROUND = 34448212                                                            # 2026-12-01 18:00:00 UTC
K = 5
POOL = (Path(__file__).resolve().parent / "pool.txt").read_text().split()


def randomness() -> str:
    if len(sys.argv) > 1:
        return sys.argv[1]
    with urllib.request.urlopen(f"https://api.drand.sh/{CHAIN}/public/{ROUND}", timeout=30) as r:
        beacon = json.load(r)
    assert beacon["round"] == ROUND, beacon
    return beacon["randomness"]


if __name__ == "__main__":
    rnd = randomness()
    ranked = sorted(POOL, key=lambda name: hashlib.sha256((rnd + name).encode()).hexdigest())
    print(f"round {ROUND}, randomness {rnd}")
    print("drawn:", " ".join(ranked[:K]))
