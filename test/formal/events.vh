// test/formal/events.sby, in ts_sm's scope (ts_sm.v includes it as ts_sm_props.vh): every event
// delivered to a channel's queue (the SM receiving, the PAU not using the channel) is queued
// behind the events kept before it, with its instant and level, or `overrun` is set; it leaves
// only from the head, unchanged, when the SM takes or drops it, or is discarded by FLUSH or
// CTRL.RESET. One event is watched, any one, on either channel; every input is free.
reg        f_init = 1'b1;
(* anyseq *)   wire f_pick, f_two;          // watch an event; the second of the clock's two
(* anyconst *) reg  f_b;                    // channel B, else A
reg        w_act, w_l;
reg [31:0] w_t;
reg [1:0]  w_i;                             // its place in the queue

// the channel's queue, as the watched channel sees it
wire        c_en   = f_b ? b_en : a_en;
wire [1:0]  c_v    = f_b ? ev_v[3:2] : ev_v[1:0];
wire [1:0]  c_l    = f_b ? ev_l[3:2] : ev_l[1:0];
wire [31:0] c_t0   = f_b ? ev_t[95:64] : ev_t[31:0];
wire [31:0] c_t1   = f_b ? ev_t[127:96] : ev_t[63:32];
wire [2:0]  c_n    = f_b ? eb_n : ea_n;
wire        c_pop  = f_b ? b_pop : a_pop;
wire        c_clr  = f_b ? b_clr : a_clr;
wire [31:0] c_head = f_b ? eb_t[w_i] : ea_t[w_i];
wire        c_hl   = f_b ? eb_l[w_i] : ea_l[w_i];

// the entries kept at the end of this clock, before this clock's deliveries: none after a FLUSH
// or a reset, one fewer after a pop (the SM takes or drops the head)
wire [2:0]  kept   = !rst_n || reset || c_clr ? 3'd0 : c_n - {2'd0, c_pop};
wire        pick   = f_two ? c_v[1] : c_v[0];
wire [2:0]  w_at   = kept + {2'd0, f_two & c_v[0]};     // where the watched one goes
wire        w_new  = rst_n & c_en & f_pick & pick & ~w_act;
reg         w_lost;                                    // the one picked found the queue full

always @(posedge clk) begin
    f_init <= 1'b0;
    w_lost <= w_new && w_at > 3'd3;
    if (w_act & (!rst_n | reset | c_clr | (c_pop & w_i == 2'd0)))
        w_act <= 1'b0;
    else if (w_act & c_pop)
        w_i <= w_i - 2'd1;
    else if (w_new && w_at <= 3'd3) begin
        w_act <= 1'b1;
        w_i   <= w_at[1:0];
        w_t   <= f_two ? c_t1 : c_t0;
        w_l   <= f_two ? c_l[1] : c_l[0];
    end
end

always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init && rst_n) begin
        if (w_lost)
            assert (overrun);
        assert (ea_n <= 3'd4 && eb_n <= 3'd4);
        if (w_act) begin
            assert ({1'b0, w_i} < c_n);
            assert (c_head == w_t && c_hl == w_l);
        end
    end
end

// not vacuous: a watched event leaves the head of a full queue as the SM takes it; one is
// lost to a full queue; one waits at the back of a full queue
always @(*) if (!f_init && rst_n) begin
    cover (w_act && c_pop && w_i == 2'd0 && c_n == 3'd4 && !(f_b ? drop_b : drop_a));
    cover (w_lost);
    cover (w_act && w_i == 2'd3);
end
