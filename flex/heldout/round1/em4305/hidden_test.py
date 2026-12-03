#!/usr/bin/env python3
"""Hidden test, held-out round 1: em4305 (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402

US = 12800                  # ticks per microsecond at 50 MHz
RF = 8 * US                 # one RF period, 125 kHz
NAMES = {1: "Login", 2: "Write word", 5: "Disable", 6: "Protect"}
HOOK = None                 # validation only: called with the Judge before the test drives it


def commands():
    rng = random.Random("34469812 em4305")
    return [(2, rng.randrange(16), rng.getrandbits(32)), (1, 0, rng.getrandbits(32)),
            (6, 0, rng.getrandbits(32)), (5, 0, 0xFFFFFFFF)]


def frame(code, addr, data):
    par = lambda bs: sum(bs) & 1
    c = [code >> 2 & 1, code >> 1 & 1, code & 1]
    bits = [0] + c + [par(c)]
    if code == 2:
        a = [addr >> i & 1 for i in range(4)] + [0, 0]
        bits += a + [par(a)]
    rows = [[data >> (31 - 8 * k - i) & 1 for i in range(8)] for k in range(4)]
    for r in rows:
        bits += r + [par(r)]
    return bits + [rows[0][i] ^ rows[1][i] ^ rows[2][i] ^ rows[3][i] for i in range(8)] + [0]


def test(program: str) -> list[str]:
    cs = commands()
    j = Judge(program)
    if HOOK:
        HOOK(j)
    for code, addr, data in cs:
        j.send([addr << 4 | code, data >> 16, data & 0xFFFF])
    per = (330 + 55 + 57 * 32) * RF
    j.run(int(len(cs) * per // 256) + 400 * RF // 256)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    e = j.edges(0)
    if not e:
        return problems + ["pin 0 never changes"]
    gaps = []                   # (start, end) of each field stop
    for (a, va), (b, _) in zip(e, e[1:]):
        if va == 0 and b - a > 6 * US:
            gaps.append((a, b))
        elif abs(b - a - 4 * US) > 0.04 * US:
            problems.append(f"pin 0 {'high' if va else 'low'} for {(b - a) / US:.3f} us at {a}: not a half period of 125 kHz")
            break
    ffs = [g for g in gaps if abs(g[1] - g[0] - 55 * RF) <= RF]
    if len(ffs) != len(cs):
        return problems + [f"{len(ffs)} first field stops (55 RF periods off), expected {len(cs)}"]
    used = set(ffs)
    for k, ((code, addr, data), (f0, s)) in enumerate(zip(cs, ffs)):
        bits = frame(code, addr, data)
        before = max([g[1] for g in gaps if g[1] <= f0] + [e[0][0] if e[0][1] else e[1][0]])
        if f0 - before < 319 * RF:
            problems.append(f"command {k}: the field on for {(f0 - before) / RF:.1f} RF periods before its first field stop")
        for i, b in enumerate(bits):
            w0 = s + 32 * i * RF
            inside = [g for g in gaps if w0 <= g[0] < w0 + 32 * RF]
            if b == 0:
                if len(inside) != 1 or abs(inside[0][0] - w0 - 16 * RF) > RF or abs(inside[0][1] - inside[0][0] - 16 * RF) > RF:
                    problems.append(f"command {k}, bit {i} (0): field stops {[((g[0] - w0) / RF, (g[1] - g[0]) / RF) for g in inside]} (start, length in RF periods)")
                    break
                used.add(inside[0])
            elif inside:
                problems.append(f"command {k}, bit {i} (1): a field stop")
                break
        end = s + 32 * len(bits) * RF
        nxt = min([g[0] for g in gaps if g[0] >= end] + [e[-1][0] if e[-1][0] > end else end])
        if nxt - end < 319 * RF:
            problems.append(f"command {k}: the field on for {(nxt - end) / RF:.1f} RF periods after its last bit")
    if set(gaps) - used:
        problems.append(f"{len(set(gaps) - used)} field stops outside the commands")
    rows = j.decode({"data": 0}, "em4305", "em4305", per_clock=1)
    got = []
    for _, _, s in rows:
        if s in ("Login", "Write word", "Disable", "Protect", "Read word", "Invalid"):
            got.append({"name": s, "data": [], "ok": 0, "bad": 0})
        elif not got:
            continue
        elif m := re.fullmatch(r"Addr: (\d+)", s):
            got[-1]["addr"] = int(m.group(1))
        elif m := re.fullmatch(r"Data: ([0-9A-F]+)", s):
            got[-1]["data"].append(int(m.group(1), 16))
        elif s in ("Row parity OK", "Column parity OK"):
            got[-1]["ok"] += 1
        elif s in ("Row parity failed", "Column parity failed", "Stop bit error"):
            got[-1]["bad"] += 1
    want = []
    for code, addr, data in cs:
        w = {"name": NAMES[code], "data": [data >> (24 - 8 * i) & 0xFF for i in range(4)],
             "ok": 7 if code == 2 else 6, "bad": 0}
        if code == 2:
            w["addr"] = addr
        want.append(w)
    if got != want:
        problems.append(f"decoder {got}, expected {want}")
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
