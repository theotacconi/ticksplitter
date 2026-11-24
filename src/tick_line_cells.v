// tick_line_cells.v - the delay lines on silicon: CMOS5L standard cells placed by hand-written
// instances (kept through synthesis and resizing: src/config.json RSZ_DONT_TOUCH_RX). Same
// ports as the simulation models in tick_line.v.
//
// tick_line:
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

// tick_out: d runs down 512 buf_1 (a clock in the fast corner is about 440); a tree of mux2_1
// takes tap 16 sel[8:4] into a 16-tap fine line, and a second tree its tap sel[3:0]. Explicit
// mux2 cells: an AOI with its own select inverter keeps its output when both inputs agree, as
// the taps the select moves between do (the line behind the last edge holds one level);
// synthesized logic could glitch.
module tick_out (
    input  wire       d,
    input  wire [8:0] sel,
    output wire       q
);

    wire [512:0] t;
    wire [15:0]  f;
    wire [62:0]  c;                   // coarse tree: leaves c[31 +: 32], root c[0]
    wire [30:0]  m;                   // fine tree: leaves m[15 +: 16], root m[0]
    assign t[0] = d;

    genvar k;
    generate
        for (k = 0; k < 512; k = k + 1) begin : g_tap
            (* keep *) sg13cmos5l_buf_1 u_buf (.A(t[k]), .X(t[k+1]));
        end
        for (k = 0; k < 15; k = k + 1) begin : g_fine
            (* keep *) sg13cmos5l_buf_1 u_buf (.A(f[k]), .X(f[k+1]));
        end
        for (k = 0; k < 32; k = k + 1) begin : g_cl
            assign c[31 + k] = t[16 * k];
        end
        for (k = 0; k < 16; k = k + 1) begin : g_fl
            assign m[15 + k] = f[k];
        end
        // node i of a tree takes children 2 i + 1 and 2 i + 2 on the select bit of its depth
        for (k = 0; k < 31; k = k + 1) begin : g_cm
            (* keep *) sg13cmos5l_mux2_1 u_mux (.A0(c[2*k+1]), .A1(c[2*k+2]),
                                                .S(sel[8 - $clog2(k + 2) + 1]), .X(c[k]));
        end
        for (k = 0; k < 15; k = k + 1) begin : g_fm
            (* keep *) sg13cmos5l_mux2_1 u_mux (.A0(m[2*k+1]), .A1(m[2*k+2]),
                                                .S(sel[3 - $clog2(k + 2) + 1]), .X(m[k]));
        end
    endgenerate

    assign f[0] = c[0];
    assign q    = m[0];

endmodule

`default_nettype wire
