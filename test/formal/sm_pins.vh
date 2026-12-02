// test/formal/sm_pins.sby: a pin outside PIN_MASK is never the SM's. PIN_MASK may change
// while the SM runs and a write already queued keeps the mask it was issued under, so the
// pins allowed are every mask in force since the last reset (chip or CTRL.RESET, which
// empties the queues). Every input is free: any instruction stream, host writes at any
// time, any events and FIFO states.
(* keep *) wire [15:0] f_q_allowed_w;
reg        f_init = 1'b1;
reg [15:0] f_allowed;
always @(posedge clk) begin
    f_init <= 1'b0;
    if (!rst_n || reset[0])
        f_allowed <= (g_c[0].hw && h_addr == 6'h04) ? h_wdata : pin_mask;
    else
        f_allowed <= f_allowed | pin_mask | ((g_c[0].hw && h_addr == 6'h04) ? h_wdata : 16'd0);
end
always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init && rst_n) begin
        assert ((out_we & ~(f_allowed | pin_mask)) == 16'd0);
        assert ((dir_we & ~(f_allowed | pin_mask)) == 16'd0);
        if (te_we[0]) assert (f_allowed[pl_pin[3:0]] | pin_mask[pl_pin[3:0]]);
        if (te_we[1]) assert (f_allowed[pl_pin[7:4]] | pin_mask[pl_pin[7:4]]);
        if (pau_on[0]) assert (pin_mask[pau_pin]);
        if (pau_on[1]) assert (pin_mask[pau_pin + 4'd1]);
        // the contract placer.vh assumes: edges only on the placers in use, each claimed,
        // on two pins, none a higher SM has
        assert ((te_we & ~pl_on) == 2'b00);
        if (pl_on[0]) assert (g_c[0].otimed_r[4] && pin_mask[pl_pin[3:0]]);
        if (pl_on[1]) assert ((j_p1 ? g_c[0].otimed_r[12] : g_c[0].otimed_r[4]) && pin_mask[pl_pin[7:4]]);
        assert (!(pl_on == 2'b11 && pl_pin[3:0] == pl_pin[7:4]));
        assert ((to & g_to[0].lost) == 2'b00);
        // invariant for k-induction: what waits in the queue keeps to the same pins
        assert ((f_q_allowed_w & ~(f_allowed | pin_mask)) == 16'd0);
    end
end

// not vacuous (sby -f sm_pins.sby cover): the SM writes pins, directions, timed outputs and the
// PAU's under a mask that leaves pins out (queue covers are in sm_pins_twq.vh)
always @(*) if (!f_init && rst_n) begin
    cover (out_we != 16'd0 && pin_mask != 16'hFFFF);
    cover (dir_we != 16'd0 && pin_mask != 16'hFFFF);
    cover (te_we[0] && pin_mask != 16'hFFFF);
    cover (pau_on[0] && pin_mask != 16'hFFFF);
end
