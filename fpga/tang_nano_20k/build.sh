#!/usr/bin/env bash
# Open-source Tang Nano 20K build of Ticksplitter (1 SM, as taped out):
# Yosys -> nextpnr-himbaechel (Gowin) -> Apicula.
#
#   ./build.sh          synthesize, place & route at 27 MHz, pack build/tang_top.fs
#   ./build.sh load     ... then load into SRAM (lost on power cycle)
#   ./build.sh flash    ... then write to the on-board SPI flash
#
# Tools from oss-cad-suite, or override, e.g. with the pip-installable YoWASP builds:
#   YOSYS=yowasp-yosys NEXTPNR=yowasp-nextpnr-himbaechel-gowin ./build.sh
set -euo pipefail
cd "$(dirname "$0")"

YOSYS=${YOSYS:-yosys}
NEXTPNR=${NEXTPNR:-nextpnr-himbaechel}
GOWIN_PACK=${GOWIN_PACK:-gowin_pack}
LOADER=${LOADER:-openFPGALoader}

DEVICE=GW2AR-LV18QN88C8/I7
FAMILY=GW2A-18C
SRC="../../src/spi.v ../../src/ticksplitter.v ../../src/ts_sm.v ../../src/pau.v \
     ../../src/fifo.v ../../src/tick_in.v ../../src/imem.v ../../src/fifo_ram.v \
     ../../src/tt_um_theotacconi_ticksplitter.v tick_line_gowin.v tang_top.v"

mkdir -p build
# Use abc -lut 4 instead of abc9: abc9 folds constant-input ALU carry chains (tick_line_gowin.v),
# and abc -lut 4:8 inflates wide MUX2_LUT5..8 trees. opt_merge collapses shared !rst_n inverters.
$YOSYS -q -l build/yosys.log -p "read_verilog $SRC; \
    synth_gowin -family gw2a -top tang_top -run begin:map_luts; \
    opt_merge; abc -lut 4; opt_merge; clean; \
    synth_gowin -family gw2a -top tang_top -run map_cells:; \
    opt_clean -purge; select -assert-none t:\$buf; \
    write_json build/tang_top.json"
$NEXTPNR --json build/tang_top.json --write build/pnr.json --device "$DEVICE" \
    --vopt family=$FAMILY --vopt cst=tang_nano_20k.cst --freq 27 --log build/pnr.log
$GOWIN_PACK -d $FAMILY -o build/tang_top.fs build/pnr.json
grep -E "Max frequency" build/pnr.log | tail -1

case "${1:-}" in
    load)  $LOADER -b tangnano20k build/tang_top.fs ;;
    flash) $LOADER -b tangnano20k -f build/tang_top.fs ;;
    "")    ;;
    *)     echo "usage: $0 [load|flash]" >&2; exit 2 ;;
esac
