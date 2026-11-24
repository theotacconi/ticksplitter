// tick_line_cells.v - the tick line on silicon: CMOS5L standard cells placed by hand-written
// instances (kept through synthesis and resizing: src/config.json RSZ_DONT_TOUCH_RX). Same
// ports as the simulation model tick_line.v.
//
// din runs down N sg13cmos5l_buf_1 (one tap: 46 / 68 / 109 ps fast / typ / slow with routed
// parasitics); every tap feeds two latches:
//   qh  dlhrq_1, transparent while clk is high: frozen at the falling edge, for the low half
//   ql  dllrq_1, transparent while clk is low:  frozen at the rising edge, for the high half
// N = 226 covers half a period of 50 MHz in the fast corner (226 x 46 ps = 10.4 ns).

`default_nettype none

module tick_line (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         din,
    output wire [225:0] qh,
    output wire [225:0] ql
);

    wire [226:0] t;
    assign t[0] = din;

    genvar k;
    generate
        for (k = 0; k < 226; k = k + 1) begin : g_tap
            (* keep *) sg13cmos5l_buf_1   u_buf (.A(t[k]), .X(t[k+1]));
            (* keep *) sg13cmos5l_dlhrq_1 u_h   (.D(t[k+1]), .GATE(clk),   .RESET_B(rst_n), .Q(qh[k]));
            (* keep *) sg13cmos5l_dllrq_1 u_l   (.D(t[k+1]), .GATE_N(clk), .RESET_B(rst_n), .Q(ql[k]));
        end
    endgenerate

endmodule

`default_nettype wire
