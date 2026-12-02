#!/usr/bin/env python3
"""mutation.py - Mutation score of the lockstep benches against planted RTL bugs in src/.

Scans src/ for single-operator mutation sites, samples a subset, and runs each mutant through
sm_fuzz, chip_lockstep, top_lockstep and programs with $TS_SRC pointed at a mutated copy of src/.
Writes a Markdown report with the score, per-mutant outcomes and survivors.

    scripts/dev.sh bash -c 'cd test/lockstep && python3 mutation.py -j 6'
    python3 test/lockstep/mutation.py --list
    python3 test/lockstep/mutation.py --write 886 /tmp/m886    # its src/, for TS_SRC or SRC_DIR
    python3 mutation.py --count 24 --benches sm_fuzz,chip_lockstep,top_lockstep --min-score 75
                                    # reproduce.sh's quick sample: fails below 75 % killed
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SRC = ROOT / "src"

MUTATED = ["ts_sm.v", "pau.v", "fifo.v", "ticksplitter.v", "spi.v",
           "tt_um_theotacconi_ticksplitter.v", "tick_in.v"]
BENCHES: list[tuple[str, list[str]]] = [
    ("sm_fuzz", [sys.executable, "sm_fuzz.py", "--pau", "--programs", "12", "--cycles", "300", "--seed", "7"]),
    ("chip_lockstep", [sys.executable, "chip_lockstep.py", "--runs", "12", "--cycles", "3000", "--seed", "7"]),
    ("top_lockstep", [sys.executable, "top_lockstep.py", "--runs", "3", "--cycles", "20000", "--seed", "7"]),
    ("programs", [sys.executable, "programs.py"]),
]

Site = tuple[str, int, int, str, str]  # (file, line, col, orig, repl)
SIMPLE_OPS = {"&&": "||", "||": "&&", "==": "!=", "!=": "==", "<": "<=", ">": ">=", ">=": ">",
              "1'b0": "1'b1", "1'b1": "1'b0"}
BIN_BIT = {"&": "|", "|": "&", "^": "&"}
BIN_ADD = {"+": "-", "-": "+"}
DECL_KW = re.compile(r"^(?:input|output|inout|parameter|localparam|module|endmodule|genvar|integer)\b")
DECL_WR = re.compile(r"^(?:wire|reg)\b")
BLOCK_CMT = re.compile(r"/\*.*?\*/")
TOK_RE = re.compile(
    r'"(?:\\.|[^"\\])*"|\d*\'[sS]?[bBdDhHoO][0-9a-fA-F_xXzZ?]+|\d+|[A-Za-z_$][A-Za-z0-9_$]*'
    r"|<<<|>>>|===|!==|&&|\|\||==|!=|<=|>=|<<|>>|~&|~\||~\^|\^~|\+:|-:|\S"
)
KEYWORDS = {"if", "else", "begin", "end", "case", "casez", "casex", "endcase", "default", "for",
            "while", "assign", "wire", "reg", "always", "posedge", "negedge", "return", "generate",
            "endgenerate", "function", "endfunction"}
STMT_END = {";", "begin", "end", "endcase", "else"}


def _ident(tok: str) -> bool:
    return bool(tok) and (tok[0].isalpha() or tok[0] == "_") and tok not in KEYWORDS


def _val_end(tok: str) -> bool:
    return tok in (")", "]", "}") or (bool(tok) and tok[0].isdigit()) or _ident(tok)


def _match_open(toks: list[tuple[int, int, str]], j: int, lo: str, hi: str) -> int:
    d = 0
    while j >= 0:
        d += (toks[j][2] == hi) - (toks[j][2] == lo)
        if d == 0:
            return j - 1
        j -= 1
    return -1


def _is_nba(toks: list[tuple[int, int, str]], i: int, paren: int, bracket: int) -> bool:
    """True when `<=` at toks[i] is a nonblocking assignment rather than a comparison."""
    if paren > 0 or bracket > 0:
        return False
    j = i - 1
    if j < 0:
        return True
    if toks[j][2] == "}":
        j = _match_open(toks, j, "{", "}")
    else:
        while j >= 0 and toks[j][2] == "]":
            j = _match_open(toks, j, "[", "]")
        if j < 0 or not _ident(toks[j][2]):
            return False
        j -= 1
    if j < 0 or toks[j][2] in STMT_END or toks[j][2] == ")":
        return True
    if toks[j][2] != ":":
        return False
    k = j - 1
    while k >= 0 and toks[k][2] not in STMT_END and toks[k][2] != "=":
        if toks[k][2] == "?":
            return False
        k -= 1
    return True


def scan_file(fname: str, lines: list[str]) -> list[Site]:
    """Find every mutation site in one Verilog file."""
    toks: list[tuple[int, int, str]] = []
    in_formal = False
    for ln, raw in enumerate(lines, 1):
        s = raw.strip()
        if s.startswith("`ifdef FORMAL") or in_formal:
            in_formal = not s.startswith("`endif")
            continue
        code = BLOCK_CMT.sub(lambda m: " " * len(m[0]), raw).split("//", 1)[0]
        cs = code.strip()
        if not cs or cs.startswith("`") or DECL_KW.match(cs) or (DECL_WR.match(cs) and "=" not in cs):
            continue
        toks.extend((ln, m.start(), m[0]) for m in TOK_RE.finditer(code))

    sites: list[Site] = []
    paren = bracket = 0
    for i, (ln, col, tok) in enumerate(toks):
        prev = toks[i - 1][2] if i > 0 else ""
        nxt = toks[i + 1][2] if i + 1 < len(toks) else ""
        if tok in "()[]":
            paren += (tok == "(") - (tok == ")" and paren > 0)
            bracket += (tok == "[") - (tok == "]" and bracket > 0)
        elif tok in SIMPLE_OPS:
            sites.append((fname, ln, col, tok, SIMPLE_OPS[tok]))
        elif tok in BIN_BIT and _val_end(prev):
            sites.append((fname, ln, col, tok, BIN_BIT[tok]))
        elif tok in BIN_ADD and _val_end(prev) and bracket == 0:
            sites.append((fname, ln, col, tok, BIN_ADD[tok]))
        elif tok == "~" and (_ident(nxt) or nxt == "("):
            sites.append((fname, ln, col, tok, ""))
        elif tok == "<=" and not _is_nba(toks, i, paren, bracket):
            sites.append((fname, ln, col, tok, "<"))
    return sites


def apply_line(line: str, site: Site) -> str:
    return line[:site[2]] + site[4] + line[site[2] + len(site[3]):]


def run_mutant(site: Site, src_lines: list[str], timeout: int,
               benches: list[tuple[str, list[str]]] = BENCHES) -> str:
    """Mutate a temporary copy of src/ and run the benches in order."""
    fname, ln = site[0], site[1]
    with tempfile.TemporaryDirectory(prefix="ts_mut_") as tmp:
        tmp_src = Path(tmp) / "src"
        shutil.copytree(SRC, tmp_src)
        mut = list(src_lines)
        mut[ln - 1] = apply_line(mut[ln - 1], site)
        (tmp_src / fname).write_text("".join(mut))
        env = {**os.environ, "TS_SRC": str(tmp_src)}
        for name, cmd in benches:
            try:
                res = subprocess.run(cmd, cwd=HERE, env=env, capture_output=True, text=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                return f"timeout in {name}"
            if res.returncode != 0:
                out = (res.stdout or "") + (res.stderr or "")
                return "invalid" if ("%Error" in out or "ERROR:" in out) else f"killed by {name}"
    return "SURVIVED"


def write_report(
    out_path: Path, args: argparse.Namespace, sampled: list[tuple[int, Site]],
    outcomes: dict[int, str], file_lines: dict[str, list[str]],
) -> str:
    """Write the Markdown report and return the one-line score summary."""
    git = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    commit = git.stdout.strip() if git.returncode == 0 else "unknown"
    killed = sum(o.startswith("killed by ") for o in outcomes.values())
    survived = sum(o == "SURVIVED" for o in outcomes.values())
    invalid = sum(o == "invalid" for o in outcomes.values())
    timeouts = sum(o.startswith("timeout in ") for o in outcomes.values())
    denom = killed + survived
    pct = f"{100 * killed / denom:.1f}%" if denom else "n/a"
    esc = lambda s: "`" + s.strip().replace("|", "\\|") + "`"

    md = [
        "# Mutation score of the lockstep benches", "",
        f"- Date: {datetime.date.today().isoformat()}  |  Commit: `{commit}`",
        f"- Command: `{' '.join(sys.argv)}`",
        f"- Seed: {args.seed}, count: {len(sampled)}",
        f"- Score: **{killed}/{denom} ({pct})**, {invalid} invalid, {timeouts} timed out (a loaded"
        " machine, or a mutant that hangs a bench: re-run them alone with --only)", "",
        "| index | site | original | mutated | outcome |",
        "| ---: | :--- | :--- | :--- | :--- |",
    ]
    for idx, site in sampled:
        orig = file_lines[site[0]][site[1] - 1]
        md.append(f"| {idx} | `{site[0]}:{site[1]}` | {esc(orig)} | {esc(apply_line(orig, site))} | {outcomes[idx]} |")
    survivors = [(i, s[0], s[1]) for i, s in sampled if outcomes[i] == "SURVIVED"]
    md.extend(["", "## Survivors", ""] + ([f"- **{i}** (`{f}:{ln}`)\n  why: " for i, f, ln in survivors] or ["None."]))
    out_path.write_text("\n".join(md) + "\n")
    args.score = 100 * killed / denom if denom else 0.0
    return f"score: {killed}/{denom} ({pct}), {invalid} invalid, {timeouts} timed out -> {out_path}"


def main() -> int:
    ap = argparse.ArgumentParser(description="Mutation score of the lockstep benches.")
    ap.add_argument("--count", type=int, default=60)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--only", help="comma-separated site indices to run instead of a sample")
    ap.add_argument("--timeout", type=int, default=600)
    ap.add_argument("-j", "--jobs", type=int, default=4)
    ap.add_argument("--out", type=Path, default=Path("mutation.md"))
    ap.add_argument("--benches", help="comma-separated benches to run (default: all, in order)")
    ap.add_argument("--min-score", type=float, help="exit 1 when fewer than this %% are killed")
    ap.add_argument("--write", nargs=2, metavar=("INDEX", "DIR"), help="write a mutant's src/ to DIR")
    args = ap.parse_args()

    file_lines = {f: (SRC / f).read_text().splitlines(keepends=True) for f in MUTATED}
    sites = sorted((s for f in MUTATED for s in scan_file(f, file_lines[f])), key=lambda s: s[:3])
    if args.write:
        s, out = sites[int(args.write[0])], Path(args.write[1])
        shutil.copytree(SRC, out)
        mut = list(file_lines[s[0]])
        mut[s[1] - 1] = apply_line(mut[s[1] - 1], s)
        (out / s[0]).write_text("".join(mut))
        return 0
    if args.list:
        for idx, s in enumerate(sites):
            print(f"{idx:4d}  {s[0]}:{s[1]}  {apply_line(file_lines[s[0]][s[1] - 1], s).strip()}")
        return 0

    if args.only:
        picked = sorted(int(i) for i in args.only.split(","))
    else:
        picked = sorted(random.Random(args.seed).sample(range(len(sites)), min(args.count, len(sites))))
    sampled = [(i, sites[i]) for i in picked]
    outcomes: dict[int, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        benches = BENCHES if not args.benches else [b for b in BENCHES if b[0] in args.benches.split(",")]
        futs = {pool.submit(run_mutant, s, file_lines[s[0]], args.timeout, benches): (i, s) for i, s in sampled}
        for done, fut in enumerate(concurrent.futures.as_completed(futs), 1):
            idx, s = futs[fut]
            outcomes[idx] = fut.result()
            print(f"[{done}/{len(sampled)}] #{idx} {s[0]}:{s[1]} {outcomes[idx]}", flush=True)

    print(write_report(args.out, args, sampled, outcomes, file_lines))
    return 1 if args.min_score is not None and args.score < args.min_score else 0


if __name__ == "__main__":
    sys.exit(main())
