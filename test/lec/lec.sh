#!/usr/bin/env bash
# Equivalence of the RTL, the flow's synthesis netlist and the routed netlist. Each is cut at its
# flops, line latches and SRAM macros (cut.py); ABC compares the combinational rest (miter.ys).
#   B  routed vs synthesis netlist, state matched by instance name: every port must be proved.
#   A  RTL (rtl.ys) vs synthesis netlist, state matched by register name: ABC's sweep proves what
#      it closes and the rest is listed, undecided; random simulation must find no difference.
# A mutant of each must be caught by the same simulation, or the check is vacuous: B, the routed
# netlist's first xor2 an xnor2; A, the RTL's TX queue read pointer with an or for an xor. Both
# netlists are in the gds workflow's GDS_logs artifact: runs/wokwi/06-yosys-synthesis/*.nl.v and
# runs/wokwi/final/nl/*.nl.v.
#
#   test/lec/lec.sh <synthesis netlist> <routed netlist>        (src/ at the netlists' commit)
set -euo pipefail
[ $# -eq 2 ] || { sed -n 2,12p "$0" >&2; exit 2; }
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
lec=$root/test/lec
lib=.pdk_lib/sg13cmos5l_stdcell_typ_1p20V_25C.lib
[ -f "$root/$lib" ] || { mkdir -p "$root/.pdk_lib"; curl -sfL -o "$root/$lib" \
    "https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/dev/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/lib/$(basename $lib)"; }
mkdir -p "$root/.scratch"
d=$(mktemp -d -p "$root/.scratch" lec.XXXX)
trap 'rm -rf "$d"' EXIT
rel=${d#$root/}
cd "$root"

mutate() {  # <file> <out> <python regex> <replacement>: the first match replaced
    python3 -c 'import re, sys; s, n = re.subn(sys.argv[3], sys.argv[4], open(sys.argv[1]).read(), count=1, flags=re.S)
assert n, "no mutant: " + sys.argv[3]; open(sys.argv[2], "w").write(s)' "$@"
}
sed "s|SRC|src|g; s|OUT|$rel/rtl.v|" "$lec/rtl.ys" > "$d/rtl.ys"
scripts/dev.sh yosys -q -s "$rel/rtl.ys" 2>&1 | grep -v 'Replacing memory' || true
mutate "$2" "$d/routed_mut.v" 'sg13cmos5l_xor2_1(\s+\S+\s*\(.*?)\.X\(' 'sg13cmos5l_xnor2_1\1.Y('
mutate "$d/rtl.v" "$d/rtl_mut.v" '(assign \\u_chip\.g_sm\[0\]\.u_fifo\.txr_rd1\[1\]\s+=\s+\S+)\s+\^\s' '\1 | '

cut() { python3 "$lec/cut.py" "$@" 2>/dev/null; }
cut "$1" > "$d/b_gold.v"; cut "$2" > "$d/b_gate.v"; cut "$d/routed_mut.v" > "$d/bm_gate.v"
cp "$d/b_gold.v" "$d/bm_gold.v"
for r in rtl rtl_mut; do
    a=a; [ $r = rtl ] || a=am
    cut --by-net --names "$1" --pairs "$lec/pairs.txt" "$d/$r.v" > "$d/${a}_gold.v"
    cut --by-net "$1" > "$d/${a}_gate.v"
    cut --align "$d/${a}_gold.v" "$d/${a}_gate.v"
done
for m in b bm a am; do
    cut --miter "$d/${m}_gold.v" > "$d/${m}_top.v"
    sed "s|GOLD|$rel/${m}_gold.v|; s|GATE|$rel/${m}_gate.v|; s|TOP|$rel/${m}_top.v|; s|OUT|$rel/$m.aig|" \
        "$lec/miter.ys" > "$d/$m.ys"
done
scripts/dev.sh bash -c "for m in b bm a am; do
    yosys -q -s $rel/\$m.ys >/dev/null 2>&1
    echo \$m \$(yosys-abc -c \"read_aiger $rel/\$m.aig; sim -F 1 -W 64; fraig -C 2000; write_aiger $rel/\${m}_r.aig\" \
        | grep -o 'did not assert\|asserted output [0-9]*')
done" | tee "$d/sim"

fail=0
for m in b a; do grep -q "^$m did not assert$" "$d/sim" || { echo "FAIL $m: a difference (above)"; fail=1; }; done
for m in bm am; do grep -q "^$m asserted" "$d/sim" || { echo "FAIL $m: the mutant passed, the check is vacuous"; fail=1; }; done
for m in b a; do
    echo -n "$m: "
    python3 "$lec/cut.py" --unproven "$d/${m}_gold.v" "$d/${m}_r.aig" 2>&1 >"$d/${m}_unproven"
    sed 's/\[[0-9]*\]/[]/g' "$d/${m}_unproven" | sort | uniq -c | sed 's/^/    /'
done
[ -s "$d/b_unproven" ] && { echo "FAIL b: the routed netlist is not proved"; fail=1; }
exit $fail
