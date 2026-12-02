// test/formal/placement.sby, in ts_sm's scope (ts_sm.v includes it as ts_sm_props.vh): a
// timed write on time to a timed output leaves the queue in its clock with its delay and its
// level, or later with `late` set (or dropped with `late` set in strict mode), never earlier;
// once it heads the queue, it leaves the first clock the SM runs at or after its own. Never wrong
// silently.
// The queue itself is watched in placement_twq.vh; here we constrain chip time and host
// changes while the queue is active, check the core's routing from ts_twq to te_*/late, and
// check strict-mode drops on issue.
reg        f_init = 1'b1;
reg [23:0] f_now;                                 // now, the clock before
reg        f_exp_late;                            // late must be 1 next clock

always @(posedge clk) begin
    f_init     <= 1'b0;
    f_now      <= now;
    f_exp_late <= rst_n && !reset[0] && ((run[0] && pll_v[0]) || (g_c[0].wr && late_d));
end

always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init) begin
        assume (now_n == now + 24'd1 && now == f_now + 24'd1);
        assume (g_to[0].lost == 2'b00);
        if (g_c[0].qn != 3'd0 || (g_c[0].wr && qw))
            assume (!(h_we && (h_addr == 6'h04 || h_addr == 6'h35 || h_addr == 6'h3C)));
    end
    if (!f_init && rst_n) begin
        if (h_p0 && run[0] && ar_v_v[0])
            assert (te_we[0] && te_d[7:0] == ar_d_v[7:0] && te_val[0] == ar_val_v[0]);
        if (h_p1 && run[0] && ar_v_v[j_p1])
            assert (te_we[1] && te_d[15:8] == ar_d_v[8*j_p1 +: 8] && te_val[1] == ar_val_v[j_p1]);
        if (!reset[0] && g_c[0].wr && tw_ok && !on_time) begin
            assert (late_d);
            if (strict)
                assert (!qw && !out_imm && !set_imm);
        end
        if (f_exp_late)
            assert (late[0]);
    end
end

// strict drop at issue (queue covers are in placement_twq.vh)
always @(*) if (!f_init && rst_n)
    cover (!reset[0] && g_c[0].wr && tw_ok && !on_time && strict && !late[0]);
