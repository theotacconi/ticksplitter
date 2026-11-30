// tick_line.v - simulation models of the delay lines (tick_line_cells.v on silicon, same ports):
// a tap of TAP ns per buffer (inertial, as a gate swallows a pulse shorter than itself).
//   tick_line  a timed input's line and its two latch banks: qh freezes at negedge clk, ql at
//              posedge clk, both clear on !rst_n. An event model (one inertial tap, then the
//              last 256 edges): exact while a bank is closed, so at every edge tick_in reads it;
//              not updated while transparent. Under Verilator (no delays) both banks are
//              transparent latches of {226{din}}.
//   tick_out   a timed output's line: d through sel[8:4] groups of 16 coarse taps, then sel[3:0]
//              fine taps (the muxes' own delay is the same for every sel). As on silicon
//              (ts16-ts18), its taps drive no latches: a coarse tap is the reference line's over
//              the placers' default gain (770 / 512), a fine tap, which drives a mux, 5/4 of it.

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

`ifdef VERILATOR
    always @* if (!rst_n) qh = 226'd0; else if (clk)  qh = {226{din}};
    always @* if (!rst_n) ql = 226'd0; else if (!clk) ql = {226{din}};
`else
    localparam [63:0] TAP_FS = TAP * 1.0e6;
    localparam [63:0] MAX_DT = 64'd225 * TAP_FS;

    wire t1;
    assign #(TAP) t1 = din;

    reg [63:0] et   [0:255];
    reg        ev_v [0:255];
    reg [7:0]  wr;
    reg [8:0]  cnt;

    initial begin
        wr  = 8'd0;
        cnt = 9'd0;
        qh  = 226'd0;
        ql  = 226'd0;
    end

    always @(t1) begin
        et[wr]   = $realtime * 1.0e6;
        ev_v[wr] = t1;
        wr       = wr + 8'd1;
        if (cnt < 9'd256)
            cnt = cnt + 9'd1;
    end

    function [225:0] sample;
        input [63:0] now;
        reg [225:0]  q;
        reg [63:0]   dt;
        reg [7:0]    idx;
        integer      k, cur, hi;
        begin
            q   = 226'd0;
            cur = 0;
            for (k = 0; k < cnt && cur < 226; k = k + 1) begin
                idx = wr - 8'd1 - k[7:0];
                if (now > et[idx]) begin
                    dt = now - et[idx];
                    hi = (dt > MAX_DT) ? 226 : (64'd1 + (dt - 64'd1) / TAP_FS);
                    if (hi > cur) begin
                        if (ev_v[idx] !== 1'b0)
                            q = q | ((({226{1'b1}} << cur) & ~({226{1'b1}} << hi)) & {226{ev_v[idx]}});
                        cur = hi;
                    end
                end
            end
            if (cur < 226)
                q = q | (({226{1'b1}} << cur) & {226{1'bx}});
            sample = q;
        end
    endfunction

    always @(negedge clk or negedge rst_n)
        if (!rst_n) qh <= 226'd0;
        else        qh <= sample($realtime * 1.0e6);

    always @(posedge clk or negedge rst_n)
        if (!rst_n) ql <= 226'd0;
        else        ql <= sample($realtime * 1.0e6);
`endif

endmodule

module tick_out #(
    parameter real TAP  = 0.0683 * 512 / 770,
    parameter real FINE = 0.0683 * 640 / 770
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
            assign #(FINE) f[k+1] = f[k];
        end
    endgenerate

    // d and sel change in the same step at the clock edge (on silicon d comes later, through
    // the pin's mux): 1 fs, inertial, so the order a simulator takes them in makes no pulse
    assign f[0] = t[{1'b0, sel[8:4], 4'd0}];
    assign #(1.0e-6) q = f[sel[3:0]];

endmodule

`default_nettype wire
