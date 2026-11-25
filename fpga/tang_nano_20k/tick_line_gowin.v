// tick_line_gowin.v - Gowin FPGA delay lines for Tang Nano 20K (GW2AR-18), same modules and
// ports as src/tick_line.v.
//
// tick_line:
//   Gowin ALU carry chain (ALU_MODE = 2, I0 = 1, I1 = 0, I3 = 1 -> COUT = CIN, SUM = ~CIN),
//   split into STRIDE sub-chains of 226 ALUs each (fits in a single GW2AR-18 row, <= 256 ALUs;
//   the last SUM of each sub-chain is inverted to feed the next). Every STRIDE-th tap is sampled
//   directly on SUM by Gowin synchronous-preset flip-flops (DFFS for ql on posedge clk, DFFNS
//   for qh on negedge clk) and inverted at the output so !rst_n clears qh/ql to 0 and
//   steady-state polarity matches din without any LUT between ALU.SUM and FF.D.
//
//   At 27 MHz, half a clock period is 18.52 ns. Bench code-density measurements on the Tang Nano
//   20K (Kairos G4) give ~36 ps/tap average including row junctions (~23 ps/tap inside a chain,
//   ~2-4 ns per junction, ~half of raw carry taps empty). With STRIDE = 3 (3 x 226 = 678 ALUs,
//   2 junctions), 226 sampled taps span ~22-24 ns on silicon (~27 ns in nextpnr timing),
//   comfortably covering 18.52 ns while stepping across >1 CLS (2 ALUs) per tap to avoid empty
//   bins. Must be synthesized with abc (not abc9), which otherwise folds constant carry chains.
//
// tick_out:
//   No sub-clock edge placement on the FPGA: q = d (timed output edges land on the clock edge).

`default_nettype none

module tick_line #(
    parameter STRIDE = 3
) (
    input  wire         clk,
    input  wire         rst_n,
    input  wire         din,
    output wire [225:0] qh,
    output wire [225:0] ql
);

    localparam N_TAPS = 226;
    localparam K      = STRIDE;          // STRIDE sub-chains of 226 ALUs (one row each)
    localparam L      = N_TAPS;
    localparam M      = K * L;

    wire              rst = ~rst_n;
    wire [K-1:0]      chain_in;
    wire [K-1:0]      chain_cout_unused;
    wire [M-1:0]      sum;
    wire [N_TAPS-1:0] qh_n;
    wire [N_TAPS-1:0] ql_n;

    assign chain_in[0] = din;

    genvar k, i, t;
    generate
        for (k = 0; k < K; k = k + 1) begin : g_ch
            wire [L:0] c;
            assign c[0] = chain_in[k];

            for (i = 0; i < L; i = i + 1) begin : g_tap
                (* keep *) ALU #(.ALU_MODE(2)) u_alu (
                    .I0(1'b1), .I1(1'b0), .I3(1'b1),
                    .CIN(c[i]), .COUT(c[i+1]), .SUM(sum[k * L + i])
                );
            end

            assign chain_cout_unused[k] = c[L];
            if (k < K - 1) begin : g_link
                assign chain_in[k + 1] = ~sum[k * L + L - 1];
            end
        end

        for (t = 0; t < N_TAPS; t = t + 1) begin : g_samp
            wire tap_s = sum[t * STRIDE + STRIDE - 1];
            (* keep *) DFFNS u_qh (.CLK(clk), .SET(rst), .D(tap_s), .Q(qh_n[t]));
            (* keep *) DFFS  u_ql (.CLK(clk), .SET(rst), .D(tap_s), .Q(ql_n[t]));
        end
    endgenerate

    assign qh = ~qh_n;
    assign ql = ~ql_n;

    wire _unused = &{chain_cout_unused, sum, 1'b0};

endmodule

module tick_out (
    input  wire       d,
    input  wire [8:0] sel,
    output wire       q
);

    assign q = d;
    wire _unused = &{sel, 1'b0};

endmodule

`default_nettype wire
