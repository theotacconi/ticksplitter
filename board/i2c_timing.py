#!/usr/bin/env python3
"""i2c_timing.py - The chip as a bus timing checker, the Pico's I2C1 controller as the device
under test. edges2.asm on SM 0 times SCL (pio 6, channel A) and SDA (pio 7, channel B) in one
stream, the chip's pins released; the Pico writes to addresses nobody answers (NACK, STOP), and
every START, bit and STOP is measured.

1. At 100 and 400 kHz, MicroPython's own setting: each parameter of UM10204's table 10 that a
   write without a repeated START shows, its worst case against the standard's limit.
2. The hold time against IC_SDA_HOLD (written with IC_ENABLE = 0, as the SDK does): SDA's edge
   after SCL's fall for each value set, and the line through them. Its slope is the Pico's
   ic_clk period measured by the chip's 27 MHz clock and ticks.

Times are where each edge crossed the chip's input threshold: SCL's and SDA's rises are the
pull-ups' (~125 ns to it, bench_check's pullups), their falls driven.

    python3 board/i2c_timing.py               # the Pico on /dev/ttyACM0
"""

from __future__ import annotations

import argparse
import contextlib
import statistics
import sys
from pathlib import Path

from board import Board, Serial
from bench_check import regs
from loopback import release
from peripherals import Pico
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

EDGES2 = Path(__file__).resolve().parents[1] / "programs" / "logic" / "edges2.asm"
UNIT_NS = 4 * 1e9 / 27e6 / 256                           # edges2's unit at the board's 27 MHz
SCL, SDA = 0, 1                                          # edges2's channels: A on pio 6, B on 7
ADDRESSES = (0x55, 0x2A, 0x33, 0x4C, 0x0F, 0x70)         # nobody answers; SDA moves both ways

# UM10204 rev. 7, table 10: (minimum, maximum) in ns, by mode
LIMITS = {100_000: dict(tHD_STA=(4000, None), tLOW=(4700, None), tHIGH=(4000, None),
                        tSU_DAT=(250, None), tVD_DAT=(None, 3450), tSU_STO=(4000, None),
                        tBUF=(4700, None), period=(10_000, None)),
          400_000: dict(tHD_STA=(600, None), tLOW=(1300, None), tHIGH=(600, None),
                        tSU_DAT=(100, None), tVD_DAT=(None, 900), tSU_STO=(600, None),
                        tBUF=(1300, None), period=(2500, None))}


def transactions(host: Host, pico: Pico, n: int) -> list[list[tuple[float, int, int]]]:
    """n NACKed writes, each as its edges (time in ns from its START, pin, new level)."""
    host.write(0, CTRL, 0x10)
    host.load(0, assemble(EDGES2.read_text()), tick_pins=0x1716, fifo_split=1)
    host.start(0b01)
    out = []
    for k in range(n):
        with contextlib.suppress(IOError):               # the NACK: OSError on the Pico
            pico.ask("cw", f"{ADDRESSES[k % len(ADDRESSES)]:x}", "00")
        words = host.drain(0)
        if not words or words[0] & 3 != SDA << 1 or (k and words[0] >> 2 != 16383):
            raise RuntimeError(f"write {k}: {len(words)} edges, first {words[:1]}: not a START")
        t, edges = 0, []
        for w in words:
            t += 0 if not edges else (w >> 2) * UNIT_NS
            edges.append((t, w >> 1 & 1, w & 1))
        out.append(edges)
    host.start(0)
    return out


def measure(writes) -> dict[str, list[float]]:
    """Each parameter's samples, every write decoded from idle (both lines high)."""
    m: dict[str, list[float]] = {k: [] for k in
                                 ("tHD_STA", "tLOW", "tHIGH", "tSU_DAT", "tVD_DAT", "tSU_STO",
                                  "period", "hold_fall", "hold_rise")}
    for edges in writes:
        level, last = [1, 1], {}                         # last[(pin, level)]: when it last went there
        moved = None                                     # SDA's change in this SCL low, if any
        start = 0.0                                      # a START's SDA fall, until SCL's
        for t, pin, v in edges:
            if pin == SCL and v == 0:
                if start is not None:
                    m["tHD_STA"].append(t - start)
                elif (SCL, 1) in last:
                    m["tHIGH"].append(t - last[(SCL, 1)])
                moved = start = None
            elif pin == SCL:
                if (SCL, 0) in last:
                    m["tLOW"].append(t - last[(SCL, 0)])
                if (SCL, 1) in last:
                    m["period"].append(t - last[(SCL, 1)])
                if moved is not None:
                    m["tSU_DAT"].append(t - moved)
            elif level[SCL] == 0:                        # data: SDA moves while SCL is low
                m["tVD_DAT"].append(t - last[(SCL, 0)])
                m["hold_rise" if v else "hold_fall"].append(t - last[(SCL, 0)])
                moved = t
            elif v and (SCL, 1) in last:                 # SDA rises while SCL is high: STOP
                m["tSU_STO"].append(t - last[(SCL, 1)])
            elif not v:                                  # SDA falls while SCL is high: START
                start = t
            level[pin] = v
            last[(pin, v)] = t
    return m


