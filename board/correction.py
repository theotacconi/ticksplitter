#!/usr/bin/env python3
"""correction.py - The reference line's correction at work, on the cable of board/cable.py.

The chip reads an edge as the taps it travelled along a delay line, and turns taps into ticks
with the reference line: the taps half a clock holds, measured all the time. Warm silicon is
slower: fewer taps fit half a clock, and each is worth more time. Here the chip runs in raw mode
(programs/skew/raw.asm) and hands over the codes; the host converts every edge twice with the
chip's own arithmetic (host.py, raw_skew): with the reference as it reads now, as the chip does,
and with the reference frozen as it read at the start, as a chip without the correction would.

Over edges at every phase of the clock even a wrong scale averages out of the mean (the cable's
edges come from the Pico's clock), so the delays here are of the edges whose two readings lie
more than a quarter clock apart in their lines, where a wrong scale shows most.

On the Tang Nano 20K, a hair dryer took the reference from 353 to 333 taps a clock (-6 %): the
two conversions parted by 0.85 ns, as the scale predicts, but neither held. Against the start,
the frozen one moved +0.28 ns and the live one -0.60 ns. These edges use the two ends of the
lines, and the FPGA's taps are uneven (the histograms of board/latency.py): warmer, the edges
land on other taps, whose unevenness most likely moves the mean more than the scale does.

    python3 board/correction.py check      # the codes converted here against the chip's own
                                           # conversion (skew.asm): they must agree
    python3 board/correction.py [seconds]  # every second: the reference line, the delay with
                                           # it live and frozen (Ctrl-C to stop)

The delays are past the cable's zero (board/cable.py zero). Nothing is written.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time

import cable
from cable import BAUDS, BYTES, ROOT

from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL, REF_FALL, REF_RISE, STATUS, TICK_CFG   # noqa: E402
from host import raw_offset, raw_skew                    # noqa: E402

FAR = 64                  # ticks between the two readings in their lines: a quarter clock


class Rig(cable.Rig):
    """cable.Rig with the chip in raw mode or not."""

    def __init__(self, port: str, hz: int, clock_hz: float) -> None:
        super().__init__(port, hz, clock_hz)
        self.programs = {raw: assemble((ROOT / f"programs/skew/{name}.asm").read_text())
                         for raw, name in ((False, "skew"), (True, "raw"))}
        self.raw = False

    def mode(self, raw: bool) -> None:
        cfg = self.host.read(0, TICK_CFG)[0]
        self.host.write(0, TICK_CFG, cfg & ~1 | raw)
        self.host.write(0, CTRL, 0x10)
        self.host.load(0, self.programs[raw])
        self.host.start(0b01)
        self.raw = raw

    def refs(self, reads: int = 8) -> tuple[int, int]:
        """REF_FALL and REF_RISE, Q8.8 taps a half clock, the mean of `reads` windows of 256
        clocks (one varies by a tap): indexed by the level."""
        got = [(self.host.read(0, REF_FALL)[0], self.host.read(0, REF_RISE)[0])
               for _ in range(reads)]
        return tuple(round(statistics.mean(r[i] for r in got)) for i in (0, 1))

    def codes(self) -> list[tuple[int, int, int]]:
        """One burst of 0x55 in raw mode: (level, A's code, B's code) for each edge."""
        self.ask("u", BAUDS[self.bursts % len(BAUDS)], "n", "f")
        self.bursts += 1
        time.sleep(0.002)
        self.host.write(0, CTRL, 0x10)                   # restart: FIFO empty, A and B paired
        self.host.start(0b01)
        self.ask("ut", "55" * BYTES)
        words = 20 * BYTES
        self.host.wait_rx(0, words, 2000)
        time.sleep(0.002)
        got = self.host.drain(0)
        st = self.host.read(0, STATUS)[0]
        if len(got) != words or st & 0xC0:
            raise IOError(f"{len(got)} words for {words}, STATUS {st:#06x}: are pins 31 and 41 "
                          "wired as for board/cable.py?")
        pairs = [(a >> 15, a & 0x1FF, b & 0x1FF) for a, b in zip(got[::2], got[1::2])
                 if a >> 15 == b >> 15]
        if len(pairs) != words // 2:
            raise IOError("A and B out of step: a level differs")
        return pairs


def calibrated(rig: Rig, bursts: int) -> list[float]:
    """The chip's own skew (skew.asm, calibrated), mean ticks by level."""
    rig.mode(False)
    skews = rig.sample(bursts)
    return [statistics.mean(skews[level]) for level in (0, 1)]


def converted(rig: Rig, bursts: int, guess: list[float], frozen: tuple[int, int] | None):
    """Raw bursts converted with the reference now (live) and, given, with `frozen`: mean ticks
    by level over all edges, and over the far ones (live, frozen); the reference read."""
    if not rig.raw:
        rig.mode(True)
    every: list[list[int]] = [[], []]
    live: list[list[int]] = [[], []]
    cold: list[list[int]] = [[], []]
    refs = rig.refs()
    for _ in range(bursts):
        for level, a, b in rig.codes():
            now = raw_skew(a, b, refs[level], guess[level])
            every[level].append(now)
            if abs(raw_offset(a, refs[level]) - raw_offset(b, refs[level])) > FAR:
                live[level].append(now)
                if frozen:
                    cold[level].append(raw_skew(a, b, frozen[level], guess[level]))
    mean = lambda v: statistics.mean(v) if v else float("nan")  # noqa: E731
    return ([mean(v) for v in every], [mean(v) for v in live], [mean(v) for v in cold],
            sum(map(len, live)), refs)


def watch(rig: Rig, zero: dict[str, float], seconds: float | None):
    """Every second: (t, taps a clock, delay ns live, delay ns frozen, far edges), the frozen
    reference read at the start. A generator: board/show.py draws it. Live and frozen convert
    the same edges, so they share their noise: the gap between them is the correction."""
    guess = calibrated(rig, 8)
    frozen = rig.refs(64)
    t0 = time.time()
    while seconds is None or time.time() - t0 < seconds:
        every, live, cold, n, refs = converted(rig, 12, guess, frozen)
        ns = [statistics.mean(v[lv] - zero[k] for lv, k in ((1, "rise"), (0, "fall")))
              * rig.tick_ps / 1000 for v in (live, cold)]
        yield time.time() - t0, (refs[0] + refs[1]) / 256, ns[0], ns[1], n


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", nargs="?", default="watch", help="check, watch, or seconds to watch")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    args = ap.parse_args()
    rig = Rig(args.port, args.hz, args.clock_hz)
    try:
        if args.what == "check":
            chip = calibrated(rig, 24)
            here = converted(rig, 24, chip, None)[0]
            for level, name in ((1, "rise"), (0, "fall")):
                print(f"{name}: the chip {chip[level]:8.2f} ticks, converted here "
                      f"{here[level]:8.2f}  ({here[level] - chip[level]:+.2f})")
            return 0
        if not cable.ZERO.exists():
            print("no zero: run `cable.py zero` first", file=sys.stderr)
            return 1
        zero = json.loads(cable.ZERO.read_text())
        seconds = None if args.what == "watch" else float(args.what)
        print("     t   taps a clock   delay: reference live   frozen at the start     gap   far edges")
        for t, taps, live, cold, n in watch(rig, zero, seconds):
            print(f"{t:6.0f} s  {taps:9.2f}  {live:17.3f} ns  {cold:17.3f} ns  {cold - live:+7.3f} ns"
                  f"  {n:6d}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        rig.mode(False)
        rig.ask("x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
