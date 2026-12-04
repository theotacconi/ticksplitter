#!/usr/bin/env python3
"""thermo.py - The FPGA as a thermometer: its reference line in degrees (board/cable.py, watch).

The reference line counts the taps of a delay line that fit in half a clock, for the clock's
rising edges (REF_RISE) and its falling ones (REF_FALL). Warm silicon is slower: fewer taps fit,
and their sum, the taps a clock holds, falls. Here it is read some 40 times a second and
averaged over each second, and tied to degrees by a thermometer held against the FPGA:

    python3 board/thermo.py calibrate     # type the thermometer's reading and Enter, whenever
                                          # it is steady: one point (q and Enter to stop)
    python3 board/thermo.py fit           # the line through the points: taps per degree
    python3 board/thermo.py read          # every second: the FPGA's temperature from the line

The points go to .scratch/thermo_points.csv, each with the taps of the 5 seconds before it
(delete the file to start a new series). The thermometer reads the package's top, the line the
die below it: let the board warm or cool slowly, and take points while the reading holds.
Nothing outside .scratch/.
"""

from __future__ import annotations

import argparse
import select
import statistics
import sys
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from chip import REF_FALL, REF_RISE                      # noqa: E402  (board put it on the path)
from host import Host                                    # noqa: E402

POINTS = ROOT / ".scratch" / "thermo_points.csv"
WINDOW = 5                                               # seconds of taps behind a point


def taps(host: Host, seconds: float = 1.0) -> tuple[float, float]:
    """REF_RISE and REF_FALL in taps, averaged over `seconds`."""
    rise, fall, end = [], [], time.time() + seconds
    while time.time() < end:
        rise.append(host.read(0, REF_RISE)[0] / 256)
        fall.append(host.read(0, REF_FALL)[0] / 256)
    return statistics.mean(rise), statistics.mean(fall)


def kept() -> list[tuple[float, float, float]]:
    """The points: (degrees, REF_RISE, REF_FALL)."""
    if not POINTS.exists():
        return []
    rows = POINTS.read_text().split("\n")[1:]
    return [tuple(map(float, r.split(","))) for r in rows if r]


def fit(points) -> tuple[float, float]:
    """Least squares of the taps a clock holds (REF_RISE + REF_FALL) against degrees:
    (taps per degree, taps at 0 degrees)."""
    t = [p[0] for p in points]
    s = [p[1] + p[2] for p in points]
    mt, ms = statistics.mean(t), statistics.mean(s)
    slope = sum((a - mt) * (b - ms) for a, b in zip(t, s)) / sum((a - mt) ** 2 for a in t)
    return slope, ms - slope * mt


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("mode", choices=("calibrate", "fit", "read"))
    ap.add_argument("--port", default="/dev/ttyACM0")
    args = ap.parse_args()

    if args.mode == "fit":
        points = kept()
        if len(points) < 2:
            print(f"{len(points)} points: calibrate first", file=sys.stderr)
            return 1
        slope, at0 = fit(points)
        print(f"{slope:+.4f} taps per degree ({slope / (at0 + 25 * slope) * 100:+.3f} % at 25 °C), "
              f"{at0:.2f} taps at 0 °C")
        for deg, rise, fall in points:
            print(f"  {deg:5.1f} °C  {rise + fall:8.2f} taps  "
                  f"line says {(rise + fall - at0) / slope:5.1f} °C")
        return 0

    host = Host(Board(Serial(args.port), 1_000_000))
    if args.mode == "read":
        if len(kept()) < 2:
            print("no line yet: calibrate first", file=sys.stderr)
            return 1
        slope, at0 = fit(kept())
        while True:
            rise, fall = taps(host)
            print(f"{(rise + fall - at0) / slope:6.1f} °C   ({rise + fall:.2f} taps)", flush=True)

    recent: list[tuple[float, float]] = []
    print("type the thermometer's reading and Enter for a point; q and Enter to stop")
    while True:
        recent = (recent + [taps(host)])[-WINDOW:]
        rise, fall = recent[-1]
        print(f"  REF rise {rise:7.2f}  fall {fall:7.2f}  sum {rise + fall:7.2f}", flush=True)
        if not select.select([sys.stdin], [], [], 0)[0]:
            continue
        line = sys.stdin.readline().strip().replace(",", ".")
        if line == "q":
            break
        try:
            deg = float(line)
        except ValueError:
            print(f"  not a temperature: {line!r}")
            continue
        rise = statistics.mean(r for r, _ in recent)
        fall = statistics.mean(f for _, f in recent)
        new = not POINTS.exists()
        with POINTS.open("a") as f:
            f.write("degrees,ref_rise,ref_fall\n" * new + f"{deg},{rise:.3f},{fall:.3f}\n")
        print(f"  point {len(kept())}: {deg} °C, {rise + fall:.2f} taps a clock")
    return 0


if __name__ == "__main__":
    sys.exit(main())
