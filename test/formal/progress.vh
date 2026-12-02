// progress.sby, in ts_sm's scope: no SM waits on another. The core has no arbiter that can make
// one wait: each clock's slot has one holder (the highest SM whose SHARE claims it), each resource
// one owner, every running SM pops its own timed-write queue every clock and each line delivers
// to its owner every clock. Checked here:
// - at most one SM issues in a clock;
// - an SM that runs and holds a slot (one no higher SM claims) issues within 4 clocks, whatever
//   the other SMs do, however long (its own stalls are instructions: they issue, then retry);
// Inputs are free but for chip time counting (now one more each clock, now_n = now + 1).
reg        f_init = 1'b1;
reg [23:0] f_now;
always @(posedge clk) begin
    f_init <= 1'b0;
    f_now  <= now;
end
always @(*) begin
    if (!f_init)
        assume (now == f_now + 24'd1);
    assume (now_n == now + 24'd1);
    assert ((turn & (turn - 1'b1)) == {NCTX{1'b0}});
end

genvar fc;
generate
    for (fc = 0; fc < NCTX; fc = fc + 1) begin : g_fp
        reg  [3:0] above;                        // slots claimed by higher SMs
        integer    q;
        always @(*) begin
            above = 4'd0;
            for (q = fc + 1; q < NCTX; q = q + 1)
                above = above | share_v[9*q +: 4];
        end
        wire [3:0] slots = share_v[9*fc +: 4] & ~above;   // the slots fc holds
        reg  [3:0] f_slots;
        reg  [2:0] f_wait = 3'd0;                    // clocks fc has run, held slots, not issued
        always @(posedge clk) begin
            f_slots <= slots;
            if (!rst_n || !run[fc] || turn[fc] || slots == 4'd0 || slots != f_slots)
                f_wait <= 3'd0;
            else if (f_wait != 3'd7)
                f_wait <= f_wait + 3'd1;
        end
        always @(*) if (!f_init) begin
            assert (f_wait < 3'd4);
            if (run[fc] && slots[now[1:0]])
                assert (turn[fc]);
            if (turn[fc])
                assert (run[fc] && slots[now[1:0]]);
        end
        always @(*) if (!f_init) cover (f_wait == 3'd3 && NCTX > 1);
    end
endgenerate
