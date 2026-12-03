#!/usr/bin/env python3
"""Hidden test, held-out round 1: am230x (TASK.md). python3 hidden_test.py solution.asm"""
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
SDA = 0
HOOK = None                 # validation only: called with the Judge before the test drives it


class Sensor(Device):
    """An AM2302 from its datasheet: after a start signal of at least 0.8 ms, its answer, every
    time drawn within its range; it checks that nobody else pulls SDA low meanwhile."""

    def __init__(self, bench, rng, readings):
        super().__init__()
        self.bench, self.rng, self.readings = bench, rng, list(readings)
        self.low_since = None
        self.lows = []              # the sensor's own low intervals, (from, to) in ticks
        self.end = None
        self.starts = []            # (fall, release) of each start signal it answered
        self.high_driven = False

    def u(self, lo, hi):
        return int(self.rng.uniform(lo, hi) * US)

    def tick(self, t, levels):
        now = 256 * t
        out, oe = self.bench.chip.pins
        driven_high = oe & out & 1 or any(p == SDA and v and o for _, p, v, o in self.bench.chip.edges_out)
        if driven_high and not self.high_driven:
            self.high_driven = True
            self.error(t, "the chip drives SDA high: it must be open drain")
        lv = levels >> SDA & 1
        ticks = self.bench.ticks(SDA)
        if self.end is not None:
            if now <= self.end:
                mine = any(a - 1 <= now <= b + 1 for a, b in self.lows)
                if lv == 0 and not mine:
                    self.error(t, "SDA held low by the chip during the sensor's answer")
                return
            self.end = None
        if lv == 0 and self.low_since is None:
            self.low_since = ticks[-1][0] if ticks else now
        elif lv == 1 and self.low_since is not None:
            rel = ticks[-1][0]
            if rel - self.low_since >= 800 * US and self.readings:
                self.answer(rel, self.readings.pop(0))
                self.starts.append((self.low_since, rel))
            self.low_since = None

    def answer(self, rel, data):
        s = max(rel + self.u(20, 200), 256 * (self.bench.t + 2))
        bits = [data >> (39 - i) & 1 for i in range(40)]
        seq = [(self.u(75, 85), self.u(75, 85))]
        seq += [(self.u(48, 55), self.u(68, 75) if b else self.u(22, 30)) for b in bits]
        seq += [(self.u(45, 55), 0)]
        for low, high in seq:
            self.edges.append((s, SDA, 0))
            self.edges.append((s + low, SDA, None))
            self.lows.append((s, s + low))
            s += low + high
        self.end = s


def readings():
    rng = random.Random("34469812 am230x")
    out = []
    for _ in range(3):
        h = rng.randrange(0, 1001)
        tc = rng.randrange(-400, 801)
        t16 = (0x8000 | -tc) if tc < 0 else tc
        b = [h >> 8, h & 0xFF, t16 >> 8, t16 & 0xFF]
        out.append(sum(x << (32 - 8 * i) for i, x in enumerate(b)) | (sum(b) & 0xFF))
    return out


def test(program: str) -> list[str]:
    rs = readings()
    j = Judge(program, pullups=1 << SDA)
    sensor = j.bench.add(Sensor(j.bench, random.Random("34469812 am230x timing"), rs))
    if HOOK:
        HOOK(j)
    problems = []
    for k, r in enumerate(rs):
        j.send([0])
        j.run(30 * 50000, until=lambda: len(j.received) >= 3 * (k + 1))
        j.run(50000)
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    want = [w for r in rs for w in (r >> 24, r >> 8 & 0xFFFF, r & 0xFF)]
    if j.received != want:
        problems.append(f"pushed {[hex(w) for w in j.received]}, expected {[hex(w) for w in want]}")
    if len(sensor.starts) != len(rs):
        problems.append(f"the sensor saw {len(sensor.starts)} start signals of at least 0.8 ms, expected {len(rs)}")
    for a, b in sensor.starts:
        if not 1000 * US <= b - a <= 20000 * US:
            problems.append(f"start signal of {(b - a) / US:.1f} us at {a}")
    rows = j.decode({"sda": SDA}, "am230x", "am230x=byte", per_clock=1)
    got = [int(m.group(1), 16) for _, _, s in rows if (m := re.match(r"Byte: (0x[0-9a-f]+)", s))]
    want_b = [r >> (32 - 8 * i) & 0xFF for r in rs for i in range(5)]
    if got != want_b:
        problems.append(f"decoder bytes {[hex(x) for x in got]}, expected {[hex(x) for x in want_b]}")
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
