#!/usr/bin/env python3
"""Each proof rejects a planted bug: every mutant below is one line of src/ changed, and its proof
must find a counterexample (sby FAIL, not merely an induction that does not close). A proof no
mutant breaks proves nothing. In the container:

    python3 test/formal/mutants.py [proof ...]
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# proof (its .sby, task) -> [(file in src/, line as it is, the mutant, what it breaks)]
MUTANTS = {
    ("placement", "prove"): [
        ("ts_sm.v", "pr[i] = pr[i - 1] & q_due[i] & ~cfl[i];", "pr[i] = pr[i - 1] & q_due[i];",
         "two delays for one output leave in one clock, OR-ed"),
        ("ts_sm.v", "q_t[0][31:8] == now_n & ~h_late}", "q_t[0][31:8] == now & ~h_late}",
         "the head waits a clock past its own"),
        ("ts_sm.v", "? q_f[q_nh] | ~q_nd[23] : qw_f;", "? q_f[q_nh] : qw_f;",
         "a head past its clock is not late: it never leaves"),
        ("ts_sm.v", "ar_d0 = ar_d0 | q_t[i][7:0];", "ar_d0 = ar_d0 | q_t[0][7:0];",
         "the delay of the head, not of the write"),
    ],
    ("placer", "prove1"): [
        ("ticksplitter.v", "wire [8:0]  v0    = (te0 & ~te1) ? n_x : n_p;",
         "wire [8:0]  v0    = te0 ? n_x : n_p;", "output 0 takes output 1's select when both place"),
        ("ticksplitter.v", "= e0 ? v0 : pl_hold[2*s]", "= hit0 ? v0 : pl_hold[2*s]",
         "a timed write's select is dropped, only the PAU's is kept"),
    ],
    ("sm_pins", "prove"): [
        ("ts_sm.v", "wire [15:0] set_mp = set_m & pin_mask;", "wire [15:0] set_mp = set_m;",
         "SET writes pins outside PIN_MASK"),
        ("ts_sm.v", "wire [15:0] out_mp = out_m & pin_mask;", "wire [15:0] out_mp = out_m;",
         "OUT writes pins outside PIN_MASK"),
    ],
}


def run(proof: str, task: str, file: str, line: str, mutant: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shutil.copytree(ROOT / "src", tmp / "src")
        shutil.copytree(ROOT / "test/formal", tmp / "test/formal",
                        ignore=lambda _, names: [n for n in names if (ROOT / "test/formal" / n).is_dir()])
        src = tmp / "src" / file
        text = src.read_text()
        if text.count(line) != 1:
            return f"line not found once in src/{file}"
        src.write_text(text.replace(line, mutant))
        r = subprocess.run(["sby", "-f", f"{proof}.sby", task], cwd=tmp / "test/formal",
                           capture_output=True, text=True)
        return {0: "PASS", 2: "FAIL"}.get(r.returncode, f"rc {r.returncode}")


def main() -> None:
    wanted = set(sys.argv[1:])
    bad = 0
    for (proof, task), mutants in MUTANTS.items():
        if wanted and proof not in wanted:
            continue
        for file, line, mutant, what in mutants:
            got = run(proof, task, file, line, mutant)
            bad += got != "FAIL"
            print(f"{'ok  ' if got == 'FAIL' else 'MISS'} {proof}: {what} ({got})", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
