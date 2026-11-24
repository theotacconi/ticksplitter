// tick_line.v - simulation models of the delay lines (tick_line_cells.v on silicon, same ports):
// a tap of TAP ns per buffer (inertial, as a gate swallows a pulse shorter than itself).
//   tick_line  a timed input's line and its two latch banks, qh transparent while clk is high,
//              ql while it is low
//   tick_out   a timed output's line: d delayed by sel taps (coarse taps every 16, then a
//              16-tap fine line; the muxes' own delay is the same for every sel)

`timescale 1ns / 1fs
`default_nettype none

module tick_line #(
    parameter real TAP = 0.0683          // typical corner, routed (G1)
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         din,
    output reg  [225:0] qh,
    output reg  [225:0] ql
);

    wire [226:0] t;
    assign t[0] = din;

    genvar k;
    generate
        for (k = 0; k < 226; k = k + 1) begin : g_tap
            assign #(TAP) t[k+1] = t[k];
        end
    endgenerate

    always @* if (!rst_n) qh = 226'd0; else if (clk)  qh = t[226:1];
    always @* if (!rst_n) ql = 226'd0; else if (!clk) ql = t[226:1];

endmodule

module tick_out #(
    parameter real TAP = 0.0683
) (
    input  wire       d,
    input  wire [8:0] sel,
    output wire       q
);

    wire [512:0] t;
    wire [15:0]  f;
    assign t[0] = d;

    genvar k;
    generate
        for (k = 0; k < 512; k = k + 1) begin : g_tap
            assign #(TAP) t[k+1] = t[k];
        end
        for (k = 0; k < 15; k = k + 1) begin : g_fine
            assign #(TAP) f[k+1] = f[k];
        end
    endgenerate

    assign f[0] = t[{1'b0, sel[8:4], 4'd0}];
    assign q    = f[sel[3:0]];

endmodule

`default_nettype wire
