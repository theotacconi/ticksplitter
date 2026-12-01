#!/usr/bin/env python3
"""mutation_judge.py - a mutant the lockstep benches let through (mutation.py), against the other
checks: every formal proof that reads its file (test/formal/*.sby, the prove and bmc tasks; FAIL =
killed) and the cocotb tests through the pins (test/test.py on the RTL).

    scripts/dev.sh python3 test/lockstep/mutation_judge.py 886 1330 ...
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMAL = ROOT / "test" / "formal"

for idx in sys.argv[1:]:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        subprocess.run([sys.executable, str(ROOT / "test/lockstep/mutation.py"), "--write", idx,
                        str(tmp / "src")], check=True)
        changed = [f.name for f in (tmp / "src").iterdir()
                   if f.is_file() and f.read_bytes() != (ROOT / "src" / f.name).read_bytes()]
        shutil.copytree(FORMAL, tmp / "test/formal",
                        ignore=lambda _, names: [n for n in names if (FORMAL / n).is_dir()])
        res = []
        for sby in sorted(FORMAL.glob("*.sby")):
            text = sby.read_text()
            if not any(f"src/{c}" in text for c in changed):
                continue
            block = re.search(r"\[tasks\]\n(.*?)\n\n", text, re.S).group(1)
            for task in [line.split()[0] for line in block.splitlines() if line.strip()]:
                if not (task.startswith("prove") or task == "bmc"):
                    continue
                r = subprocess.run(["sby", "-f", sby.name, task], cwd=tmp / "test/formal",
                                   capture_output=True, text=True)
                res.append(f"{sby.stem}/{task}:{ {0: 'pass', 2: 'FAIL'}.get(r.returncode, f'rc{r.returncode}') }")
        r = subprocess.run(["make", "-B", "-s", f"SRC_DIR={tmp / 'src'}"], cwd=ROOT / "test",
                           capture_output=True, text=True)
        fails = re.findall(r"test\.(\w+)\s+FAIL", r.stdout)
        tot = re.search(r"TESTS=(\d+) PASS=(\d+) FAIL=(\d+)", r.stdout)
        print(f"#{idx} {','.join(changed)}: {' '.join(res)} | cocotb "
              f"{tot.group(0) if tot else f'rc {r.returncode}'} {fails}", flush=True)
