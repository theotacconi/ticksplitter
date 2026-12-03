#!/usr/bin/env python3
"""Hidden test, held-out round 1: dmx512 (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402

US = 12800                  # ticks per microsecond at 50 MHz
BIT = 4 * US
HOOK = None                 # validation only: called with the Judge before the test drives it


def packets():
    rng = random.Random("34469812 dmx512")
    return [(rng.randrange(256), [rng.randrange(256) for _ in range(n)]) for n in (5, 24, 512)]


def test(program: str) -> list[str]:
    ps = packets()
    j = Judge(program)
    if HOOK:
        HOOK(j)
    for sc, slots in ps:
        j.send([len(slots), sc] + slots)
    total = sum(250 + 44 * (len(s) + 1) for _, s in ps) * US
    j.run(int(total // 256) + 4 * 50000)            # and 4 ms more
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    e = j.edges(0)
    level = lambda x: next((v for t, v in reversed(e) if t <= x), 0)
    got, breaks, i = [], [], 0
    while i < len(e):
        t, v = e[i]
        if v == 0 and i + 1 < len(e) and e[i + 1][0] - t >= 88 * US:          # a break
            b0, b1 = t, e[i + 1][0]
            if not 92 * US <= b1 - b0 <= 1_000_000 * US:
                problems.append(f"break of {(b1 - b0) / US:.1f} us at {b0}")
            breaks.append(b0)
            i += 2
            if i >= len(e):
                problems.append(f"nothing after the break at {b0}")
                break
            if e[i][0] - b1 < 12 * US:
                problems.append(f"mark after break of {(e[i][0] - b1) / US:.2f} us at {b1}")
            got.append([])
            continue
        if v == 0 and got:                                                     # a slot
            s = t
            bits = [level(s + (k + 0.5) * BIT) for k in range(11)]
            if bits[0] != 0 or bits[9:] != [1, 1]:
                problems.append(f"slot at {s}: start and stop bits {bits[0]} {bits[9:]}")
            got[-1].append(sum(b << k for k, b in enumerate(bits[1:9])))
            i += 1
            while i < len(e) and e[i][0] < s + 9.5 * BIT:
                k = round((e[i][0] - s) / BIT)
                if abs(e[i][0] - s - k * BIT) > 0.02 * k * BIT + 1:
                    problems.append(f"slot at {s}: an edge {(e[i][0] - s) / US:.3f} us in, not within 2 % of bit {k}")
                i += 1
            continue
        if v == 0:
            problems.append(f"the line falls at {t} before any break")
        i += 1
    want = [[sc] + slots for sc, slots in ps]
    if got != want:
        problems.append(f"on the pin: {len(got)} packets of {[len(g) for g in got]} slots; "
                        f"expected {[len(w) for w in want]}" if [len(g) for g in got] != [len(w) for w in want]
                        else "on the pin: slot values differ from the host's")
    for a, b in zip(breaks, breaks[1:]):
        if b - a < 1204 * US:
            problems.append(f"breaks {(b - a) / US:.1f} us apart at {a}")
    # sigrok's decoder loses a packet's break after fewer than 512 slots, so each packet is
    # decoded from its own stretch of the recording, from 20 us before its break to the next
    dec = []
    ends = breaks[1:] + [256 * j.bench.t]
    for b, end in zip(breaks, ends):
        rows = window(j, b - 20 * US, end - US).decode({"dmx": 0}, "dmx512", "dmx512=break:data", per_clock=1)
        vals = [int(m.group(1)) for _, _, s in rows if (m := re.match(r"(\d+) / 0x", s))]
        if "Break" in [s for _, _, s in rows]:
            dec.append(vals)
    dec = [d[:len(w)] for d, w in zip(dec, want)]
    if dec != want or len(dec) != len(want):
        problems.append("sigrok's decoder reads other values: " +
                        "; ".join(f"packet {k}: {d[:8]}... expected {w[:8]}..." for k, (d, w) in enumerate(zip(dec, want)) if d != w)
                        + ("" if len(dec) == len(want) else f" ({len(dec)} packets)"))
    return problems


class Window:
    """The bench's recording from `start` to `end` (ticks), as Judge.session reads it."""

    def __init__(self, bench, start, end):
        self.b, self.start, self.end = bench, start, end
        self.t = (end - start) // 256
        lv = 0
        for t, v in bench.ticks(0):
            if t <= start:
                lv = v
        self.trace = [lv]

    def ticks(self, pin):
        return [(t - self.start, v) for t, v in self.b.ticks(pin) if self.start < t < self.end]


def window(j, start, end):
    w = Judge.__new__(Judge)
    w.bench = Window(j.bench, start, end)
    return w


def main() -> None:
    try:
        problems = test(Path(sys.argv[1]).read_text())
    except Exception:
        problems = ["the test could not run the program:\n" + traceback.format_exc()]
    print("PASS" if not problems else "FAIL\n" + "\n".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
