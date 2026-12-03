#!/usr/bin/env python3
"""Hidden test, held-out round 1: sdcard_sd (TASK.md). python3 hidden_test.py solution.asm"""
import random
import re
import sys
import traceback
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "flex/heldout/judge.py").exists())
sys.path.insert(0, str(ROOT / "flex/heldout"))
from judge import Judge, JudgeError    # noqa: E402
from bench import Device               # noqa: E402

US = 12800                  # ticks per microsecond at 50 MHz
CLK, CMD = 0, 1
HOOK = None                 # validation only: called with the Judge before the test drives it


def crc7(bits):
    c = 0
    for b in bits:
        fb = (c >> 6 & 1) ^ b
        c = (c << 1 & 0x7F) ^ (0x09 if fb else 0)
    return c


def bits_of(v, n):
    return [v >> (n - 1 - i) & 1 for i in range(n)]


def token(head, idx, payload):
    b = [0, head] + bits_of(idx, 6) + bits_of(payload, 32)
    return b + bits_of(crc7(b), 7) + [1]


class Card(Device):
    """An SD memory card's CMD line from the Physical Layer Simplified Specification, in
    identification mode: it samples CMD on CLK's rising edges, checks each command's format and
    CRC7, and answers 2 to 64 cycles later, changing CMD 20 to 60 ns after CLK's falling edges."""

    def __init__(self, bench, rng):
        super().__init__()
        self.bench, self.rng = bench, rng
        self.rca = rng.randrange(1, 0x10000)
        self.cid, self.csd = rng.getrandbits(120), rng.getrandbits(120)
        self.prev = 0
        self.state, self.bits, self.app, self.acmd41 = "idle", [], False, 0
        self.rises = 0              # CLK rising edges so far
        self.first_start = None     # CLK rises with CMD high before the first command
        self.log = []               # (index, arg, response bits or None, start rise, end rise)
        self.resp, self.wait, self.i = None, 0, 0
        self.mine = set()           # instants of the card's CMD edges
        self.resp_end = None

    def tick(self, t, levels):
        clk, cmd = levels >> CLK & 1, levels >> CMD & 1
        if clk and not self.prev:
            self.rise(t, cmd)
        elif self.prev and not clk:
            self.fall(t)
        self.prev = clk

    def drive_at(self, t, level):
        inst = 256 * (t + 1) + self.rng.randrange(0, 256)
        self.edges.append((inst, CMD, level))
        self.mine.add(inst)

    def rise(self, t, cmd):
        self.rises += 1
        if self.state == "idle" and cmd == 0:
            if self.first_start is None:
                self.first_start = self.rises - 1
            self.state, self.bits, self.start = "cmd", [0], self.rises
        elif self.state == "cmd":
            self.bits.append(cmd)
            if len(self.bits) == 48:
                self.command(t)

    def command(self, t):
        b = self.bits
        idx = int("".join(map(str, b[2:8])), 2)
        arg = int("".join(map(str, b[8:40])), 2)
        self.state = "idle"
        if b[1] != 1 or b[47] != 1 or crc7(b[:40]) != int("".join(map(str, b[40:47])), 2):
            self.error(t, f"a command token with a bad transmission bit, end bit or CRC7: {''.join(map(str, b))}")
            self.log.append((idx, arg, None, self.start, self.rises))
            return
        app, self.app = self.app, False
        r = None
        if idx == 0:
            self.acmd41 = 0
        elif idx == 8:
            r = token(0, 8, arg & 0xFFF)
        elif idx == 55:
            r, self.app = token(0, 55, 0x120), True
        elif idx == 41 and app:
            ocr = 0x00FF8000 | ((0x80000000 | (arg & 0x40000000)) if self.acmd41 else 0)
            self.acmd41 += 1
            r = [0, 0] + [1] * 6 + bits_of(ocr, 32) + [1] * 8
        elif idx in (2, 9) and (idx == 2 or arg >> 16 == self.rca):
            reg = self.cid if idx == 2 else self.csd
            r = [0, 0] + [1] * 6 + bits_of(reg, 120) + bits_of(crc7(bits_of(reg, 120)), 7) + [1]
        elif idx == 3:
            r = token(0, 3, self.rca << 16 | 0x0500)
        elif idx == 13 and arg >> 16 == self.rca:
            r = token(0, 13, 0x00000700)
        self.log.append((idx, arg, r, self.start, self.rises))
        if r:
            self.resp, self.wait, self.i, self.state = r, self.rng.randrange(2, 65), 0, "wait"

    def fall(self, t):
        if self.state == "wait":
            self.wait -= 1
            if self.wait == 0:
                self.state = "send"
                self.drive_at(t, 0)
                self.i = 1
        elif self.state == "send":
            if self.i < len(self.resp):
                self.drive_at(t, self.resp[self.i])
                self.i += 1
            else:
                self.drive_at(t, None)
                self.log[-1] = self.log[-1] + (self.rises,)
                self.state = "idle"


