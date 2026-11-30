// test/formal/tick_in.sby, in tick_in's scope (tick_in.v includes it as tick_in_props.vh): every
// input edge gives exactly one event, in the half that first shows it, with the taps it had
// travelled (k = age - 1: between taps k and k + 1), and the level after it; none lost, none
// doubled, as long as edges are at least half a clock apart (ISA.md, Timed inputs).
//
// The line is cut: its banks qh, ql are what this model says. A formal step is half a clock (clk
// toggles every step); at each edge of clk the bank that freezes holds the input over the last
// 226 taps. TH taps span half a clock: any value from 92 (slow corner, 108.6 ps a tap at 50 MHz)
// to 218 (fast, 45.8 ps). In the half before each freeze the input has at most one edge, p taps
// before the freeze (1 <= p <= TH), at least TH taps after the edge before it. The pin is low
// through the reset. The banks are ideal here (every latch resolved): see 3.1 for metastable ones.
(* anyconst *) reg [7:0] f_th;
(* anyseq *)   reg       f_e;
(* anyseq *)   reg [7:0] f_p;
reg        f_init = 1'b1;
reg        f_clk;                          // clk the step before
reg  [8:0] f_a0, f_a1, f_a2;               // the newest three edges' ages at the last freeze, taps
reg        f_l;                            // the level after the newest edge
reg  [1:0] f_id;                           // edges so far, mod 4

function [8:0] older(input [8:0] a);       // an age one half later, saturated past the line
    older = a + {1'b0, f_th} > 9'd511 || a + {1'b0, f_th} < a ? 9'd511 : a + {1'b0, f_th};
endfunction

always @($global_clock) begin
    f_init <= 1'b0;
    f_clk  <= clk;
    if (!rst_n) begin
        {f_a0, f_a1, f_a2} <= {3{9'd511}};
        f_l  <= 1'b0;
        f_id <= 2'd0;
    end else if (f_e) begin
        f_a0 <= {1'b0, f_p};  f_a1 <= older(f_a0);  f_a2 <= older(f_a1);
        f_l  <= ~f_l;
        f_id <= f_id + 2'd1;
    end else begin
        f_a0 <= older(f_a0);  f_a1 <= older(f_a1);  f_a2 <= older(f_a2);
    end
end

// the bank frozen at the edge that began this step: q[j], the level j taps before it
reg [225:0] f_bank;
integer f_j;
always @(*)
    for (f_j = 0; f_j < 226; f_j = f_j + 1)
        f_bank[f_j] = f_l ^ (f_j >= f_a0) ^ (f_j >= f_a1) ^ (f_j >= f_a2);

// what the bank shows: the newest edge at least 2 taps in (the level is a majority of taps 0..2)
wire       v_new = f_a0 >= 9'd2;
wire [1:0] v_id  = v_new ? f_id : f_id - 2'd1;
wire [8:0] v_age = v_new ? f_a0 : f_a1;
wire       v_lvl = v_new ? f_l : ~f_l;
reg  [1:0] v_id1, v_id2, v_id3;            // a step ago, two, three
reg  [8:0] v_age1, v_age2;
reg        v_lvl1;
always @($global_clock) begin
    {v_id3, v_id2, v_id1} <= {v_id2, v_id1, v_id};
    {v_age2, v_age1}      <= {v_age1, v_age};
    v_lvl1                <= v_lvl;
end
reg [1:0] f_up;                            // steps since rst_n rose, to 3
always @($global_clock) f_up <= !rst_n ? 2'd0 : f_up == 2'd3 ? 2'd3 : f_up + 2'd1;

always @(*) begin
    if (f_init)
        assume (!rst_n);
    if (!f_init) begin
        assume (clk != f_clk);
        if (!rst_n)
            assume (!f_e);
        assume (f_th >= 8'd92 && f_th <= 8'd218);
        if (f_e)
            assume (f_p >= 8'd1 && f_p <= f_th && {1'b0, f_p} <= f_a0);
        // the banks: ql froze at the rising edge and is read while clk is high, qh the other way
        if (clk)
            assume (ql == f_bank);
        else
            assume (qh == f_bank);
    end
end

// at a rising edge the outputs take the halves ended two and one steps ago: ev[0], k0 the low
// half (bank of the step before last), ev[1], k1 the high half (the last bank); lvl, its level
wire f_rise = !f_init && clk && !f_clk && rst_n && f_up == 2'd3;
always @(*) if (f_rise) begin
    assert (ev[1] == (v_id1 != v_id2));
    assert (ev[0] == (v_id2 != v_id3));
    if (ev[1]) assert ({1'b0, k1} + 9'd1 == v_age1);
    if (ev[0]) assert ({1'b0, k0} + 9'd1 == v_age2);
    assert (lvl == v_lvl1);
end

// the model itself: a bank shows at most one edge more than the one before, so with the above
// every edge gives one event, and none another
always @(*) if (!f_init && rst_n && f_up != 2'd0) assert (v_id == v_id1 || v_id == v_id1 + 2'd1);

// not vacuous: events in both halves of a clock, at the slow and the fast extreme, an edge seen
// only in the half after its own (p = 1)
always @(*) if (f_rise) begin
    cover (ev == 2'b11 && f_th == 8'd92);
    cover (ev == 2'b11 && f_th == 8'd218);
    cover (ev[1] && v_age1 > {1'b0, f_th});
end
