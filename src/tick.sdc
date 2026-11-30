# tick.sdc - the delay lines (tick_line_cells.v), for place-and-route (pnr.sdc) and sign-off.
#
# Timed inputs and the reference line: the latches sample their line asynchronously; a bank
# closes on one clock edge and its encoder has half a period to the flip-flops of the other.
set tick_lat [get_cells -hierarchical -filter "ref_name==sg13cmos5l_dlhrq_1 || ref_name==sg13cmos5l_dllrq_1"]
if {[llength $tick_lat] != 3 * 452} { error "tick.sdc: [llength $tick_lat] tick latches, not 3 x 452" }
set_false_path -to [get_pins -of_objects $tick_lat -filter "lib_pin_name==D"]
set_max_delay 9.0 -from $tick_lat
# The latches' reset (the pad's rst_n, unsynchronized) needs no timing: at its release the SMs are
# stopped, and the lines' first samples after it reach nothing (ts13: recovery at the falling
# edge, -28 ns in the slow corner at 16.667 ns, the resizer's worst path).
set_false_path -from [get_ports rst_n] -to $tick_lat
# Timed outputs: the placers' lines are delays by design, up to the pads: a push-pull pin's
# level, and an open-drain pin's enable (tt_um_theotacconi_ticksplitter.v).
set_false_path -to [get_ports {uo_out[*] uio_out[*] uio_oe[*]}]
# The reference line carries the clock as data: the clock stops at its first tap (its timing arc
# off), or CTS builds a tree on every tap (226 trees, 678 buffers) and the line is no longer a line.
set ref_in [get_cells {u_ref.u_line.g_tap[0].u_buf}]
if {[llength $ref_in] != 1} { error "tick.sdc: the reference line's first tap not found" }
set_disable_timing -from A -to X $ref_in
# The encoders' flip-flops take a frozen bank at the edge that reopens it: a real race, but the
# path's own delay (the latch, then one gate for the level, four for the code) clears it in the
# fast corner (sign-off: +0.13 ns of hold slack with this 0.05 ns; the clock's jitter is the same
# edge at the latch and the flip-flop, so it cancels, and CTS skew is in the slack). With the
# clock's 0.25 ns uncertainty plus the resizer's 0.2 ns margin, the repair put ~4 ns of delay
# cells on the encoders' shared tail, past their 9 ns in the slow corner (ts7).
set enc_ff [get_cells -of_objects [get_fanout -from [get_pins -of_objects $tick_lat -filter "lib_pin_name==Q"] -endpoints_only -flat]]
set n_line [expr {[llength $tick_lat] / 452}]
if {[llength $enc_ff] < 16 * $n_line || [llength $enc_ff] > 20 * $n_line} {
    error "tick.sdc: [llength $enc_ff] encoder flip-flops for $n_line lines"
}
set_clock_uncertainty -hold 0.05 [get_pins -of_objects $enc_ff -filter "lib_pin_name==CLK"]
