#!/usr/bin/env python3
"""compare.py - a self-test measurement against the sealed predictions (predictions.json).

    python3 test/silicon/compare.py <board/selftest_run.py --json output>

One line per quantity and pin: measured, predicted interval, in or OUT. Exit status 1 if any is
out. The predictions are for 50 MHz; taps per clock is scaled to the measurement's clock.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "programs" / "selftest"))
from selftest import fit  # noqa: E402

PRED = json.loads((Path(__file__).resolve().parent / "predictions.json").read_text())


def check(name: str, value: float, scale: float = 1.0) -> bool:
    p = PRED[name]
    lo, hi = p["lo"] * scale, (p["hi"] * scale if p["hi"] is not None else None)
    ok = lo <= value and (hi is None or value <= hi)
    print(f"  {name:15s} {value:9.3f}  in [{lo:g}, {'-' if hi is None else f'{hi:g}'}]  {'in' if ok else 'OUT'}")
    return ok


def main() -> int:
    m = json.loads(Path(sys.argv[1]).read_text())
    tick_ps = 1e12 / m["clock_hz"] / 256
    ok = check("taps_per_clock", (m["ref_rise"] + m["ref_fall"] + 768) / 256, 50e6 / m["clock_hz"])
    for pin, by_pol in m["delays"].items():
        for pol, ys in by_pol.items():
            lat, scale, res = fit(ys)
            print(f"pin {pin} {pol}")
            ok &= check("scale", scale)
            ok &= check("residual_ps", max(map(abs, res)) * tick_ps)
            ok &= check("latency_ns", lat * tick_ps / 1000)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
