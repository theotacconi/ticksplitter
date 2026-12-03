#!/usr/bin/env python3
"""lockstep.py <round> <id> - a held-out round's hidden test on one solution again, with the RTL chip
core (src/ticksplitter.v through Verilator) clocked beside the model, as test/lockstep/programs.py
does for the protocol programs: it passes when the hidden test passes and the RTL never differs
from the model. Run after the round's single scored run; its result is reported apart.

    scripts/dev.sh python3 flex/heldout/lockstep.py round1 aud
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "test" / "shared"), str(ROOT / "sim" / "model"), str(ROOT / "test" / "lockstep")]
import bench                                                    # noqa: E402
from chip_lockstep import LockstepChip                          # noqa: E402

bench.Bench.chip_class = LockstepChip


def main() -> int:
    rnd, task = sys.argv[1], sys.argv[2]
    path = HERE / rnd / task / "hidden_test.py"
    spec = importlib.util.spec_from_file_location("hidden_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    try:
        problems = mod.test((HERE / rnd / task / "solution.asm").read_text())
    except AssertionError as e:                                 # the RTL differed from the model
        problems = [f"lockstep: {e}"]
    print("PASS" if not problems else "FAIL")
    for p in problems:
        print(p)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
