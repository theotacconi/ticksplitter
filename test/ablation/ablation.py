#!/usr/bin/env python3
"""ablation.py - the program tests with the ticks off: what the delay lines add.

Off, the chip is a clocked one: a placed edge leaves on its clock's edge, as with the placers'
gain at 0 (TICK_CFG[15:6] = 0: every select is 0), and a timed input reads an edge as the start
of the half clock it fell in, as a line that never moved would. Everything else is the model.
Each protocol's tests run twice, ticks on and off. Off, an assertion about exactness (its
message names the tick grid, an exact time or half-period, or a clock's margin: EXACT) is noted
and the test goes on, since a clocked chip is not meant to keep it; a test that still fails off
has lost a function or a measurement, and its first such failure says which.

    python3 test/ablation/ablation.py [protocol ...]
"""
from __future__ import annotations

import importlib.util
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "test" / "shared"), str(ROOT / "sim" / "model")]
import bench                                                    # noqa: E402
import emu                                                      # noqa: E402
from chip import Chip                                           # noqa: E402

CLK_TICKS = 256
EXACT = ("tick grid", "exact", "half-periods", "half-frames", "within 1 clock")
waived: dict[str, str] = {}                                     # test: its first exactness failure


class TicksOff(Chip):
    """The model with the lines dead: taps of a whole half clock."""

    def __init__(self, n_sm: int = 2, **kw) -> None:
        super().__init__(n_sm, tap=float(CLK_TICKS), **kw)


def _clocked_pop(self) -> None:
    """Every timed write's instant moved back to its clock's edge before it pops."""
    self.tw_queue = type(self.tw_queue)((t & ~(CLK_TICKS - 1), *rest) for t, *rest in self.tw_queue)
    _pop(self)


_pop = emu.StateMachine._pop_tw_queue
ASSERTS = {k: v for k, v in vars(unittest.TestCase).items() if k.startswith("assert") and callable(v)}


def _waiving(f):
    """Off: an assertion's exactness failure noted, any other raised."""
    def check(self, *args, **kw):
        try:
            return f(self, *args, **kw)
        except AssertionError as e:
            if not any(k in str(e) for k in EXACT):
                raise
            waived.setdefault(self.id().split(".", 1)[1].split(" ")[0], str(e).splitlines()[-1][:120])
    return check


def run(path: Path, off: bool) -> tuple[int, list[str]]:
    bench.Bench.chip_class = TicksOff if off else Chip
    emu.StateMachine._pop_tw_queue = _clocked_pop if off else _pop
    for name, f in ASSERTS.items():
        setattr(unittest.TestCase, name, _waiving(f) if off else f)
    waived.clear()
    spec = importlib.util.spec_from_file_location(f"abl_{path.stem}_{off}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    suite = unittest.defaultTestLoader.loadTestsFromModule(mod)
    result = unittest.TextTestRunner(verbosity=0, stream=open("/dev/null", "w")).run(suite)
    bad: dict[str, str] = {}                                    # a test's first failing subtest
    for t, trace in result.failures + result.errors:
        name = getattr(t, "test_case", t).id().split(".", 1)[1]
        bad.setdefault(name, f"{t.id().split('.', 1)[1]}: {trace.strip().splitlines()[-1][:160]}")
    return result.testsRun, list(bad.values())


def main() -> None:
    wanted = set(sys.argv[1:])
    print("protocol      on     off  exact  first failure with the ticks off, exactness aside")
    for path in sorted(ROOT.glob("programs/*/test_*.py")):
        if wanted and path.parent.name not in wanted:
            continue
        t0 = time.time()
        n, bad_on = run(path, False)
        _, bad_off = run(path, True)
        print(f"{path.parent.name + '/' + path.stem[5:]:12s} {n - len(bad_on):2d}/{n:<2d}  {n - len(bad_off):2d}/{n:<2d}"
              f"  {len(waived):3d}   {bad_off[0] if bad_off else ''}  ({time.time() - t0:.0f} s)", flush=True)
        for b in bad_off[1:]:
            print(f"{'':34s}{b}")
        for t, m in waived.items():
            print(f"{'':34s}exact: {t}: {m}")


if __name__ == "__main__":
    main()
