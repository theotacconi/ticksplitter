// never_late.sby, in ts_twq's scope (each SM's timed-write queue): in strict mode every write the
// queue lets out, a latch write or a timed output's edge, is of an entry due in the next clock,
// T[31:8] = now + 1, at its delay T[7:0]: never after its instant, whatever the program, the host
// (strict turned on and off, RESET, STEP, stops of any length) or the depth of the queue's history.
// A late head pops alone and writes nothing (it is dropped; placement.sby: with `late` set).
// Why: the head pops only when due (q_due[0]); an entry behind it only when it shares its
// predecessor's clock and was on time (q_c), which the invariant below keeps through shifts,
// appends and FLUSH.
reg f_init = 1'b1;
always @(posedge clk) f_init <= 1'b0;
always @(*) if (f_init) assume (!rst_n);
always @(*) if (rst_n && !f_init) begin
    assert (q_n <= 3'd4);
    // q_c: the entry's clock is its predecessor's, and it was queued on time (not forced)
    if (q_vld[1] && q_c[1]) assert (q_t[1][31:8] == q_t[0][31:8] && !q_f[1]);
    if (q_vld[2] && q_c[2]) assert (q_t[2][31:8] == q_t[1][31:8] && !q_f[2]);
    if (q_vld[3] && q_c[3]) assert (q_t[3][31:8] == q_t[2][31:8] && !q_f[3]);
    if (strict) begin
        if (pr[0]) assert (q_t[0][31:8] == now_n);
        if (pr[1]) assert (q_t[1][31:8] == now_n);
        if (pr[2]) assert (q_t[2][31:8] == now_n);
        if (pr[3]) assert (q_t[3][31:8] == now_n);
        if (lp)
            assert (pr == 4'd0 && pp_om == 16'd0 && pp_dm == 16'd0 && pn_om == 16'd0 && pn_dm == 16'd0
                    && ar_v == 2'd0);
        // each timed output's edge at the delay of every entry that moves it
        if (pr[0] && tch0[0]) assert (ar_d[7:0] == q_t[0][7:0]);
        if (pr[1] && tch0[1]) assert (ar_d[7:0] == q_t[1][7:0]);
        if (pr[2] && tch0[2]) assert (ar_d[7:0] == q_t[2][7:0]);
        if (pr[3] && tch0[3]) assert (ar_d[7:0] == q_t[3][7:0]);
        if (pr[0] && tch1[0]) assert (ar_d[15:8] == q_t[0][7:0]);
        if (pr[1] && tch1[1]) assert (ar_d[15:8] == q_t[1][7:0]);
        if (pr[2] && tch1[2]) assert (ar_d[15:8] == q_t[2][7:0]);
        if (pr[3] && tch1[3]) assert (ar_d[15:8] == q_t[3][7:0]);
    end
end
// not vacuous: strict pops of two entries in one clock, and a late head dropped
always @(*) if (rst_n) begin
    cover (strict && pr[1]);
    cover (strict && lp);
end
