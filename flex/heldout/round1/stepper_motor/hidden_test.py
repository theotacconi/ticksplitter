#!/usr/bin/env python3
"""Hidden test, held-out round 1: stepper_motor (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402

US = 12800                  # ticks per microsecond at 50 MHz
STEP, DIR = 0, 1
HOOK = None                 # validation only: called with the Judge before the test drives it


def moves():
    rng = random.Random("34469812 stepper_motor")
    out = []
    for k in range(6):
        p = rng.choice([51200, rng.randrange(51201, 400_000), rng.randrange(400_000, 3_000_000)])
        n = rng.randrange(1, 13)
        out.append((max(n, 2) if k == 3 else n, rng.randrange(2), p))   # 4 is queued during 3
    return out


def words(m):
    n, d, p = m
    return [n, d, p >> 16, p & 0xFFFF]


def level_at(changes, instant, initial=0):
    lv = initial
    for t, v in changes:
        if t > instant:
            break
        lv = v
    return lv


def test(program: str) -> list[str]:
    ms = moves()
    j = Judge(program)
    if HOOK:
        HOOK(j)
    first, second = ms[:3], ms[3:]
    for m in first:
        j.send(words(m))
    rises = lambda: [t for t, v in j.edges(STEP) if v]
    n1 = sum(m[0] for m in first)
    limit = sum(m[0] * m[2] for m in ms) // 256 + 20000
    j.run(limit, until=lambda: len(rises()) >= n1)
    j.run(2500)                                     # 50 us idle: the next moves arrive later
    for m in second:
        j.send(words(m))
    n = sum(m[0] for m in ms)
    j.run(limit, until=lambda: len(rises()) >= n)
    j.run(max(m[2] for m in ms) // 256 + 500)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    r = rises()
    if len(r) != n:
        return problems + [f"{len(r)} steps, expected {n}"]
    # which move each step belongs to, and whether its gap to the previous step is fixed
    owner, fixed = [], []
    for k, (cnt, d, p) in enumerate(ms):
        for i in range(cnt):
            owner.append(k)
            fixed.append(not (i == 0 and k in (0, 3)))    # moves 0 and 3 start after a wait
    for i in range(1, n):
        if fixed[i]:
            p = ms[owner[i]][2]
            if abs(r[i] - r[i - 1] - p) > 2:
                problems.append(f"step {i}: {r[i] - r[i - 1]} ticks after the previous, expected {p}")
    edges = j.edges(STEP)
    for i, (t, v) in enumerate(edges):
        if i + 1 < len(edges) and edges[i + 1][0] - t < 1.9 * US:
            problems.append(f"STEP {'high' if v else 'low'} for {(edges[i + 1][0] - t) / US:.3f} us at {t}")
    dir_edges = j.edges(DIR)
    for i, t in enumerate(r):
        want = ms[owner[i]][1]
        if level_at(dir_edges, t) != want:
            problems.append(f"step {i}: DIR {1 - want}, expected {want}")
        near = [e for e, _ in dir_edges if t - 650 * US // 1000 < e <= t + 650 * US // 1000]
        if near:
            problems.append(f"step {i}: DIR changes {(near[0] - t) / US:+.3f} us from STEP's rise")
    # the decoder
    rows = j.decode({"step": STEP, "dir": DIR}, "stepper_motor", "stepper_motor")
    pos = [int(m.group(1)) for _, _, s in rows if (m := re.fullmatch(r"(-?\d+) steps", s))]
    speed = [float(m.group(1)) for _, _, s in rows if (m := re.fullmatch(r"(-?\d+) steps/s", s))]
    want_pos, p = [], 0
    for i in range(n - 1):
        p += 1 if ms[owner[i]][1] else -1
        want_pos.append(p)
    if pos != want_pos:
        problems.append(f"decoder positions {pos}, expected {want_pos}")
    if len(speed) != n - 1:
        problems.append(f"decoder: {len(speed)} speeds, expected {n - 1}")
    else:
        for i in range(1, n):
            if fixed[i]:
                want = 12.8e9 / ms[owner[i]][2]
                if abs(speed[i - 1] - want) > 0.005 * want:
                    problems.append(f"step {i}: decoder speed {speed[i - 1]}, expected {want:.1f}")
    return problems


def main() -> None:
    try:
        problems = test(Path(sys.argv[1]).read_text())
    except Exception:
        problems = ["the test could not run the program:\n" + traceback.format_exc()]
    print("PASS" if not problems else "FAIL\n" + "\n".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
