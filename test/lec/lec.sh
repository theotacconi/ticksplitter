#!/usr/bin/env bash
# The routed netlist against the flow's synthesis netlist: combinationally equivalent once both are
# cut at their flops, line latches and SRAM macros (cut.py; placement and routing keep instance
# names), proved by ABC on the miter (miter.ys). A mutant of the routed netlist, its first xor2 an
# xnor2, must fail, or the check is vacuous. Both netlists are in the gds workflow's GDS_logs
# artifact: runs/wokwi/06-yosys-synthesis/*.nl.v and runs/wokwi/final/nl/*.nl.v.
#
#   test/lec/lec.sh <synthesis netlist> <routed netlist>
set -euo pipefail
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
[ $# -eq 2 ] || { sed -n 2,9p "$0" >&2; exit 2; }
lib=.pdk_lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
[ -f "$root/$lib" ] || { mkdir -p "$root/.pdk_lib"; curl -sfL -o "$root/$lib" \
    "https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/dev/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/$(basename $lib)"; }
mkdir -p "$root/.scratch"
d=$(mktemp -d -p "$root/.scratch" lec.XXXX)
trap 'rm -rf "$d"' EXIT
python3 "$root/test/lec/cut.py" "$1" > "$d/gold.v"
python3 "$root/test/lec/cut.py" "$2" > "$d/gate.v"
python3 - "$2" "$d/mut.nl.v" <<'PY'
import re, sys
s = open(sys.argv[1]).read()
m = re.search(r"sg13cmos5l_xor2_1(\s+\S+\s*\(.*?)\.X\(", s, re.S)
open(sys.argv[2], "w").write(s[:m.start()] + "sg13cmos5l_xnor2_1" + m.group(1) + ".Y(" + s[m.end():])
PY
python3 "$root/test/lec/cut.py" "$d/mut.nl.v" > "$d/mut.v"
rel=${d#$root/}
for g in gate mut; do
    sed "s|GOLD|$rel/gold.v|; s|GATE|$rel/$g.v|; s|OUT|$rel/$g|g" "$root/test/lec/miter.ys" > "$d/$g.ys"
done
cd "$root"
"$root/scripts/dev.sh" bash -c "yosys -q -s $rel/gate.ys 2>/dev/null; yosys -q -s $rel/mut.ys 2>/dev/null
    for g in gate mut; do echo \$g \$(yosys-abc -c \"read_aiger $rel/\$g.aig; iprove; print_status\" | grep -o 'Status = [01]'); done" \
    | tee "$d/result"
grep -q '^gate Status = 1$' "$d/result" || { echo "FAIL: the netlists differ"; exit 1; }
grep -q '^mut Status = 0$' "$d/result" || { echo "FAIL: the mutant passed: the check is vacuous"; exit 1; }
echo "ok: equivalent, and the mutant rejected"
