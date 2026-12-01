#!/usr/bin/env python3
"""estimate.py - the bugs left after each capture-recapture round (rounds.csv).

Chapman's estimator of the bugs there are, from the n1 and n2 confirmed bugs two teams found
apart and the m both found: N = (n1 + 1)(n2 + 1) / (m + 1) - 1, its variance
(n1 + 1)(n2 + 1)(n1 - m)(n2 - m) / ((m + 1)^2 (m + 2)), and a 95 % interval from Chao's
log-normal form (never below the bugs found). It assumes the teams hunt independently and every
bug is as easy to find for both: bugs that are hard for everyone make N an underestimate.

    python3 docs/capture/estimate.py
"""
import csv
import math
from pathlib import Path


def chapman(n1: int, n2: int, m: int) -> tuple[float, float, float]:
    """(estimate, low, high) of the bugs there are."""
    found = n1 + n2 - m
    n = (n1 + 1) * (n2 + 1) / (m + 1) - 1
    var = (n1 + 1) * (n2 + 1) * (n1 - m) * (n2 - m) / ((m + 1) ** 2 * (m + 2))
    unseen = n - found
    if unseen <= 0 or var == 0:
        return n, found, n
    c = math.exp(1.96 * math.sqrt(math.log(1 + var / unseen ** 2)))
    return n, found + unseen / c, found + unseen * c


if __name__ == "__main__":
    print("round  commit    A   B  both  found  estimated (95 %)      left")
    for r in csv.DictReader(open(Path(__file__).resolve().parent / "rounds.csv")):
        n1, n2, m = int(r["a"]), int(r["b"]), int(r["both"])
        n, lo, hi = chapman(n1, n2, m)
        found = n1 + n2 - m
        print(f"{r['round']:>5}  {r['commit']:8s} {n1:3d} {n2:3d} {m:5d} {found:6d}  "
              f"{n:6.1f} ({lo:5.1f}-{hi:5.1f})  {n - found:5.1f}")
