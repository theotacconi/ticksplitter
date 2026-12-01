// test/formal/tick_enc.sby: src/tick_in.v's encoder errs by at most one tap whatever the latches
// at an edge resolve to, and a stray latch elsewhere is outvoted. A frozen bank q[j] is the level
// j taps before the freeze; its newest edge is a taps old (taps 0..a-1 show the new level L), the
// one before at least a half clock (92 taps, the slow corner) older, possibly past the line. Free
// (resolved either way): the two latches on each side of an edge, which were changing when the
// bank froze, and one more anywhere at least 3 taps from them (an isolated upset).
// Theorem: with the edge 3 taps in or more the level is L; whenever the level is L, k + 1 is
// within one tap of a (the ideal code, k = a - 1, the edge between taps k and k + 1). An edge 1
// or 2 taps in may be read as the old level: the next half then shows it (tick_in.sby).
// Ages up to 218 taps (half a clock in the fast corner): the newest edge of a half.
// The stray is what the majorities are for: without it, an encoder reading single latches
// meets the same bound (and with two free latches each side, both meet two taps, not one).
`default_nettype none

module tick_enc_check;
    (* anyconst *) reg         f_l;
    (* anyconst *) reg [7:0]   f_a;
    (* anyconst *) reg [8:0]   f_b;            // the edge before, its age
    (* anyconst *) reg [225:0] f_free;         // what the free latches resolved to
    (* anyconst *) reg [7:0]   f_s;            // the stray

    reg [225:0] q;
    integer j;
    always @(*)
        for (j = 0; j < 226; j = j + 1)
            q[j] = (j == f_a - 1 || j == f_a || j == f_b - 1 || j == f_b || j == f_s)
                 ? f_free[j] : f_l ^ (j >= f_a) ^ (j >= f_b);
    wire f_wrong = q[f_s] != (f_l ^ (f_s >= f_a) ^ ({1'b0, f_s} >= f_b));   // the stray resolved wrong

    wire       lvl;
    wire [7:0] k;
    tick_enc u_enc (.q(q), .lvl(lvl), .k(k));

    always @(*) begin
        assume (f_a >= 8'd1 && f_a <= 8'd218);
        assume (f_b >= {1'b0, f_a} + 9'd92);
        assume ({1'b0, f_s} + 9'd4 <= {1'b0, f_a} || {1'b0, f_s} >= {1'b0, f_a} + 9'd3);
        assume ({1'b0, f_s} + 9'd4 <= f_b);
        if (f_a >= 8'd3)
            assert (lvl == f_l);
        if (lvl == f_l)
            assert ({1'b0, k} + 9'd2 >= {1'b0, f_a} && {1'b0, k} <= {1'b0, f_a});
        // not vacuous: the free latches move the code both ways, an edge 2 taps in is read either
        // way, an old edge is found with the one before it in the line, and a wrong stray is
        // outvoted among the level's taps, at a group's end and in the group read
        cover (lvl == f_l && k == f_a - 8'd2);
        cover (lvl == f_l && k == f_a);
        cover (f_a == 8'd2 && lvl == f_l);
        cover (f_a == 8'd2 && lvl != f_l);
        cover (f_a >= 8'd128 && f_b < 9'd226 && lvl == f_l && k == f_a);   // both edges in the line
        cover (f_wrong && f_s <= 8'd2 && f_a >= 8'd6);
        cover (f_wrong && f_s[3:0] == 4'd0 && f_s >= 8'd16 && f_s + 8'd4 <= f_a);
        cover (f_wrong && f_s[7:4] == f_a[7:4] && f_s + 8'd4 <= f_a);
    end
endmodule

`default_nettype wire
