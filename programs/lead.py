#!/usr/bin/env python3
"""lead.py - how much lead each protocol's programs keep, and whether they still pass when their
SM issues only on some clocks (contexts taking turns on one core: SHARE's issue slots).

For every programs/*/test_*.py: the least T - now of a timed write at its issue over the whole
test (512 ticks, 2 clocks, is the least that is on time), then the test run again with the SM
issuing every 2nd clock and every 4th clock. A test fails on `late`, so a program that keeps
its timing at a slower issue rate passes. A test with two programs gives them alternate slots
(each 1 of 2), or one each of slots 0 and 2 (each 1 of 4).

    python3 programs/lead.py [protocol ...]     (all by default; one process per test file)
"""
import importlib.util
import io
import multiprocessing
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "sim" / "model"), str(HERE.parent / "test" / "shared")]
import host                       # noqa: E402
from bench import Bench           # noqa: E402
from chip import Chip             # noqa: E402

# the slots of the first and second program loaded (SHARE[3:0]); they keep their resources
SCHEDS = {"1/1": (0xF, 0xA), "1/2": (0x5, 0xA), "1/4": (0x1, 0x4)}
_share = host.share


def _sched_share(loaded, n_sm):
    words = _share(loaded, n_sm)
    for k, n in enumerate(sorted(loaded)[:2]):
        words[n] = words[n] & ~0xF | Recording.sched[k]
    return words


host.share = _sched_share


class Recording(Chip):
    made: list = []
    sched = None

    def __init__(self, n_sm):
        super().__init__(n_sm)
        Recording.made.append(self)


def run(path: Path, sched) -> tuple[bool, int]:
    """(every test passed, least lead in ticks over the file's tests)."""
    Recording.made = []
    Recording.sched, Bench.chip_class = sched, Recording
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    lead = min((sm.min_lead for c in Recording.made for sm in c.sms), default=1 << 31)
    return result.wasSuccessful(), lead


def one(path: Path) -> str:
    cols = []
    for name, sched in SCHEDS.items():
        ok, lead = run(path, sched)
        if sched == SCHEDS["1/1"]:
            cols.append("-" if lead == 1 << 31 else f"{lead / 256:.1f}")
        cols.append("pass" if ok else "**fail**")
    name = path.parent.name + ("" if len(list(path.parent.glob("test_*.py"))) == 1
                               else f" ({path.stem[len('test_'):]})")
    return f"| {name} | " + " | ".join(cols) + " |"


if __name__ == "__main__":
    wanted = set(sys.argv[1:])
    paths = [p for p in sorted(HERE.glob("*/test_*.py")) if not wanted or p.parent.name in wanted]
    with multiprocessing.Pool() as pool:
        rows = pool.map(one, paths, chunksize=1)
    print("| Test | least lead (clocks) | every clock | issue 1 of 2 | issue 1 of 4 |")
    print("|---|---|---|---|---|")
    print("\n".join(rows))
