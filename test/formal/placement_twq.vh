// test/formal/placement.sby, in ts_twq's scope (ts_twq_props.vh): watches any on-time write to
// a timed output inside the queue, checks queue invariants and strict-mode drop behavior.
reg        f_q_init = 1'b1;
(* anyseq *) wire f_pick, f_ch;
reg        w_act, w_c, w_v, w_sup;
reg [31:0] w_t;
reg [1:0]  w_i;                                   // its place in the queue
integer    f_j;
wire [3:0] w_pin  = w_c ? ot[11:8] : ot[3:0];
wire [3:0] f_pin  = f_ch ? ot[11:8] : ot[3:0];
wire       f_live = rst_n & ~reset;               // CTRL.RESET or the chip's empties the queue
wire       f_step = run & f_live;
wire       w_pop  = w_act & f_step & {1'b0, w_i} < npop;
wire [23:0] w_age = now_n - w_t[31:8];            // >= 0: its clock is now + 1 or past
wire       w_new  = f_step & f_pick & ~w_act & qw & qw_on & ~qw_l & to[f_ch] & qw_m[f_pin];

always @(posedge clk) begin
    f_q_init <= 1'b0;
    if (!f_live | (w_act & ~w_pop & f_step & flush) | w_pop)
        w_act <= 1'b0;
    else if (w_new) begin
        w_act <= 1'b1;  w_c <= f_ch;  w_t <= qw_t;  w_v <= qw_v[f_pin];  w_sup <= 1'b0;
        w_i <= q_left[1:0];
    end else if (w_act & f_step) begin
        w_i <= w_i - npop[1:0];
        if (qw & ~qw_l & qw_m[w_pin] & qw_t == w_t)
            w_sup <= 1'b1;                        // a later write to its pin at its instant
    end
end

wire [23:0] q_age0 = (now_n - 24'd1) - q_t[0][31:8]; // >= 0: the head's clock is now or past
always @(*) if (!f_q_init) begin
    if (w_act)
        assume (w_age[23] || w_age < 24'h400000);
end
always @(*) begin
    f_j = 0;
    if (!f_q_init && rst_n) begin
    if (w_pop && w_age == 24'd0) begin
        if (!strict || pr[w_i])
            assert (ar_v[w_c] && ar_d[8*w_c +: 8] == w_t[7:0] && (w_sup || ar_val[w_c] == w_v));
        else
            assert (pl_late && cdrop);            // strict: conflicting write dropped with late set
    end
    if (w_pop && w_age != 24'd0) begin
        assert (pl_late && !w_age[23]);           // later, never earlier: late
        if (strict)
            assert (ar_v == 2'b00 && pp_om == 16'd0 && pp_dm == 16'd0);
    end
    if (w_act && f_step && w_i == 2'd0 && !w_age[23])
        assert (w_pop);
    if (f_step && lp && strict)
        assert (ar_v == 2'b00 && pp_om == 16'd0 && pp_dm == 16'd0 && pl_late);
    // invariants for k-induction: the watched write is in the queue as it was written, the
    // links between entries and the head's lateness are what the queue computed
    assert (q_n <= 3'd4);
    if (w_act) begin
        assert ({1'b0, w_i} < q_n);
        assert (q_t[w_i] == w_t && !q_l[w_i] && !q_f[w_i] && q_m[w_i][w_pin]);
        assert (w_sup || q_v[w_i][w_pin] == w_v);
        assert (to[w_c]);
        for (f_j = 0; f_j < 4; f_j = f_j + 1)
            if (f_j > w_i && f_j < q_n && q_t[f_j] == w_t && !q_l[f_j] && q_m[f_j][w_pin])
                assert (w_sup);
    end
    if (q_n > 3'd1) assert (q_c[1] == (!q_f[1] && q_t[1][31:8] == q_t[0][31:8]));
    if (q_n > 3'd2) assert (q_c[2] == (!q_f[2] && q_t[2][31:8] == q_t[1][31:8]));
    if (q_n > 3'd3) assert (q_c[3] == (!q_f[3] && q_t[3][31:8] == q_t[2][31:8]));
    if (q_n > 3'd0) assert (h_late == (q_f[0] || !q_age0[23]));
    end
end

always @(*) if (!f_q_init && rst_n) begin
    cover (w_pop && !pl_late && w_i == 2'd3);
    cover (w_pop && !strict && w_age != 24'd0);
    cover (w_pop && !pl_late && w_sup);
    cover (w_pop && strict && pl_late);
end