def worst(samples: list[float], limit) -> tuple[float, bool]:
    lo, hi = limit
    w = max(samples) if hi is not None else min(samples)
    return w, (lo is None or w >= lo) and (hi is None or w <= hi)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="the bridge's SCLK")
    ap.add_argument("-n", type=int, default=60, help="writes per setting")
    args = ap.parse_args()
    board = Board(Serial(args.port), args.hz)
    host, pico = Host(board), Pico(board)
    r = regs(pico)
    enable, hold_reg = r["i2c"] + 0x6C, r["i2c"] + 0x7C

    def m(addr: int, *value: int) -> int:
        return int(pico.ask("m", f"{addr:x}", *(f"{v:x}" for v in value)), 16)

    bad = 0
    try:
        pico.ask("x")
        release(host)
        print(f"the Pico: MicroPython {pico.ask('pv')}; {args.n} NACKed writes a setting; "
              f"unit {UNIT_NS * 1000:.0f} ps")
        for hz, limits in LIMITS.items():
            pico.ask("c", hz)
            got = measure(transactions(host, pico, args.n))
            stops = len(got["tSU_STO"])
            gaps = []
            print(f"\n{hz // 1000} kHz, IC_SDA_HOLD {m(hold_reg) & 0xFFFF} (MicroPython's): "
                  f"{stops} STOPs")
            print(f"  {'':8} {'limit (ns)':>14} {'worst':>9} {'mean':>9} {'n':>5}")
            for name, limit in limits.items():
                if name == "tBUF":
                    gaps.append(name)                    # between writes: the gap saturates
                    continue
                w, ok = worst(got[name], limit)
                bound = f">= {limit[0]}" if limit[0] is not None else f"<= {limit[1]}"
                print(f"  {name:8} {bound:>14} {w:9.1f} {statistics.mean(got[name]):9.1f} "
                      f"{len(got[name]):5d}  {'ok' if ok else 'VIOLATED'}")
                bad += not ok
            print(f"  not measured: {', '.join(gaps)} (writes ms apart), tSU_STA (no repeated "
                  f"START), rise and fall times (one threshold)")

        print("\nhold time against IC_SDA_HOLD, 100 kHz: SDA's edge after SCL's fall (ns)")
        print(f"  {'set':>5} {'fall mean':>10} {'sd':>6} {'n':>4} {'rise mean':>10} {'sd':>6} {'n':>4}")
        pico.ask("c", 100_000)
        old = m(hold_reg)
        points = []
        for n in (1, 10, 25, 46, 80, 120, 200):
            m(enable, 0)
            m(hold_reg, old & ~0xFFFF | n)
            m(enable, 1)
            got = measure(transactions(host, pico, args.n))
            f, ri = got["hold_fall"], got["hold_rise"]
            print(f"  {n:5d} {statistics.mean(f):10.1f} {statistics.stdev(f):6.2f} {len(f):4d} "
                  f"{statistics.mean(ri):10.1f} {statistics.stdev(ri):6.2f} {len(ri):4d}")
            points.append((n, statistics.mean(f)))
            if m(hold_reg) & 0xFFFF != n:
                raise RuntimeError(f"IC_SDA_HOLD {m(hold_reg):#x} after the writes, {n} set")
        m(enable, 0)
        m(hold_reg, old)
        m(enable, 1)
        slope, icept = statistics.linear_regression(*zip(*points))
        resid = max(abs(y - (icept + slope * x)) for x, y in points)
        print(f"  falling SDA: {slope:.4f} ns per ic_clk ({1000 / slope:.3f} MHz), "
              f"{icept:.1f} ns at 0, worst residual {resid:.2f} ns")
    finally:
        pico.ask("x")
        with contextlib.suppress(IOError, OSError):
            release(host)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
