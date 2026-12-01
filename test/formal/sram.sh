#!/usr/bin/env bash
# The chip's memories against their flip-flop models: imem_sram.v and fifo_ram_sram.v, on IHP's
# SRAM model (FUNCTIONAL, at the PDK commit the flow uses), are the same state machines as
# imem.v and fifo_ram.v. equiv_make pairs every word of the arrays and rdata (the macro's words
# renamed onto the model's), so the state is matched whole and one step from equal states is the
# whole proof (equiv_simple, then equiv_induct): a pair left unproven is a real difference. The pair count is asserted (16 bits of rdata,
# 256 x 16 of array), and a mutant of each wrapper must fail. Needs yosys (the container).
#
#   test/formal/sram.sh
set -euo pipefail
root=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
cd "$root"
pdk=89d42ee6d2fd9b50b86a1aada6fee6673c3e6008
models=(RM_IHPSG13_1P_core_behavioral_bm_bist.v RM_IHPSG13_1P_256x16_c2_bm_bist.v)
mkdir -p .pdk_lib
for f in "${models[@]}"; do
    [ -f ".pdk_lib/$f" ] || curl -sfL -o ".pdk_lib/$f" \
        "https://raw.githubusercontent.com/IHP-GmbH/IHP-Open-PDK/$pdk/ihp-sg13g2/libs.ref/sg13g2_sram/verilog/$f"
done

prove() {  # <model> <module> <sram wrapper> <run name>: 0 if every pair is proved
    {
        echo "read_verilog src/$1"
        echo "rename $2 gold"
        echo "read_verilog -DFUNCTIONAL -DSYNTHESIS ${models[*]/#/.pdk_lib/} $3"
        echo "rename $2 gate"
        echo "hierarchy; proc; flatten; opt_clean; memory_map; opt_clean; cd gate"
        for k in $(seq 0 255); do echo "rename u_sram.i_SRAM_1P_behavioral_bm_bist.memory[$k] mem[$k]"; done
        echo "cd ..; equiv_make gold gate eq; hierarchy -top eq"
        echo "select -assert-count $((16 + 256 * 16)) t:\$equiv"
        echo "equiv_simple; equiv_induct -seq 1; equiv_status -assert"
    } > "$d/$4.ys"
    yosys -q -s "$d/$4.ys" > "$d/$4.log" 2>&1
}

d=$(mktemp -d)
trap 'rm -rf "$d"' EXIT
runs=()
while IFS='|' read -r model module wrapper line mutant; do
    text=$(<"src/$wrapper")
    [ "${text/"$line"/}" != "$text" ] || { echo "FAIL mutant line not in $wrapper"; exit 1; }
    echo "${text/"$line"/"$mutant"}" > "$d/$wrapper"
    prove "$model" "$module" "src/$wrapper" "$module" & runs+=("$!:$module:$wrapper equals $model")
    prove "$model" "$module" "$d/$wrapper" "$module.mut" & runs+=("$!:$module.mut:$wrapper, $mutant: fails")
done <<'EOF'
imem.v|imem|imem_sram.v|.A_REN       (~we),|.A_REN       (1'b1),
fifo_ram.v|fifo_ram|fifo_ram_sram.v|.A_REN       (re & ~we),|.A_REN       (re),
EOF
fail=0
for r in "${runs[@]}"; do
    IFS=: read -r pid name what <<< "$r"
    wait "$pid" && got=proved || got=$(grep -o 'unproven \$equiv' "$d/$name.log" || echo error)
    if [ "$got" = "$([[ $name == *.mut ]] && echo 'unproven $equiv' || echo proved)" ]; then echo "ok   $what"
    else echo "FAIL $what"; tail -5 "$d/$name.log"; fail=1; fi
done
exit $fail