def test(program: str) -> list[str]:
    rng = random.Random("34469812 sdcard_sd")
    j = Judge(program, pullups=1 << CMD)
    card = j.bench.add(Card(j.bench, rng))
    if HOOK:
        HOOK(j)
    rca = card.rca
    cmds = [(0, 0, 0), (8, 1, 0x1AA), (55, 1, 0), (41, 1, 0x40FF8000), (55, 1, 0), (41, 1, 0x40FF8000),
            (2, 2, 0), (3, 1, 0), (9, 2, rca << 16), (13, 1, rca << 16), (13, 1, (rca ^ 0x5A5A) << 16)]
    for idx, rl, arg in cmds:
        j.send([rl << 8 | idx, arg >> 16, arg & 0xFFFF])
    want_words = 3 + 3 + 3 + 3 + 3 + 9 + 3 + 9 + 3 + 1
    j.run(400_000, until=lambda: len(j.received) >= want_words)
    j.run(5000)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    seen = [(i, a) for i, a, *_ in card.log]
    if seen != [(i, a) for i, _, a in cmds]:
        problems.append(f"the card saw {[(i, hex(a)) for i, a in seen]}")
    want = []
    for (idx, rl, arg), entry in zip(cmds, card.log):
        if rl:
            r = entry[2]
            if r is None:
                want.append(0xFFFF)
            else:
                r = r + [0] * (-len(r) % 16)
                want += [int("".join(map(str, r[k:k + 16])), 2) for k in range(0, len(r), 16)]
    if j.received != want:
        problems.append(f"pushed {[hex(w) for w in j.received]}, expected {[hex(w) for w in want]}")
    # timing
    clk = j.edges(CLK)
    for (a, va), (b, _) in zip(clk, clk[1:]):
        if b - a < US:
            problems.append(f"CLK {'high' if va else 'low'} for {(b - a) / US:.3f} us at {a}")
            break
    rises = [t for t, v in clk if v]
    for a, b in zip(rises, rises[1:]):
        if b - a < 2.5 * US - 1:
            problems.append(f"CLK period {(b - a) / US:.3f} us at {a}: above 400 kHz")
            break
    for _, _, _, s, e, *_ in card.log:
        for a, b in zip(rises[s - 1:e - 1], rises[s:e]):
            if b - a > 10 * US:
                problems.append(f"CLK period {(b - a) / US:.3f} us within a command: below 100 kHz")
                break
    if card.first_start is None or card.first_start < 74:
        problems.append(f"{card.first_start} CLK cycles before the first command, at least 74 needed")
    prev_end = None
    for idx, arg, r, s, e, *rest in card.log:
        if prev_end is not None and s - prev_end - 1 < 8:
            problems.append(f"CMD{idx}: {s - prev_end - 1} cycles after the previous exchange, at least 8")
        prev_end = rest[0] if rest else e
    for t, v in j.edges(CMD):
        if t in card.mine:
            continue
        lv = next((x for u, x in reversed(clk) if u <= t), 0)
        near = min((abs(u - t) for u, _ in clk), default=10 ** 9)
        if lv or near < 640:
            problems.append(f"the host changes CMD at {t}, {near / US * 1000:.0f} ns from a CLK edge, CLK {lv}")
            break
    rows = j.decode({"cmd": CMD, "clk": CLK}, "sdcard_sd", "sdcard_sd", per_clock=1)
    got, arg = [], None
    for _, _, s in rows:
        if m := re.match(r"Argument: (0x[0-9a-f]+)", s):
            arg = int(m.group(1), 16)
        elif m := re.match(r"A?CMD(\d+) \(", s):
            got.append((int(m.group(1)), arg))
    if got != [(i, a) for i, _, a in cmds]:
        problems.append(f"decoder commands {[(i, hex(a or 0)) for i, a in got]}")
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
