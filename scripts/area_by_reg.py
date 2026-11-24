#!/usr/bin/env python3
"""area_by_reg.py - where a design's cell area goes: each cell (IHP SG13CMOS5L, typical corner,
mapped as scripts/area.sh maps it) is charged to the registers and output ports it feeds, split
evenly when it feeds several; a flip-flop is charged to its own register. Groups are register
names without bit indices, cut to DEPTH dotted levels. Yosys runs in the dev container.

    scripts/area_by_reg.py <top> <file.v>... [--depth N] [--top-n N]
"""
import argparse, collections, json, pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("top"); ap.add_argument("files", nargs="+")
ap.add_argument("--depth", type=int, default=9); ap.add_argument("--top-n", type=int, default=40)
args = ap.parse_args()
typ = ".pdk_lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"
if not (root / typ).exists():
    sys.exit(f"{typ} missing: run scripts/area.sh once")
with tempfile.TemporaryDirectory(dir=root / ".pdk_lib") as tmp:
    out = pathlib.Path(tmp) / "net.json"
    subprocess.run([str(root / "scripts/dev.sh"), "yosys", "-q", "-p",
                    f"read_verilog -noautowire {' '.join(args.files)}; synth -flatten -top {args.top}; "
                    f"dfflibmap -liberty {typ}; abc -liberty {typ}; opt_clean; "
                    f"read_liberty -lib -ignore_miss_func {typ}; write_json {out.relative_to(root)}"],
                   cwd=root, check=True)
    nl = json.load(open(out))
lib = open(root / typ).read()
depth = args.depth
area = {m[1]: float(m[2]) for m in re.finditer(r'cell\s*\(\s*"?(\w+)"?\s*\)\s*\{[^}]*?area\s*:\s*([\d.]+)', lib)}
mod = next(m for m in nl["modules"].values() if m.get("attributes", {}).get("top"))
name = {}
for n, d in mod["netnames"].items():
    for b in d["bits"]:
        if isinstance(b, int) and (b not in name or (d["hide_name"] == 0 and name[b][1])):
            name[b] = (n, d["hide_name"])
def group(n):
    n = re.sub(r'(\[\d+\])+$', '', n.replace('\\', ''))
    return '.'.join(n.split('.')[:depth])
drv = {}; cells = mod["cells"]
isff = lambda t: bool(re.search(r'df|dl|sdff|latch', t))
for cn, c in cells.items():
    for p, bits in c["connections"].items():
        if c["port_directions"].get(p) == "output":
            for b in bits: drv[b] = cn
sinks = collections.defaultdict(set)   # cell -> groups
own = {}
def mark(start_bits, g):
    st = [drv[b] for b in start_bits if b in drv]; seen = set()
    while st:
        cn = st.pop()
        if cn in seen: continue
        seen.add(cn); sinks[cn].add(g)
        c = cells[cn]
        if isff(c["type"]): continue
        for p, bits in c["connections"].items():
            if c["port_directions"].get(p) == "input":
                st += [drv[b] for b in bits if b in drv]
for cn, c in cells.items():
    if isff(c["type"]):
        q = [b for p, bs in c["connections"].items() if c["port_directions"].get(p) == "output" for b in bs]
        g = group(name.get(q[0], (cn, 1))[0]) if q else cn
        own[cn] = g
        ins = [b for p, bs in c["connections"].items() if c["port_directions"].get(p) == "input" for b in bs]
        mark(ins, g)
for pn, p in mod["ports"].items():
    if p["direction"] == "output": mark(p["bits"], "out:" + group(pn))
tot = collections.Counter(); ff = collections.Counter(); excl = collections.Counter()
for cn, c in cells.items():
    a = area.get(c["type"], 0); gs = {own[cn]} if cn in own else sinks.get(cn) or {"?"}
    for g in gs: tot[g] += a / len(gs)
    if cn in own: ff[own[cn]] += a
    if len(gs) == 1: excl[list(gs)[0]] += a
print(f"   area  flip-flops  only-this  group\n{sum(area.get(c['type'],0) for c in cells.values()):7.0f}  total")
for g, a in tot.most_common(args.top_n):
    print(f"{a:7.0f}  {ff[g]:10.0f}  {excl[g]:9.0f}  {g}")
