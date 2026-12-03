#!/usr/bin/env python3
"""Hidden test, held-out round 1: ac97 (TASK.md). python3 hidden_test.py solution.asm"""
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
BCLK, SYNC, SDO, SDI, RST = 0, 1, 2, 3, 4
HOOK = None                 # validation only: called with the Judge before the test drives it


class Level:
    """A pin's level at increasing instants, from the bench's changes."""

    def __init__(self, bench, pin):
        self.bench, self.pin, self.i, self.lv = bench, pin, 0, 0

    def at(self, inst):
        ch = self.bench.ticks(self.pin)
        while self.i < len(ch) and ch[self.i][0] <= inst:
            self.lv = ch[self.i][1]
            self.i += 1
        return self.lv


def frame_bits(tag, s1, s2):
    b = [tag >> (15 - i) & 1 for i in range(16)] + [s1 >> (19 - i) & 1 for i in range(20)]
    return b + [s2 >> (19 - i) & 1 for i in range(20)] + [0] * 200


class Codec(Device):
    """An AC '97 2.3 codec's AC-link: BIT_CLK from 2 to 20 us after RESET# rises, frames found by
    SYNC sampled on falling edges (SYNC high one cycle before the frame's first bit, for 16),
    commands from slots 1 and 2, a read's answer in the next frame, ready from its second frame."""

    def __init__(self, bench, rng):
        super().__init__()
        self.bench, self.rng = bench, rng
        self.tb = 256 * 50e6 / (12.288e6 * (1 + rng.uniform(-50, 50) * 1e-6))   # ticks a bit
        self.start = None
        self.regs = {a: rng.getrandbits(16) for a in range(0, 0x80, 2)}
        self.k = 0                  # next falling edge to sample
        self.sched = 0              # next BIT_CLK edge to schedule (2 per cycle)
        self.sync, self.sdo, self.rst = Level(bench, SYNC), Level(bench, SDO), Level(bench, RST)
        self.prev_sync, self.f0, self.out = 0, None, []
        self.frames = 0             # frames seen
        self.answer = None          # SDATA_IN bits of the next frame
        self.log = []               # ('R', addr, value) / ('W', addr, value)
        self.rst_low_since = 0
        self.fallings = []
        self.in_frame, self.cur_in = None, None

    def rise(self, k):
        return self.start + k * self.tb

    def tick(self, t, levels):
        now = 256 * t
        if self.start is None:
            lv = levels >> RST & 1
            if lv == 0:
                self.rst_low_since = self.rst_low_since if self.rst_low_since is not None else now
            elif self.rst_low_since is not None:
                rel = self.bench.ticks(RST)[-1][0] if self.bench.ticks(RST) else now
                if rel - (self.bench.ticks(RST)[-2][0] if len(self.bench.ticks(RST)) > 1 else 0) < US:
                    self.error(t, "RESET# low for less than 1 us")
                self.start = max(rel + self.rng.uniform(2, 20) * US, 256 * (t + 2))
            return
        if self.rst.at(now) == 0 and now > self.start:
            self.error(t, "RESET# low again")
            self.start, self.rst_low_since = None, None
            return
        while True:                 # BIT_CLK and SDATA_IN for instants up to 256 (t + 3)
            inst = self.rise(self.sched / 2)
            if inst >= 256 * (t + 3):
                break
            if inst >= 256 * (t + 1):
                k = self.sched // 2
                if self.sched % 2 == 0:
                    self.edges.append((int(inst), BCLK, 1))
                    self.edges.append((int(inst) + 64, SDI, self.sdi_bit(k)))
                else:
                    self.edges.append((int(inst), BCLK, 0))
                    self.fallings.append(int(inst))
            self.sched += 1
        while self.rise(self.k + 0.5) + 256 < now:   # falling edge k, its hold time seen
            self.sample(self.k, int(self.rise(self.k + 0.5)))
            self.k += 1

    def sdi_bit(self, k):
        """SDATA_IN for rising edge k: bit i of frame m, aligned with SDATA_OUT's frames."""
        if self.f0 is None:
            return 0
        m, i = divmod(k - self.f0 - 1, 256)
        if m < 0:
            return 0
        if m != self.in_frame:
            self.in_frame = m
            tag = 0x8000 if m >= 1 else 0
            if self.answer and self.answer[0] == m:
                _, a, v = self.answer
                self.cur_in = frame_bits(tag | 0x6000, a << 12, v << 4)
            else:
                self.cur_in = frame_bits(tag, 0, 0)
        return self.cur_in[i]

    def sample(self, k, fe):
        s, d = self.sync.at(fe), self.sdo.at(fe)
        if self.f0 is None:
            if s and not self.prev_sync:
                self.f0 = k
            self.prev_sync = s
            return
        pos = (k - self.f0) % 256
        if s != (1 if pos < 16 else 0):
            self.error(k, f"SYNC {s} at cycle {pos} of a frame (high for cycles 0..15, the frame's bits from 1)")
        i = (k - self.f0 - 1) % 256          # the frame's bit sampled here
        if i == 0:
            self.out = []
        self.out.append(d)
        if i == 55:
            self.command((k - self.f0 - 1) // 256)
        if i == 255:
            if any(self.out[56:]):
                self.error(k, "slots 3 to 12 not 0")

    def command(self, m):
        b = self.out
        n = lambda lo, hi: int("".join(map(str, b[lo:hi])), 2)
        tag, s1, s2 = n(0, 16), n(16, 36), n(36, 56)
        if tag & 0x1FFF:
            self.error(m, f"tag {tag:#06x}: bits 12..0 not 0")
        if not tag & 0x8000:
            if tag or s1 or s2:
                self.error(m, "slots without the valid frame bit")
            return
        if not tag & 0x4000:
            return
        if m < 2:
            self.error(m, "a request before the codec reported ready")
            return
        addr = s1 >> 12 & 0x7F
        if s1 & 0xFFF or addr & 1:
            self.error(m, f"slot 1 {s1:#07x}: reserved bits or an odd address")
        if s1 >> 19:
            if tag & 0x2000 or s2:
                self.error(m, "a read with slot 2 valid or not 0")
            self.answer = (m + 1, addr, self.regs[addr])
            self.log.append(("R", addr, self.regs[addr]))
        else:
            if not tag & 0x2000 or s2 & 0xF:
                self.error(m, "a write without slot 2 valid, or its low bits not 0")
            self.regs[addr] = s2 >> 4
            self.log.append(("W", addr, s2 >> 4))


def test(program: str) -> list[str]:
    rng = random.Random("34469812 ac97")
    j = Judge(program)
    codec = j.bench.add(Codec(j.bench, random.Random("34469812 ac97 codec")))
    if HOOK:
        HOOK(j)
    reqs = [("W", 0x02, rng.getrandbits(16)), ("R", 0x02), ("R", 0x26), ("W", 0x18, rng.getrandbits(16)),
            ("R", 0x18), ("R", 0x7C), ("W", 0x02, rng.getrandbits(16)), ("R", 0x02)]
    for r in reqs:
        j.send([0x8000 | r[1]] if r[0] == "R" else [r[1], r[2]])
    reads = sum(r[0] == "R" for r in reqs)
    j.run(100_000, until=lambda: len(j.received) >= reads and len(codec.log) >= len(reqs))
    j.run(3000)
    problems = []
    try:
        j.check_clean()
    except JudgeError as e:
        problems.append(str(e))
    regs, want, exp_log = dict(Codec(j.bench, random.Random("34469812 ac97 codec")).regs), [], []
    for r in reqs:
        if r[0] == "W":
            regs[r[1]] = r[2]
            exp_log.append(r)
        else:
            want.append(regs[r[1]])
            exp_log.append(("R", r[1], regs[r[1]]))
    if codec.log != exp_log:
        problems.append(f"the codec saw {codec.log}, expected {exp_log}")
    if j.received != want:
        problems.append(f"pushed {[hex(w) for w in j.received]}, expected {[hex(w) for w in want]}")
    falls = codec.fallings
    for p in (SYNC, SDO):
        for t, _ in j.edges(p):
            if falls and t > falls[0] - 1000 and any(abs(t - f) < 128 for f in falls):
                problems.append(f"pin {p} changes within 10 ns of a falling edge of BIT_CLK, at {t}")
                break
    rows = j.decode({"sync": SYNC, "clk": BCLK, "out": SDO, "in": SDI}, "ac97",
                    "ac97=slot-out-cmd-addr:slot-out-cmd-data")
    got = []
    for _, _, s in rows:
        if s in ("READ", "WRITE"):
            got.append([s[0]])
        elif (m := re.match(r"ADDR: *([0-9a-f]+)", s)) and got:
            got[-1].append(int(m.group(1), 16))
        elif (m := re.match(r"DATA: *([0-9a-f]+)", s)) and got:
            got[-1].append(int(m.group(1), 16))
    want_dec = [[r[0], r[1]] + ([r[2]] if r[0] == "W" else []) for r in reqs]
    if [g[:3] if g[0] == "W" else g[:2] for g in got] != want_dec:
        problems.append(f"decoder commands {got}, expected {want_dec}")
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
