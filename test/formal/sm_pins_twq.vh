// test/formal/sm_pins.sby, in ts_twq's scope (ts_twq_props.vh): every entry in the
// timed-write queue and every write it leaves keeps to the pins queued via qw_m since the
// last reset.
(* keep *) wire [15:0] f_pin_mask_w;
reg        f_q_init = 1'b1;
(* keep *) reg [15:0] f_q_allowed;
always @(posedge clk) begin
    f_q_init <= 1'b0;
    if (!rst_n || reset)
        f_q_allowed <= 16'd0;
    else if (run && qw)
        f_q_allowed <= f_q_allowed | qw_m;
end
always @(*) if (!f_q_init && rst_n) begin
    assert (q_n <= 3'd4);
    if (q_n > 3'd0) assert ((q_m[0] & ~f_q_allowed) == 16'd0);
    if (q_n > 3'd1) assert ((q_m[1] & ~f_q_allowed) == 16'd0);
    if (q_n > 3'd2) assert ((q_m[2] & ~f_q_allowed) == 16'd0);
    if (q_n > 3'd3) assert ((q_m[3] & ~f_q_allowed) == 16'd0);
    assert (((nx_om | nx_dm) & ~f_q_allowed) == 16'd0);
    assert (((om | dm) & ~f_q_allowed) == 16'd0);
    if (ar_v[0]) assert (f_q_allowed[ot[3:0]]);
    if (ar_v[1]) assert (f_q_allowed[ot[11:8]]);
end

always @(*) if (!f_q_init && rst_n) begin
    cover (q_n == 3'd4);
    cover (q_n != 3'd0 && (q_m[0] & ~f_pin_mask_w) != 16'd0);
end
