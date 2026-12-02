#!/usr/bin/env bash
# Every check of the repository, in the dev container (Containerfile; podman or docker is all the
# host needs). Each step prints its name, its expected time on a 12-thread laptop, then PASS or
# FAIL with the time it took; the script goes on after a failure and exits 1 if any failed.
#
#   ./reproduce.sh                  every step that needs only the repository
#   ./reproduce.sh --gds DIR        and the steps on a gds run's GDS_logs artifact, unzipped in DIR
#                                   (gh run download <run> -n GDS_logs -D DIR; DIR holds runs/wokwi)
#   ./reproduce.sh --list           the steps
#   ./reproduce.sh STEP ...         only those steps (--gds DIR first if any needs it)
#
# Measured on a 12-thread laptop on 2026-12-02: about 3 h without --gds, 3.8 h more with it
# (gate level is 3.5 h of it: the three corners with routed delays, one after the other).
#
# Not here: the hardening itself (the gds workflow, Tiny Tapeout's action: 3 to 6 hours on
# GitHub) and the board (board/README.md: it needs the bench's hardware).
set -uo pipefail
root=$(cd "$(dirname "$0")" && pwd)
cd "$root"
if [ -z "${TS_IN_CONTAINER:-}" ]; then
    exec scripts/dev.sh env TS_IN_CONTAINER=1 bash "$0" "$@"
fi

PDK=89d42ee6d2fd9b50b86a1aada6fee6673c3e6008     # the PDK commit of the gds runs (info: tt_signoff)
gds=""
[ "${1:-}" = "--gds" ] && { gds=$(realpath "$2"); shift 2;
    [ -d "$gds/runs/wokwi/final" ] || { echo "--gds: no runs/wokwi/final in $gds" >&2; exit 2; }; }

# name | expected time | needs the gds logs | command
STEPS=(
"model|5 min|-|for t in test/model/test_*.py; do python3 \$t || exit 1; done; (cd test/shared && python3 test_devices.py) && python3 test/learn/test_learn.py && python3 test/learn/test_captures.py && python3 board/test_board.py && python3 board/rp2350/test_rp2350.py"
"programs|20 min|-|python3 programs/report.py && git diff --exit-code programs/README.md"
"lint|10 s|-|scripts/lint.sh"
"cocotb|5 min|-|cd test && make clean >/dev/null && make && python3 -m cocotb_tools.check_results results.xml"
"tick|10 s|-|python3 test/tick/test_tick.py"
"sm_fuzz|2 min|-|cd test/lockstep && python3 sm_fuzz.py --programs 30 --cycles 300"
"chip_lockstep|5 min|-|cd test/lockstep && for n in 1 2 4; do python3 chip_lockstep.py --runs 40 --cycles 5000 --n-sm \$n || exit 1; done"
"v1_equiv|2 min|-|cd test/lockstep && python3 v1_equiv.py --runs 20 --cycles 4000"
"top_lockstep|15 s|-|cd test/lockstep && python3 top_lockstep.py --runs 10 --cycles 20000"
"programs_lockstep|80 min|-|cd test/lockstep && python3 programs.py"
"formal|15 min|-|cd test/formal && for p in fifo:prove sm_pins:prove placement:prove placer:prove1 placer:prove2 tick_in:prove tick_enc:prove delivery:prove1 delivery:prove2 events:prove isa:bmc isa:prove; do sby -f \${p%%:*}.sby \${p#*:} >/dev/null || { echo \$p FAIL; exit 1; }; sby -f \${p%%:*}.sby cover >/dev/null || { echo \${p%%:*} cover FAIL; exit 1; }; echo \$p ok; done && yosys -q -s host_wdata_top.ys"
"formal_ctx|10 min|-|cd test/formal && python3 iso_gen.py && for p in iso:c1 iso:c2 progress:n2 progress:n4 progress:cover never_late:n1 never_late:n2 never_late:cover; do sby -f \${p%%:*}.sby \${p#*:} >/dev/null || { echo \$p FAIL; exit 1; }; echo \$p ok; done"
"sram|4 min|-|test/formal/sram.sh"
"formal_mutants|3 min|-|python3 test/formal/mutants.py"
"rtl_mutation|45 min|-|cd test/lockstep && python3 mutation.py --count 24 --seed 2 --benches sm_fuzz,chip_lockstep,top_lockstep --min-score 75 -j 6 --out /tmp/rtl_mutation.md"
"ablation|40 min|-|python3 test/ablation/ablation.py"
"capture|1 s|-|python3 docs/capture/estimate.py"
"predictions|1 s|-|grep -q \$(sha256sum test/silicon/predictions.json | cut -c1-16) agents/KNOWLEDGE.md && echo sealed hash matches"
"signoff|1 s|gds|python3 scripts/tt_signoff.py \$gds/runs/wokwi"
"gate_level|3.5 h|gds|python3 test/gl_sdf.py \$gds/runs/wokwi/final \$root/.pdk_lib/pdk && for c in fast typ slow; do (cd test && make -B GATES=yes GL_SDF=1 CORNER=\$c PDK_ROOT=\$root/.pdk_lib/pdk >/dev/null && python3 -m cocotb_tools.check_results results.xml) || exit 1; done"
"lec|4 min|gds|test/lec/lec.sh \$gds/runs/wokwi/06-yosys-synthesis/*.nl.v \$gds/runs/wokwi/final/nl/*.nl.v"
"placer_ps|15 s|gds|python3 test/timing/placer_ps.py \$gds/runs/wokwi/final/sdf"
"monte_carlo|3 min|gds|for c in nom_fast_1p32V_m40C nom_typ_1p20V_25C nom_slow_1p08V_125C; do python3 test/timing/monte_carlo.py \$(ls \$gds/runs/wokwi/final/sdf/\$c/*.sdf | head -1) 1000 || exit 1; done"
"latch_tau|6 min|gds|python3 test/timing/latch_tau.py \$(ls -d \$gds/runs/wokwi/*-openroad-stapostpnr)"
)

