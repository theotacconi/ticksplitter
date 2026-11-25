# Gowin EDA build (alternative to build.sh):  gw_sh build_gowin.tcl
# Output: impl/pnr/ticksplitter_tang.fs
set_device -name GW2AR-18C GW2AR-LV18QN88C8/I7

foreach f {spi ticksplitter ts_sm pau fifo tick_in imem fifo_ram tt_um_theotacconi_ticksplitter} {
    add_file ../../src/$f.v
}
add_file tick_line_gowin.v
add_file tang_top.v
add_file tang_nano_20k.cst
add_file tang_nano_20k.sdc

set_option -top_module tang_top
set_option -verilog_std v2001
set_option -output_base_name ticksplitter_tang

run all
