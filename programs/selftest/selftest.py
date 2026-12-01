"""selftest.py - the host's side of selftest.asm: the program for a pin, and a fit of its words.

A run gives 128 words, rise and fall of the pair k at fraction f0 + k; the runs at f0 = 0, 64,
128 and 192 give all 256.
For each polarity the fit is delay(f) = latency + scale * f + residual(f) over the fractions, in
ticks: the latency is the output's and the input's together (one pad, both directions), the
scale the placer's gain against the reference (1: calibrated) less the input line's, the
residual their INL.
"""
from __future__ import annotations

import re
from pathlib import Path

SOURCE = (Path(__file__).resolve().parent / "selftest.asm").read_text()
BIDIR = range(8)                       # pins whose output and input are one pad (HOST.md)
RUNS = (0, 64, 128, 192)               # X: the first fraction of each run


def for_pin(pin: int) -> str:
    """selftest.asm on `pin` instead of pin 0."""
    return re.sub(r"(?m)^(\.tick_a|\.timed_out|\.set_pins) 0\b", rf"\g<1> {pin}", SOURCE)


def delays(runs: dict[int, list[int]]) -> dict[str, list[int]]:
    """{'rise': [delay at f for f in 0..255], 'fall': ...} in ticks, from {f0: 128 words}."""
    out: dict[str, list[int]] = {"rise": [0] * 256, "fall": [0] * 256}
    for f0, words in runs.items():
        assert len(words) == 128, (f0, len(words))
        for k in range(64):
            out["rise"][f0 + k], out["fall"][f0 + k] = words[2 * k] - 256, words[2 * k + 1] - 256
    return out


def fit(ys: list[int]) -> tuple[float, float, list[float]]:
    """(latency, scale, residuals) of the delays at fractions 0..255."""
    my = sum(ys) / 256
    b = sum((x - 127.5) * (y - my) for x, y in enumerate(ys)) / sum((x - 127.5) ** 2 for x in range(256))
    a = my - b * 127.5
    return a, 1 + b, [y - a - b * x for x, y in enumerate(ys)]
