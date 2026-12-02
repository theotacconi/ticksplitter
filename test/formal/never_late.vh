// never_late.sby, in ts_sm's scope: in strict mode (MISC[2]) nothing leaves late. A timed write
// that is not on time (T - now < 512 ticks) is dropped, not queued and not written now; a PAU TX
// start the PAU finds late is dropped. The queue's half is never_late_twq.vh.
always @(*) if (rst_n) begin
    if (strict && tw_ok && !on_time)
        assert (!qw && !out_imm && !set_imm);
    if (strict && p_ctl_op && pau_late)
        assert (!p_ctl_we);
end
