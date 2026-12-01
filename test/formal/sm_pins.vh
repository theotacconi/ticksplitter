// test/formal/sm_pins.sby: a pin outside PIN_MASK is never the SM's. PIN_MASK may change
// while the SM runs and a write already queued keeps the mask it was issued under, so the
// pins allowed are every mask in force since the last reset (chip or CTRL.RESET, which
// empties the queues). Every input is free: any instruction stream, host writes at any
// time, any events and FIFO states.
reg        f_init = 1'b1;
reg [15:0] f_allowed;
always @(posedge clk) begin
    f_init <= 1'b0;
    if (!rst_n || reset)
        f_allowed <= (hw && h_addr == 6'h04) ? h_wdata : pin_mask;
    else
        f_allowed <= f_allowed | pin_mask | ((hw && h_addr == 6'h04) ? h_wdata : 16'd0);
end
always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init && rst_n) begin
        assert ((out_we & ~(f_allowed | pin_mask)) == 16'd0);
        assert ((dir_we & ~(f_allowed | pin_mask)) == 16'd0);
        if (te_we[0]) assert (f_allowed[otimed[3:0]] | pin_mask[otimed[3:0]]);
        if (te_we[1]) assert (f_allowed[otimed[11:8]] | pin_mask[otimed[11:8]]);
        if (pau_on[0]) assert (pin_mask[out_base]);
        if (pau_on[1]) assert (pin_mask[out_base + 4'd1]);
        // the contract placer.vh assumes: edges only on the timed outputs in use, each claimed,
        // on two pins, none a higher SM has
        assert ((te_we & ~tout_on) == 2'b00);
        assert ((tout_on & ~tout[9:8]) == 2'b00);
        assert (!(tout_on == 2'b11 && tout[3:0] == tout[7:4]));
        assert ((tout_on & tout_lost) == 2'b00);
        // invariants for k-induction: what waits to be written keeps to the same pins
        assert (q_n <= 3'd4);
        if (q_n > 3'd0) assert ((q_m[0] & ~(f_allowed | pin_mask)) == 16'd0);
        if (q_n > 3'd1) assert ((q_m[1] & ~(f_allowed | pin_mask)) == 16'd0);
        if (q_n > 3'd2) assert ((q_m[2] & ~(f_allowed | pin_mask)) == 16'd0);
        if (q_n > 3'd3) assert ((q_m[3] & ~(f_allowed | pin_mask)) == 16'd0);
        assert (((nx_om | nx_dm) & ~(f_allowed | pin_mask)) == 16'd0);
    end
end

// not vacuous (sby -f sm_pins.sby cover): the SM writes pins, directions, timed outputs and the
// PAU's under a mask that leaves pins out, fills the queue, and keeps a write queued under a
// mask since narrowed
always @(*) if (!f_init && rst_n) begin
    cover (out_we != 16'd0 && pin_mask != 16'hFFFF);
    cover (dir_we != 16'd0 && pin_mask != 16'hFFFF);
    cover (te_we[0] && pin_mask != 16'hFFFF);
    cover (pau_on[0] && pin_mask != 16'hFFFF);
    cover (q_n == 3'd4);
    cover (q_n != 3'd0 && (q_m[0] & ~pin_mask) != 16'd0);
end