pdk() {  # the PDK's Verilog models for gate level, at the flow's commit
    local base=https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/$PDK/ihp-sg13cmos5l/libs.ref
    for f in sg13cmos5l_io/verilog/sg13cmos5l_io.v sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v \
             sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v \
             sg13cmos5l_sram/verilog/RM_IHPSG13_1P_256x16_c2_bm_bist.v \
             sg13cmos5l_sram/verilog/RM_IHPSG13_1P_core_behavioral_bm_bist.v; do
        local out=.pdk_lib/pdk/ihp-sg13cmos5l/libs.ref/$f
        local src=$base/$f      # cmos5l's sram directory is a symlink to sg13g2's: raw URLs do not follow it
        [[ $f == sg13cmos5l_sram/* ]] && src=${base/sg13cmos5l\/libs.ref/sg13g2/libs.ref}/sg13g2_sram/${f#*/}
        [ -f "$out" ] || { mkdir -p "$(dirname "$out")" && curl -sfL -o "$out" "$src"; } || return 1
    done
}

if [ "${1:-}" = "--list" ]; then
    for s in "${STEPS[@]}"; do IFS='|' read -r n t g _ <<<"$s"; printf "%-18s %-7s %s\n" "$n" "$t" "${g/-/}"; done
    exit 0
fi

want=" $* "
failed=()
for s in "${STEPS[@]}"; do
    IFS='|' read -r name expect needs cmd <<<"$s"
    [ $# -gt 0 ] && [[ $want != *" $name "* ]] && continue
    if [ "$needs" = gds ] && [ -z "$gds" ]; then
        [ $# -gt 0 ] && { echo "== $name needs --gds DIR"; failed+=("$name"); }
        continue
    fi
    [ "$name" = gate_level ] && { pdk || { echo "== PDK models: download failed"; failed+=("$name"); continue; }; }
    echo "== $name (about $expect)"
    t0=$SECONDS
    log=$(mktemp)
    if (export gds root; eval "$cmd") >"$log" 2>&1; then
        tail -n 3 "$log"; echo "== $name PASS in $(( (SECONDS - t0) / 60 )) min $(( (SECONDS - t0) % 60 )) s"
    else
        tail -n 30 "$log"; echo "== $name FAIL in $(( (SECONDS - t0) / 60 )) min $(( (SECONDS - t0) % 60 )) s"
        failed+=("$name")
    fi
    rm -f "$log"
done
[ ${#failed[@]} -eq 0 ] && { echo "all passed"; exit 0; }
echo "failed: ${failed[*]}"; exit 1
