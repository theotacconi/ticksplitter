# tick.sdc - the delay lines (tick_line_cells.v), for place-and-route (pnr.sdc) and sign-off.
#
# Timed inputs and the reference line: the latches sample their line asynchronously; a bank
# closes on one clock edge and its encoder has half a period to the flip-flops of the other.
set tick_lat [get_cells -hierarchical -filter "ref_name==sg13cmos5l_dlhrq_1 || ref_name==sg13cmos5l_dllrq_1"]
if {[llength $tick_lat] != 3 * 452} { error "tick.sdc: [llength $tick_lat] tick latches, not 3 x 452" }
set_false_path -to [get_pins -of_objects $tick_lat -filter "lib_pin_name==D"]
set_max_delay 9.0 -from $tick_lat
# Timed outputs: the placers' lines are delays by design, up to the pads.
set_false_path -to [get_ports {uo_out[*] uio_out[*]}]
# The reference line carries the clock as data: the clock stops at its first tap (its timing arc
# off), or CTS builds a tree on every tap (226 trees, 678 buffers) and the line is no longer a line.
set ref_in [get_cells {u_ref.u_line.g_tap[0].u_buf}]
if {[llength $ref_in] != 1} { error "tick.sdc: the reference line's first tap not found" }
set_disable_timing -from A -to X $ref_in
