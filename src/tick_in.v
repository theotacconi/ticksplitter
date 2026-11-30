// tick_in.v - an input pin's edges in time finer than the clock: the tick line (tick_line.v)
// frozen twice a clock, and the number of taps the newest edge had travelled each time.
//
//   clk   ____|‾‾‾‾‾‾‾‾‾|_________|‾‾‾
//   half   A  |    B    |
//             r - 20    r - 10    r
//             ql froze  qh froze  registered
//
// At each rising edge r, for the two halves of the clock before, in time order:
//   ev[0], k0  an odd number of edges in half A (low, ended by the rising edge r - 20), the
//              newest k0 + 1.5 taps (± half a tap) before r - 20
//   ev[1], k1  the same for half B (high, ended by the falling edge r - 10), before r - 10
//   lvl        the level at r - 10
// Two edges inside one half (a pulse shorter than half a period) are not seen. A tap's delay
// differs between rising and falling edges and with the corner: the reference line (an input
// whose edges are the clock's own) measures both.
//
// LEAD: the encoders start at tap LEAD and add it to k. The reference line needs it: its din is
// the clock, taken from the clock tree above the latches' gates, so the edge that freezes a bank
// is already in the line when the bank closes (ts16: 111 / 90 / 37 ps ahead in the fast /
// typical / slow corner, two fast taps), and taps 0..2 would read the new level. 16 taps
// (>= 0.7 ns) keep it out; the line still holds half a clock behind them (159 taps fast).

`default_nettype none

// tick_enc: the newest edge in a frozen line, in two steps: the ends of the 14 groups of 16 taps
// (each a majority of three: a latch that missed by a hair is outvoted) find the first group
// whose end is older than tap 0; then that group's 18 taps, filtered the same way, the first
// older tap in it. Combinational, inside the half the bank stays frozen (10 ns at 50 MHz).
module tick_enc (
    input  wire [225:0] q,
    output wire         lvl,          // the newest level (taps 0..2)
    output reg  [7:0]   k             // the newest edge was between taps k and k + 1
);

    function maj(input m0, input m1, input m2);
        maj = (m0 & m1) | (m0 & m2) | (m1 & m2);
    endfunction

    assign lvl = maj(q[0], q[1], q[2]);

    // y[g]: group g's end (tap 16 g + 16) older than tap 0; first[g]: the first such group
    wire [13:0] y, first, seen;       // seen[g]: some group below g
    assign seen[0] = 1'b0;
    genvar g;
    generate
        for (g = 0; g < 14; g = g + 1) begin : g_grp
            assign y[g]     = maj(q[16*g+15], q[16*g+16], q[16*g+17]) ^ lvl;
            assign first[g] = y[g] & ~seen[g];
            if (g < 13) begin : g_seen
                assign seen[g+1] = seen[g] | y[g];
            end
        end
    endgenerate

    // that group's 18 taps (one-hot AND-OR) and the first older one: tap 16 g + j + 1
    reg [17:0] slice;
    reg [3:0]  grp, tap;
    integer i;
    always @* begin
        slice = 18'd0;
        grp   = 4'd0;
        for (i = 0; i < 14; i = i + 1) begin
            slice = slice | ({18{first[i]}} & q[16*i +: 18]);
            grp   = grp   | ({4{first[i]}} & i[3:0]);
        end
        tap = 4'd15;
        for (i = 15; i >= 0; i = i - 1)
            if (maj(slice[i], slice[i+1], slice[i+2]) ^ lvl)
                tap = i[3:0];
        k = {grp, tap};
    end

endmodule

module tick_in #(
    parameter LEAD = 0
) (
    input  wire       clk,
    input  wire       rst_n,
    input  wire       din,
    output reg  [1:0] ev,
    output reg  [7:0] k0,
    output reg  [7:0] k1,
    output reg        lvl
);

    wire [225:0] qh, ql;
    wire         lh, ll;
    wire [7:0]   kh, kl;
    tick_line u_line (.clk(clk), .rst_n(rst_n), .din(din), .qh(qh), .ql(ql));
    // taps from LEAD on; the far end repeats the oldest tap
    wire [225:0] eh, el;
    generate
        if (LEAD == 0) begin : g_all
            assign eh = qh;
            assign el = ql;
        end else begin : g_lead
            assign eh = {{LEAD{qh[225]}}, qh[225:LEAD]};
            assign el = {{LEAD{ql[225]}}, ql[225:LEAD]};
        end
    endgenerate
    tick_enc  u_eh   (.q(eh), .lvl(lh), .k(kh));
    tick_enc  u_el   (.q(el), .lvl(ll), .k(kl));

    // ql froze at the rising edge and opens at the falling one: its code is taken there
    reg       a_lvl;
    reg [7:0] a_k;
    always @(negedge clk)
        if (!rst_n) begin
            a_lvl <= 1'b0;
            a_k   <= 8'd0;
        end else begin
            a_lvl <= ll;
            a_k   <= kl + LEAD[7:0];
        end

    // qh froze at the falling edge and opens at this rising one
    always @(posedge clk)
        if (!rst_n) begin
            ev  <= 2'b00;
            k0  <= 8'd0;
            k1  <= 8'd0;
            lvl <= 1'b0;
        end else begin
            ev  <= {lh ^ a_lvl, a_lvl ^ lvl};
            k0  <= a_k;
            k1  <= kh + LEAD[7:0];
            lvl <= lh;
        end

`ifdef FORMAL
    // the properties of the proof being run: test/formal/<proof>.vh, read as tick_in_props.vh
    `include "tick_in_props.vh"
`endif

endmodule

`default_nettype wire
