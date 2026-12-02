#!/usr/bin/env python3
"""area_blocks.py - the Tiny Tapeout top's synthesized cell area by block: Yosys keeps the hierarchy,
maps to the IHP SG13CMOS5L typical Liberty (as scripts/area.sh), and every instance is reported with
its area including what it contains. The SRAM macros are black boxes (their area is the layout's,
not the synthesis's). For the area inside one module by register, see scripts/area_by_reg.py.

    scripts/area_blocks.py [--depth N] [-D NAME=VALUE ...]     (Yosys runs in the dev container)
"""
import argparse, collections, json, pathlib, re, subprocess, sys, tempfile

root = pathlib.Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--depth", type=int, default=3)
ap.add_argument("-D", action="append", default=[], help="Verilog define or top parameter override (chparam)")
args = ap.parse_args()
typ = ".pdk_lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib"
if not (root / typ).exists():
    sys.exit(f"{typ} missing: run scripts/area.sh once")
files = ["src/tt_um_theotacconi_ticksplitter.v", "src/spi.v", "src/ticksplitter.v", "src/ts_sm.v",
         "src/pau.v", "src/fifo.v", "src/tick_in.v", "src/tick_line_cells.v", "src/imem_sram.v",
         "src/fifo_ram_sram.v", "src/sram_blackbox.v"]
defs = " ".join(f"-D{d}" for d in args.D)
with tempfile.TemporaryDirectory(dir=root / ".pdk_lib") as tmp:
    out = pathlib.Path(tmp) / "net.json"
    subprocess.run([str(root / "scripts/dev.sh"), "yosys", "-q", "-p",
                    f"read_liberty -lib -ignore_miss_func {typ}; read_verilog -noautowire {defs} {' '.join(files)}; "
                    f"synth -top tt_um_theotacconi_ticksplitter; dfflibmap -liberty {typ}; abc -liberty {typ}; "
                    f"opt_clean; write_json {out.relative_to(root)}"], cwd=root, check=True)
    nl = json.load(open(out))
lib = open(root / typ).read()
area = {m[1]: float(m[2]) for m in re.finditer(r'cell\s*\(\s*"?(\w+)"?\s*\)\s*\{[^}]*?area\s*:\s*([\d.]+)', lib)}
mods = {m: d for m, d in nl["modules"].items() if not d.get("attributes", {}).get("blackbox")}
clean = lambda n: re.sub(r"^\$paramod\\?|\\", "", n).split("\\")[0].lstrip("$")

def total(m):
    """Area of module m with its submodules, and its own cells' area."""
    own = sum(area.get(c["type"], 0) for c in mods[m]["cells"].values() if c["type"] not in mods)
    sub = sum(total(c["type"])[0] for c in mods[m]["cells"].values() if c["type"] in mods)
    return own + sub, own

def walk(m, path, depth):
    tot, own = total(m)
    rows.append((path, clean(m), tot, own))
    if depth == 0: return
    for cn, c in sorted(mods[m]["cells"].items()):
        if c["type"] in mods:
            walk(c["type"], path + "." + cn.lstrip("\\").split(".")[-1], depth - 1)

rows = []
top = next(m for m, d in mods.items() if d.get("attributes", {}).get("top"))
walk(top, "top", args.depth)
# instances of one module with the same area fold into one line with a count
fold = collections.OrderedDict()
for path, m, tot, own in rows:
    key = (re.sub(r"\[\d+\]", "[*]", path), m)
    fold.setdefault(key, [0, tot, own])[0] += 1
print(f"{'area um^2':>10} {'own logic':>10}  {'n':>3}  instance (module)")
for (path, m), (n, tot, own) in fold.items():
    print(f"{tot:10.0f} {own:10.0f}  {n:3d}  {path} ({m})")
