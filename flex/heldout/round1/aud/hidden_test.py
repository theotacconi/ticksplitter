#!/usr/bin/env python3
"""Hidden test, held-out round 1: aud (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402

CK, SYNC, D0 = 0, 1, 2
PERIOD = 1280               # 100 ns in ticks
HOOK = None                 # validation only: called with the Judge before the test drives it


def messages():
    rng = random.Random("34469812 aud")
    return [(rng.choice((1, 2, 4, 8)), rng.getrandbits(32)) for _ in range(12)]


def level_at(changes, instant):
    lv = 0
    for t, v in changes:
        if t > instant:
            break
        lv = v
    return lv


def test(program: str) -> list[str]:
    ms = messages()
    j = Judge(program)
    if HOOK:
        HOOK(j)
    for n, a in ms:
        j.send([n, a >> 16, a & 0xFFFF])
    j.run(6000)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    ck = j.edges(CK)
    rises = [t for t, v in ck if v]
    if len(rises) < 40:
        return problems + [f"{len(rises)} rising edges of AUDCK"]
    for a, b in zip(rises, rises[1:]):
        if abs(b - a - PERIOD) > PERIOD // 100:
            problems.append(f"AUDCK period {(b - a) / 12.8:.2f} ns at {a}")
            break
    for (a, va), (b, _) in zip(ck, ck[1:]):
        if b - a < 512 and a >= rises[0]:
            problems.append(f"AUDCK {'high' if va else 'low'} for {(b - a) / 12.8:.2f} ns at {a}")
            break
    data = {p: j.edges(p) for p in range(SYNC, D0 + 4)}
    for p, es in data.items():
        for t, _ in es:
            if any(abs(t - r) < 128 for r in rises):
                problems.append(f"pin {p} changes {min(abs(t - r) for r in rises) / 12.8:.1f} ns from a rise of AUDCK")
                break
    samples = []
    for r in rises:
        nib = sum(level_at(data[D0 + i], r) << i for i in range(4))
        samples.append((level_at(data[SYNC], r), nib))
    want = []
    for n, a in ms:
        want += [(1, {1: 8, 2: 9, 4: 10, 8: 11}[n])] + [(0, a >> (4 * i) & 0xF) for i in range(n)]
    first = next((i for i, s in enumerate(samples) if s != (1, 3)), None)
    if first is None:
        return problems + ["no message on the pins"]
    got = samples[first:first + len(want)]
    if got != want:
        k = next(i for i, (x, y) in enumerate(zip(got + [None] * len(want), want)) if x != y)
        problems.append(f"cycle {k} of the messages: (nAUDSYNC, AUDATA) {got[k] if k < len(got) else None}, expected {want[k]}")
    if any(s != (1, 3) for s in samples[first + len(want):]):
        problems.append("after the messages, cycles other than idle (nAUDSYNC 1, AUDATA 0x3)")
    exp, prev = [], 0
    for n, a in ms:
        mask = (1 << (4 * n)) - 1
        prev = (prev & ~mask) | (a & mask)
        exp.append(prev)
    rows = j.decode({"audck": CK, "naudsync": SYNC, "audata3": D0 + 3, "audata2": D0 + 2,
                     "audata1": D0 + 1, "audata0": D0}, "aud", "aud")
    dec = [int(s, 16) for _, _, s in rows if re.fullmatch(r"0x[0-9A-F]{8}", s)]
    if dec != exp:
        problems.append(f"decoder addresses {[hex(x) for x in dec]}, expected {[hex(x) for x in exp]}")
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
