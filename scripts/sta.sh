#!/usr/bin/env bash
# Slow-corner static timing of a design before layout: Yosys + ABC map it as scripts/area.sh does
# (ABC aiming at ABC_D ps, default 12000), OpenSTA (from the LibreLane image) times it at 20 ns
# with ideal clock and no wires, the IMEM's 5.3 ns clock-to-output on instr / imem_rdata. Prints
# the worst arrival at each register (D pin, ns) and the worst path; files in .scratch/sta/<top>/.
# Pre-layout only: compare designs with it (v3 measured 13.3 ns worst, 12.7 ns from the SRAM).
#
#   scripts/sta.sh <top> <file.v>...         e.g. scripts/sta.sh ts_sm src/pau.v src/ts_sm.v
set -euo pipefail
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
[ $# -ge 2 ] || { sed -n 2,8p "$0" >&2; exit 1; }
top=$1; shift
cd "$root"
"$root/scripts/area.sh" "$top" "$@" >/dev/null 2>&1              # fetches the Liberty files
slow=.pdk_lib/sg13cmos5l_stdcell_slow_1p08V_125C.lib
d=${ABC_D:-12000}
w=.scratch/sta/$top
mkdir -p "$w"
abc="strash;ifraig;scorr;dc2;strash;dch,-f;map,-D,$d;topo;buffer,-p;upsize,-D,$d;dnsize,-D,$d"
"$root/scripts/dev.sh" yosys -q -p "read_verilog -noautowire $*; synth -flatten -top $top; \
    dfflibmap -liberty $slow; abc -liberty $slow -script +$abc; opt_clean -purge; \
    write_verilog -noattr $w/net.v" >/dev/null
cat > "$w/sta.tcl" <<TCL
read_liberty $root/$slow
read_verilog $root/$w/net.v
link_design $top
create_clock -period 20 [get_ports clk]
set_input_delay 0 -clock clk [delete_from_list [all_inputs] [get_ports clk]]
set_input_delay 5.3 -clock clk [get_ports -quiet {imem_rdata* instr*}]
set_output_delay 0 -clock clk [all_outputs]
set_false_path -from [get_ports rst_n]
report_checks -path_delay max -group_path_count 100000 -endpoint_path_count 1 -format end
report_checks -path_delay max -format full -fields {net}
TCL
podman run --rm -v "$root:$root:z" ghcr.io/librelane/librelane:3.1.0.dev3 \
    sta -no_splash -exit "$root/$w/sta.tcl" 2>&1 | grep -v "^Warning" > "$w/report.txt"
# each flip-flop's Q net names its register
python3 - "$w/net.v" "$w/report.txt" <<'PY'
import re, sys
q, cur = {}, None
for line in open(sys.argv[1]):
    m = re.match(r'\s*sg13cmos5l_\w*df\w* (\S+) \(', line)
    if m: cur = m.group(1)
    m = re.match(r'\s*\.Q\((.*?)\s*(\[\d+\])?\s*\),?$', line)
    if m and cur: q[cur], cur = m.group(1).lstrip('\\'), None
worst, rest = {}, []
for line in open(sys.argv[2]):
    m = re.match(r'(\S+)/D \(\S+\)\s+[\d.]+\s+([\d.]+)', line)
    if m:
        reg = q.get(m.group(1), m.group(1))
        worst[reg] = max(worst.get(reg, 0.0), float(m.group(2)))
    elif worst:
        rest.append(line)
for reg, t in sorted(worst.items(), key=lambda kv: -kv[1])[:int(sys.argv[3]) if len(sys.argv) > 3 else 15]:
    print(f"{t:6.2f}  {reg}")
print(''.join(l for l in rest if re.match(r'(Startpoint|Endpoint)|\s+[\d.]+\s+data arrival', l)), end='')
PY
