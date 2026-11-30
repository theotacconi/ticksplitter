// test/formal/placement.sby, in ts_sm's scope (ts_sm.v includes it as ts_sm_props.vh): a
// timed write on time to a timed output leaves the queue in its clock with its delay and its
// level, or later with `late` set, never earlier; once it heads the queue, it leaves the first
// clock the SM runs at or after its own. Never wrong silently.
// One write is watched, any one (f_pick): every on-time write is covered. Inputs are free (any
// instruction stream, host traffic, events, FIFOs, run / STEP, CTRL.RESET), but for:
// - chip time counts: now_n = now + 1, now one more each clock;
// - the host leaves PIN_MASK and OUT_TIMED alone while the write waits, and no higher SM takes
//   its timed output (the chip has one SM);
// - the write waits less than 2^22 clocks past its clock (84 ms at 50 MHz; the queue compares
//   clocks over half the 2^24 wrap, so a SM stopped 2^23 clocks with a write queued sees it on
//   time again).
reg        f_init = 1'b1;
(* anyseq *) wire f_pick, f_ch;
reg        w_act, w_c, w_v, w_sup;
reg [31:0] w_t;
reg [1:0]  w_i;                                   // its place in the queue
reg [23:0] f_now;                                 // now, the clock before
integer    f_j;
wire [3:0] w_pin  = w_c ? otimed[11:8] : otimed[3:0];
wire [3:0] f_pin  = f_ch ? otimed[11:8] : otimed[3:0];
wire       f_live = rst_n & ~reset;               // CTRL.RESET or the chip's empties the queue
wire       f_step = run & f_live;
wire       w_pop  = w_act & f_step & {1'b0, w_i} < npop;
wire [23:0] w_age = now_n - w_t[31:8];            // >= 0: its clock is now + 1 or past
wire       w_new  = f_step & f_pick & ~w_act & qw & on_time & ~qw_l & tout_on[f_ch] & qw_m[f_pin];

always @(posedge clk) begin
    f_init <= 1'b0;
    f_now  <= now;
    if (!f_live | (w_act & ~w_pop & f_step & flush_q) | w_pop)
        w_act <= 1'b0;
    else if (w_new) begin
        w_act <= 1'b1;  w_c <= f_ch;  w_t <= t_cur;  w_v <= qw_v[f_pin];  w_sup <= 1'b0;
        w_i <= q_left[1:0];
    end else if (w_act & f_step) begin
        w_i <= w_i - npop[1:0];
        if (qw & ~qw_l & qw_m[w_pin] & t_cur == w_t)
            w_sup <= 1'b1;                        // a later write to its pin at its instant
    end
end

always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init) begin
        assume (now_n == now + 24'd1 && now == f_now + 24'd1);
        assume (tout_lost == 2'b00);
        if (w_act || w_new)
            assume (!(h_we && (h_addr == 6'h04 || h_addr == 6'h35)));
        if (w_act)
            assume (w_age[23] || w_age < 24'h400000);
    end
    if (!f_init && rst_n) begin
        if (w_pop && w_age == 24'd0)              // in its clock: exact
            assert (te_we[w_c] && te_d[8*w_c +: 8] == w_t[7:0] && (w_sup || te_val[w_c] == w_v));
        if (w_pop && w_age != 24'd0)              // later, never earlier: late
            assert (late_d && !w_age[23]);
        if (w_act && f_step && w_i == 2'd0 && !w_age[23])
            assert (w_pop);
        // invariants for k-induction: the watched write is in the queue as it was written, the
        // links between entries and the head's lateness are what the queue computed
        assert (q_n <= 3'd4);
        if (w_act) begin
            assert ({1'b0, w_i} < q_n);
            assert (q_t[w_i] == w_t && !q_l[w_i] && !q_f[w_i] && q_m[w_i][w_pin]);
            assert (w_sup || q_v[w_i][w_pin] == w_v);
            assert (tout_on[w_c]);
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
wire [23:0] q_age0 = now - q_t[0][31:8];          // >= 0: the head's clock is now or past

// not vacuous: a watched write leaves exact from the back of a full queue, one leaves late
always @(*) if (!f_init && rst_n) begin
    cover (w_pop && !late_d && w_i == 2'd3);
    cover (w_pop && !late && w_age != 24'd0);
    cover (w_pop && !late_d && w_sup);
end
