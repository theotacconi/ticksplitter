#!/usr/bin/env python3
"""draw.py - the held-out round's draw (PREREG.md, Draw): drand's quicknet beacon at round ROUND
ranks the pool's decoders by sha256(randomness + id); the first K are drawn.

    python3 flex/heldout/draw.py              # fetches the round (it exists from 2026-12-02 12:00 UTC)
    python3 flex/heldout/draw.py <randomness> # or from its value, to check a published draw offline
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

CHAIN = "52db9ba70e0cc0f6eaf7803dd07447a1f5477735fd3f661792ba94600c84e971"   # quicknet, 3 s a round
ROUND = 34469812                                                            # 2026-12-02 12:00:00 UTC
K = 8
POOL = [line.split()[0] for line in (Path(__file__).resolve().parent / "pool.txt").read_text().splitlines()]

if __name__ == "__main__":
    if len(sys.argv) > 1:
        rnd = sys.argv[1]
    else:
        with urllib.request.urlopen(f"https://api.drand.sh/{CHAIN}/public/{ROUND}", timeout=30) as r:
            beacon = json.load(r)
        assert beacon["round"] == ROUND, beacon
        rnd = beacon["randomness"]
    ranked = sorted(POOL, key=lambda d: hashlib.sha256((rnd + d).encode()).hexdigest())
    print(f"round {ROUND}, randomness {rnd}")
    print("drawn:\n" + "\n".join(ranked[:K]))
