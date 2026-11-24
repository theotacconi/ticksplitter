// tick_line.v - simulation model of the tick line (tick_line_cells.v on silicon, same ports):
// a tap of TAP ns per buffer (inertial, as a gate swallows a pulse shorter than itself) and the
// two latch banks, qh transparent while clk is high, ql while it is low.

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

`default_nettype wire
