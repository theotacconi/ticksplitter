#!/usr/bin/env python3
"""Hidden test, held-out round 1: ir_rc5 (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402

US = 12800                  # ticks per microsecond at 50 MHz
ENV, LED = 0, 1
HALF = 888.889 * US         # 32 carrier periods
CARRIER = 27.7778 * US      # 36 kHz
REPEAT = 113778 * US        # 4096 carrier periods
HOOK = None                 # validation only: called with the Judge before the test drives it


def frames():
    rng = random.Random("34469812 ir_rc5")
    return [(0, rng.randrange(32), rng.randrange(64)), (1, rng.randrange(32), rng.randrange(64))]


def test(program: str) -> list[str]:
    fs = frames()
    j = Judge(program, pullups=1 << ENV)      # a receiver module's output has a pull-up
    if HOOK:
        HOOK(j)
    j.send([tg << 11 | a << 6 | c for tg, a, c in fs])
    j.run(int((REPEAT + 30000 * US) // 256) + 5000)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    env = [(t, v) for t, v in j.edges(ENV)]
    # frames: the envelope's edges, apart by more than 10 ms between frames
    groups = []
    for t, v in env:
        if v == 0 and (not groups or t - groups[-1][-1][0] > 10000 * US):
            groups.append([])
        if groups:
            groups[-1].append((t, v))
    if len(groups) != 2:
        return problems + [f"{len(groups)} frames on pin 0, expected 2"]
    if abs(groups[1][0][0] - groups[0][0][0] - REPEAT) > 0.01 * REPEAT:
        problems.append(f"frames {(groups[1][0][0] - groups[0][0][0]) / US / 1000:.3f} ms apart, expected 113.778")
    led = j.edges(LED)
    for g in groups:
        for (a, va), (b, _) in zip(g, g[1:]):
            d = b - a
            if not any(abs(d - k * HALF) <= 0.01 * k * HALF for k in (1, 2)):
                problems.append(f"pin 0 {'low' if va == 0 else 'high'} for {d / US:.1f} us at {a}")
            if va == 0:                         # a burst
                k = 1 if d < 1.5 * HALF else 2
                problems += burst(led, a, b, 32 * k)
    # no carrier while the envelope is high
    lows = [(a, b) for g in groups for (a, va), (b, _) in zip(g, g[1:]) if va == 0]
    for t, v in led:
        if v and not any(a <= t < b for a, b in lows):
            problems.append(f"pin 1 rises at {t}, outside a burst")
            break
    rows = j.decode({"ir": ENV}, "ir_rc5", "ir_rc5=address:command:togglebit-0:togglebit-1", per_clock=1)
    got = []
    for _, _, s in rows:
        if m := re.match(r"Togglebit: (\d)", s):
            got.append([int(m.group(1))])
        elif (m := re.match(r"Address: (\d+)", s)) and got:
            got[-1].append(int(m.group(1)))
        elif (m := re.match(r"Command: (\d+)", s)) and got:
            got[-1].append(int(m.group(1)))
    if [tuple(x) for x in got] != fs:
        problems.append(f"decoder (toggle, address, command): {got}, expected {fs}")
    return problems


def burst(led, a, b, pulses):
    """The carrier on pin 1 while pin 0 is low from a to b."""
    e = [(t, v) for t, v in led if a <= t <= b]
    rises = [t for t, v in e if v]
    out = []
    if len(rises) != pulses:
        return [f"burst at {a}: {len(rises)} pulses, expected {pulses}"]
    if not 0 <= rises[0] - a <= US:
        out.append(f"burst at {a}: first pulse {(rises[0] - a) / US:.3f} us after pin 0 falls")
    if e[-1][1] != 0:
        out.append(f"burst at {a}: pin 1 still high when pin 0 rises")
    for r0, r1 in zip(rises, rises[1:]):
        if abs(r1 - r0 - CARRIER) > 0.01 * CARRIER:
            out.append(f"burst at {a}: carrier period {(r1 - r0) / US:.3f} us")
            break
    for r in rises:
        fall = next((t for t, v in e if t > r and not v), None)
        if fall is None or not 0.25 * CARRIER <= fall - r <= 0.33 * CARRIER:
            out.append(f"burst at {a}: pulse at {r} high {((fall or r) - r) / US:.3f} us")
            break
    return out


def main() -> None:
    try:
        problems = test(Path(sys.argv[1]).read_text())
    except Exception:
        problems = ["the test could not run the program:\n" + traceback.format_exc()]
    print("PASS" if not problems else "FAIL\n" + "\n".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
