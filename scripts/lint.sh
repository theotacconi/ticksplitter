#!/usr/bin/env bash
# The RTL's lint (agents/AGENT.md, Testing): Yosys's hierarchy and checks, then Verilator -Wall on the
# Tiny Tapeout top and on the core alone with 2 and 4 SMs. Fails on any warning. Needs yosys and
# verilator (the container: scripts/dev.sh scripts/lint.sh). Waivers, each with its reason:
# scripts/lint.vlt.
set -euo pipefail
cd "$(git -C "$(dirname "$0")" rev-parse --show-toplevel)"
mapfile -t F < <(ls src/*.v | grep -v -e _sram.v -e sram_blackbox.v -e tick_line_cells.v)
yosys -q -p "read_verilog -DVERILATOR ${F[*]}; hierarchy -check -top tt_um_theotacconi_ticksplitter; proc; check -assert"
W=(scripts/lint.vlt -Wall -Wno-DECLFILENAME -Wno-TIMESCALEMOD -Wno-LATCH)
verilator --lint-only "${W[@]}" --top-module tt_um_theotacconi_ticksplitter "${F[@]}"
for n in 2 4; do
    verilator --lint-only "${W[@]}" --top-module ticksplitter -GN_SM=$n "${F[@]}"
done
echo "lint: clean"
