#!/usr/bin/env python3
"""trace_indep.py - a program's pins do not depend on what the other SMs on the core run.

Every programs/*/test_*.py runs three times on a chip with 4 SMs: its programs in SMs 0 (and 1),
with SHARE's issue slots of a 2-SM or 4-SM core (one program: slots 0 and 2; two: slot 0 and slot
2), and two random programs (sm_fuzz.py's, PIN_MASK 0, no resources) in SMs 2 and 3, which hold
the other slots:

    alone       SMs 2 and 3 loaded but stopped
    alone       again (a test that draws unseeded numbers differs from itself: not compared)
    neighbours  SMs 2 and 3 running, their own random programs and configurations

The bench's host serves only the test's SMs: SMs 2 and 3's FIFOs are never pushed or popped (they
stall when theirs fill or run dry). Served, their RX words take host clocks (one access a clock)
from the test's TX pushes, and a program fed just in time (ws2812, onewire, i2c, lin, mfm,
mil1553) moved: the host's bandwidth is shared by every SM, the core's issue slots are not.

Each chip's pin trace (every output edge: instant in ticks, pin, level, direction; Chip.edges_out)
must be the same with neighbours as alone: that decides the exit code. The single-context tests
(programs/report.py, every slot) are the oracle that the trace is right; whether a test still
passes with half or a quarter of the slots is the program's lead (programs/lead.py, cert.py),
shown here too.

    scripts/dev.sh python3 programs/trace_indep.py [protocol ...]    (one process per test file)
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import multiprocessing
import random
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "sim" / "model"), str(ROOT / "test" / "shared"), str(ROOT / "test" / "lockstep")]
import host                                           # noqa: E402
from bench import Bench                               # noqa: E402
from chip import COND_CFG, CTRL, PIN_MASK, TICK_PINS, OUT_TIMED, Chip, sm_register   # noqa: E402
from sm_fuzz import CONFIG_REGS, random_sm            # noqa: E402

N_SM = 4
NEIGHBOURS = (2, 3)
_share = host.share


def _dealt(loaded, n_sm):
    """The test's programs keep their resources; slots as a 2- or 4-SM core shares them."""
    words = _share(loaded, n_sm)
    progs = sorted(n for n in loaded if n not in NEIGHBOURS)
    if len(progs) <= 1:
        for n in progs:
            words[n] = words[n] & ~0xF | 0x5
        words[2], words[3] = 0x2, 0x8
    else:
        words[progs[0]] = words[progs[0]] & ~0xF | 0x1
        words[progs[1]] = words[progs[1]] & ~0xF | 0x4
        words[2], words[3] = 0x2, 0x8
    return words


host.share = _dealt


def _test_sms_only(self):
    """Bench._host_access with SMs 2 and 3's FIFOs out of sight (the docstring)."""
    saved = [(self.chip.sms[n].rx_out, self.to_send[n]) for n in NEIGHBOURS]
    for n in NEIGHBOURS:
        self.chip.sms[n].rx_out, self.to_send[n] = None, []
    try:
        return _host_access(self)
    finally:
        for n, (rx, tx) in zip(NEIGHBOURS, saved):
            self.chip.sms[n].rx_out, self.to_send[n] = rx, tx


_host_access = Bench._host_access
Bench._host_access = _test_sms_only


class Recording(Chip):
    made: list = []
    neighbours = False
    seed = 0

    def __init__(self, n_sm):
        if n_sm > 2:
            raise ValueError("trace_indep: a test with more than 2 SMs")
        super().__init__(N_SM)
        Recording.made.append(self)
        self.trace = hashlib.sha256()
        self.n_edges = 0
        rng = random.Random(Recording.seed * 1000 + len(Recording.made))
        for n in NEIGHBOURS:
            sm, irq_mask = random_sm(rng, pau=False)
            for a, w in enumerate(sm.memory):
                self.imem_write(n, a, w)
            for a in CONFIG_REGS:
                v = sm_register(sm, a, irq_mask)
                if a in (PIN_MASK, TICK_PINS, OUT_TIMED):
                    v = 0                                 # no pins, no lines, no timed outputs
                self.reg_write(n, a, v)
            for s, b in enumerate(sm.cond_cfg):
                self.reg_write(n, COND_CFG, s << 8 | b)
            self.reg_write(n, 0x11, sm.pc)

    def _chip_write(self, addr, val):
        if addr == CTRL:                                  # the test's CTRL leaves SMs 2, 3 alone
            run = sum(1 << n for n in NEIGHBOURS) if Recording.neighbours else 0
            keep = ~sum(1 << n | 1 << (4 + n) | 1 << (8 + n) for n in NEIGHBOURS)
            val = val & keep | run
        super()._chip_write(addr, val)

    def _run_clock(self):
        super()._run_clock()
        if self.edges_out:
            self.trace.update(repr(self.edges_out).encode())
            self.n_edges += len(self.edges_out)


def run(path: Path, neighbours: bool, seed: int) -> tuple[bool, list[tuple[str, int]]]:
    """(every test passed, each chip's (trace hash, edges))."""
    Recording.made, Recording.neighbours, Recording.seed = [], neighbours, seed
    Bench.chip_class = Recording
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    suite = unittest.defaultTestLoader.loadTestsFromModule(module)
    result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
    return result.wasSuccessful(), [(c.trace.hexdigest(), c.n_edges) for c in Recording.made]


def one(path: Path) -> tuple[str, int, int, int, bool]:
    """(name, chips compared, of them the same, chips not deterministic, all passed)."""
    ok1, a1 = run(path, False, 1)
    ok2, a2 = run(path, False, 1)
    ok3, b = run(path, True, 1)
    name = path.parent.name + ("" if len(list(path.parent.glob("test_*.py"))) == 1
                               else f" ({path.stem[len('test_'):]})")
    if not (len(a1) == len(a2) == len(b)):
        return name, 0, 0, len(a1), False
    det = [x == y for x, y in zip(a1, a2)]
    same = sum(d and x == z for d, x, z in zip(det, a1, b))
    return name, sum(det), same, len(det) - sum(det), ok1 and ok2 and ok3


if __name__ == "__main__":
    wanted = set(sys.argv[1:])
    paths = [p for p in sorted(HERE.glob("*/test_*.py")) if not wanted or p.parent.name in wanted]
    with multiprocessing.Pool() as pool:
        rows = pool.map(one, paths, chunksize=1)
    print("| Test | chips compared | same trace with neighbours | not deterministic | tests at these slots |")
    print("|---|---|---|---|---|")
    bad = 0
    for name, n, same, nd, ok in rows:
        bad += same != n
        print(f"| {name} | {n} | {same}{'' if same == n else ' **DIFFER**'} | {nd} | "
              f"{'pass' if ok else '**fail**'} |")
    print(f"\n{sum(r[1] for r in rows)} chips compared, {sum(r[2] for r in rows)} the same; "
          f"{bad} tests whose traces differ")
    raise SystemExit(1 if bad else 0)
