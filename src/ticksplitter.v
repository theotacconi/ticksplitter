// ticksplitter.v - the Ticksplitter chip without its pads, delay lines and memories
// (sim/model/chip.py): N state machines with their FIFOs, chip time, the timed inputs' event
// pipeline and calibration, the shared pin latches with the timed outputs' taps, the chip
// registers and the host access.
//
// A host access (HOST.md, ISA.md Timing within a clock) takes one clock beside the SMs: its
// reads take the clock-start state, its writes land at the end, over the SMs' and after the
// FIFO moves. IMEM_RD reads the SRAM, so its word comes a clock later (h_imem_rdata).
//
// Timed inputs: channel c (SM c / 2, A when c is even) is a src/tick_in.v outside, on the pin
// its TICK_PINS names; its codes (tk_*) come registered at the rising edge that starts clock
// m + 1 and describe the halves frozen at 256 m and 256 m + 128 ticks. They are calibrated during
// that clock (one multiply per event) and enter the SM's queues at its end: delivered at clock
// m + 2, as ISA.md's latency rule says. The reference line is a tick_in fed by the clock: its
// codes sum over 256 clocks into REF_RISE / REF_FALL, and a serial divider makes the factors R.
//
// Timed outputs: the latch bit of a timed output's pin is its launch flip-flop; pl_n is the
// select of the edge placer outside this clock: coarse taps n >> 4 (16 each), fine taps after
// them (0 for an edge on the clock). The clock after a placed edge, without a timed edge of its
// own, keeps it: the edge may still be in the line. A serial product makes the placers' factor
// G from REF and the gain in TICK_CFG.

`default_nettype none

module ticksplitter #(
    parameter N_SM       = 2,              // 2 or 4: peers are SM i and i ^ 1
    parameter PADS_OUT   = 16'hFCFF,       // pins with an output pad (HOST.md, Pins)
    parameter PADS_IN    = 16'hF8FF,       // pins with an input pad
    parameter PADS_BIDIR = 16'h00FF,       // pins whose output and input are one line
    parameter NC         = 2 * N_SM        // timed inputs, and timed outputs
) (
    input  wire               clk,
    input  wire               rst_n,

    // host access (chip.py host()): one per clock
    input  wire               h_valid,
    input  wire [2:0]         h_op,          // HOST.md SPI commands
    input  wire [1:0]         h_sm,          // SMs beyond N_SM - 1 mean the last one
    input  wire [7:0]         h_addr,        // a register (0x00..0x3F, bits 5:0), or an IMEM word
    input  wire [15:0]        h_wdata,
    output reg  [15:0]        h_rdata,       // REG_RD, RX_POP: the clock-start state
    output wire [15:0]        h_imem_rdata,  // IMEM_RD: in the clock after the access
    output wire [15:0]        h_status,      // STATUS of SM h_sm (MISO between reads)
    output wire               host_irq,

    // pins: the input pads, and the output pads with their enables as the clock edge left
    // them (before a timed output's delay)
    input  wire [15:0]        pin_in,
    output wire [15:0]        pin_out,
    output wire [15:0]        pin_oe,
    output wire [15:0]        pad_val,       // the value each pin takes (PIN_INV applied)
    output wire [15:0]        pad_dir,       // the direction latch
    output wire [15:0]        pad_od,        // GPIO open drain, bidirectional pads only

    // timed inputs: channel c's pin, and its front end's codes (src/tick_in.v)
    output wire [5*NC-1:0]    tk_pin,        // [5 c +: 5]: {on, pin}
    input  wire [2*NC-1:0]    tk_ev,
    input  wire [8*NC-1:0]    tk_k0,
    input  wire [8*NC-1:0]    tk_k1,
    input  wire [NC-1:0]      tk_lvl,
    input  wire [7:0]         ref_k0,        // the reference line: a falling edge 128 ticks old
    input  wire [7:0]         ref_k1,        // and a rising one

    // timed outputs: output p = 2 SM + j drives pin pl_pin, delayed by pl_n taps this clock
    output wire [NC-1:0]      pl_en,
    output wire [4*NC-1:0]    pl_pin,
    output reg  [9*NC-1:0]    pl_n,

    // IMEMs (256 x 16) and FIFO SRAMs (256 x 16), one port each
    output reg  [8*N_SM-1:0]  imem_addr,
    output reg  [N_SM-1:0]    imem_we,
    output wire [15:0]        imem_wdata,
    input  wire [16*N_SM-1:0] imem_rdata,
    output wire [8*N_SM-1:0]  ram_addr,
    output wire [N_SM-1:0]    ram_we,
    output wire [N_SM-1:0]    ram_re,
    output wire [16*N_SM-1:0] ram_wdata,
    input  wire [16*N_SM-1:0] ram_rdata
);

    localparam OP_REG_WR = 3'd2, OP_REG_RD = 3'd3, OP_TX_PUSH = 3'd4, OP_RX_POP = 3'd5,
               OP_IMEM_WR = 3'd6, OP_IMEM_RD = 3'd7;
    localparam A_CTRL = 6'h20, A_GPIO = 6'h21, A_PINS = 6'h22, A_PINS_OE = 6'h23,
               A_PINS_IN = 6'h24, A_IRQ_SUM = 6'h25, A_ID = 6'h26, A_PADS_OUT = 6'h27,
               A_PADS_IN = 6'h28, A_PADS_BIDIR = 6'h29, A_TICK_CFG = 6'h2A, A_REF_RISE = 6'h2B,
               A_REF_FALL = 6'h2C, A_NOW_LO = 6'h2D, A_NOW_HI = 6'h2E, A_PIN_INV = 6'h2F;

    localparam [3:0] N4 = N_SM[3:0];
    wire [1:0]  hsm = N_SM == 4 ? h_sm : N_SM == 2 ? {1'b0, |h_sm} : 2'd0;   // at most the last SM

    // ------------------------------------------------------------------ chip state
    reg  [15:0] sync1, gpio_in;            // 2-flip-flop input synchronizer
    reg  [15:0] latch_out, latch_dir, od_mask, inv_mask;
    reg  [15:0] pad_q;                     // each pin's value (PIN_INV applied), from one flip-flop
    reg  [3:0]  en, stepping;
    reg  [23:0] now;                       // chip time in clocks
    reg  [23:0] now_n;                     // now + 1
    reg  [15:0] now_hi;                    // NOW_HI: now[31:16] at the last NOW_LO read
    reg         raw;                       // TICK_CFG[0]
    reg  [9:0]  pl_gain;                   // TICK_CFG[15:6]
    reg  [15:0] ref_rise, ref_fall, sum_rise, sum_fall;
    reg  [11:0] r_rise, r_fall;            // calibration factors in use

    wire [5:0]  h_reg  = h_addr[5:0];                       // a register access's address
    wire        h_chip = h_reg[5:4] == 2'b10;               // 0x20..0x2F
    wire        h_wr   = h_valid & h_op == OP_REG_WR;
    wire        ctrl_wr = h_wr & h_reg == A_CTRL;
    wire [3:0]  sm_mask = (4'd1 << N_SM) - 4'd1;
    wire [3:0]  en_new  = h_wdata[3:0] & sm_mask;
    wire [N_SM-1:0] rst_req = ctrl_wr ? h_wdata[4 +: N_SM] : {N_SM{1'b0}};
    wire [3:0]  run_n   = ctrl_wr ? en_new | (h_wdata[11:8] & sm_mask & ~en_new) : en;   // next clock
    reg  [3:0]  run4;                    // en | stepping, its own flip-flops: placed by the SMs
                                         // (en drives STATUS, at the SPI; KNOWLEDGE.md)

    // ------------------------------------------------------------------ event calibration
    // An event d ticks before its bank froze has code k; offset = (k + 1.5) taps in ticks
    // (ISA.md, Timed inputs): min(((2 k + 3) R + 2^11) >> 12, 128) = min((2 k R + C) >> 12, 128)
    // with C = 3 R + 2^11 per polarity. Codes of clock m + 1 describe the halves frozen at
    // 256 m (k0) and 256 m + 128 (k1), m = now - 1: an offset of at most 128 ticks puts k1's
    // instant in clock m and k0's in m, or m - 1 when it is not 0.
    wire [23:0] now_1 = now - 24'd1;
    wire [23:0] now_2 = now - 24'd2;
    wire [13:0] c_rise = {r_rise, 1'b0} + {2'd0, r_rise} + 14'd2048;
    wire [13:0] c_fall = {r_fall, 1'b0} + {2'd0, r_fall} + 14'd2048;
    // converted when delivered (the next clock's start): a TICK_CFG write this clock counts
    wire        raw_d = h_wr & h_reg == A_TICK_CFG ? h_wdata[0] : raw;
    wire [32*2*NC-1:0] ev_t;
    wire [2*NC-1:0]    ev_l;
    genvar c;
    generate
        for (c = 0; c < NC; c = c + 1) begin : g_ch
            wire [7:0]  k0 = tk_k0[8*c +: 8], k1 = tk_k1[8*c +: 8];
            wire        l1 = tk_lvl[c];
            wire        l0 = tk_ev[2*c + 1] ? ~l1 : l1;      // the level after the first edge
            /* verilator lint_off UNUSEDSIGNAL */          // bits 11:0 are rounded off
            wire [19:0] m0 = {12'd0, k0} * {8'd0, l0 ? r_rise : r_fall};
            wire [19:0] m1 = {12'd0, k1} * {8'd0, l1 ? r_rise : r_fall};
            wire [20:0] p0 = {m0, 1'b0} + {7'd0, l0 ? c_rise : c_fall};
            wire [20:0] p1 = {m1, 1'b0} + {7'd0, l1 ? c_rise : c_fall};
            /* verilator lint_on UNUSEDSIGNAL */
            wire [7:0]  o0 = p0[20:12] >= 9'd128 ? 8'd128 : p0[19:12];
            wire [7:0]  o1 = p1[20:12] >= 9'd128 ? 8'd128 : p1[19:12];
            assign ev_t[64*c +: 32]      = raw_d ? {23'd0, 1'b0, k0}
                                         : o0 == 8'd0 ? {now_1, 8'd0} : {now_2, 8'd0 - o0};
            assign ev_t[64*c + 32 +: 32] = raw_d ? {23'd0, 1'b1, k1} : {now_1, 8'd128 - o1};
            assign ev_l[2*c +: 2] = {l1, l0};
        end
    endgenerate

    // ------------------------------------------------------------------ the SMs and FIFOs
    wire [16*N_SM-1:0] sm_rdata, out_we, out_val, dir_we, dir_val;
    wire [16*N_SM-1:0] tx_data, rx_data, fifo_rdata, te_d;
    wire [8*N_SM-1:0]  irq, tx_level, rx_level;
    wire [8*N_SM-1:0]  pc, sm_imem, pau_d;
    wire [10*N_SM-1:0] irq_mask, tout;
    wire [4*N_SM-1:0]  pau_pin;
    wire [13*N_SM-1:0] tpins;
    wire [3*N_SM-1:0]  peer_idx;
    wire [2*N_SM-1:0]  te_we, te_val, tout_on, pau_on, pau_val, pau_hit;
    wire [N_SM-1:0]    stalled, late, overrun, peer_we, peer_val, tx_empty, tx_pop, rx_full, rx_push,
                       h_room;
    wire [N_SM-1:0]    irq_req;
    wire [N_SM-1:0]    rx_fifo_full;     // the whole RX FIFO
    wire [3:0]         stalled4 = {{(4-N_SM){1'b0}}, stalled};
    wire [3:0]         room4    = {{(4-N_SM){1'b0}}, h_room};
    wire [3:0]         rxfull4  = {{(4-N_SM){1'b0}}, rx_fifo_full};
    wire [3:0]         late4    = {{(4-N_SM){1'b0}}, late};
    wire [3:0]         ovr4     = {{(4-N_SM){1'b0}}, overrun};

    // timed outputs: a pin taken by a higher SM's timed output is lost to the lower ones
    reg  [2*N_SM-1:0] lost;
    integer q, p;
    always @(*) begin
        lost = {2*N_SM{1'b0}};
        for (q = 0; q < N_SM; q = q + 1) begin
            for (p = q + 1; p < N_SM; p = p + 1) begin
                if ((tout[10*p + 8] & (tout[10*p +: 4]     == tout[10*q +: 4]))
                  | (tout[10*p + 9] & (tout[10*p + 4 +: 4] == tout[10*q +: 4])))
                    lost[2*q] = 1'b1;
                if ((tout[10*p + 8] & (tout[10*p +: 4]     == tout[10*q + 4 +: 4]))
                  | (tout[10*p + 9] & (tout[10*p + 4 +: 4] == tout[10*q + 4 +: 4])))
                    lost[2*q + 1] = 1'b1;
            end
        end
    end

    genvar i;
    generate
        for (i = 0; i < N_SM; i = i + 1) begin : g_sm
            wire sel = h_valid & hsm == i;
            wire tx_fifo_empty = tx_level[8*i +: 8] == 8'd0;
            wire [4:0] fifo_split;
            // the peer (ISA.md, Multiple state machines): none for the last SM of an odd count
            localparam P = (i ^ 1) < N_SM ? i ^ 1 : i;
            localparam HAS_P = (i ^ 1) < N_SM;

            ts_sm u_sm (
                .clk           (clk),
                .rst_n         (rst_n),
                .en            (en[i]),
                .run           (run4[i]),
                .reset         (rst_req[i]),
                .rcv           (run_n[i]),
                .now           (now),
                .now_n         (now_n),
                .imem_addr     (sm_imem[8*i +: 8]),
                .instr         (imem_rdata[16*i +: 16]),
                .h_we          (sel & h_op == OP_REG_WR & ~h_chip),
                .h_addr        (h_reg),
                .h_wdata       (h_wdata),
                .h_rdata       (sm_rdata[16*i +: 16]),
                .gpio_in       (gpio_in),
                .latch_out     (latch_out),
                .latch_dir     (latch_dir),
                .out_we        (out_we[16*i +: 16]),
                .out_val       (out_val[16*i +: 16]),
                .dir_we        (dir_we[16*i +: 16]),
                .dir_val       (dir_val[16*i +: 16]),
                .te_we         (te_we[2*i +: 2]),
                .te_val        (te_val[2*i +: 2]),
                .te_d          (te_d[16*i +: 16]),
                .tout          (tout[10*i +: 10]),
                .tout_lost     (lost[2*i +: 2]),
                .tout_on       (tout_on[2*i +: 2]),
                .tick_pins     (tpins[13*i +: 13]),
                .pau_pin       (pau_pin[4*i +: 4]),
                .pau_on        (pau_on[2*i +: 2]),
                .pau_val       (pau_val[2*i +: 2]),
                .pau_hit       (pau_hit[2*i +: 2]),
                .pau_d         (pau_d[8*i +: 8]),
                .ev_v          (tk_ev[4*i +: 4]),
                .ev_t          (ev_t[128*i +: 128]),
                .ev_l          (ev_l[4*i +: 4]),
                .ev_a_lvl      (tk_lvl[2*i] ^ tk_ev[4*i] ^ tk_ev[4*i + 1]),
                .tx_empty      (tx_empty[i]),
                .tx_data       (tx_data[16*i +: 16]),
                .tx_pop        (tx_pop[i]),
                .rx_full       (rx_full[i]),
                .rx_push       (rx_push[i]),
                .rx_data       (rx_data[16*i +: 16]),
                .tx_fifo_empty (tx_fifo_empty),
                .rx_fifo_full  (rx_fifo_full[i]),
                .irq           (irq[8*i +: 8]),
                .peer_irq      (HAS_P ? irq[8*P +: 8] : 8'd0),
                .peer_we       (peer_we[i]),
                .peer_idx      (peer_idx[3*i +: 3]),
                .peer_val      (peer_val[i]),
                .in_we         (HAS_P & peer_we[P]),
                .in_idx        (peer_idx[3*P +: 3]),
                .in_val        (peer_val[P]),
                .irq_mask      (irq_mask[10*i +: 10]),
                .fifo_split    (fifo_split),
                .pc            (pc[8*i +: 8]),
                .stalled       (stalled[i]),
                .late          (late[i]),
                .overrun       (overrun[i])
            );

            fifo u_fifo (
                .clk       (clk),
                .rst_n     (rst_n),
                .reset     (rst_req[i]),
                .tx_empty  (tx_empty[i]),
                .tx_data   (tx_data[16*i +: 16]),
                .tx_pop    (tx_pop[i]),
                .rx_full   (rx_full[i]),
                .rx_push   (rx_push[i]),
                .rx_data   (rx_data[16*i +: 16]),
                .tx_level  (tx_level[8*i +: 8]),
                .rx_level  (rx_level[8*i +: 8]),
                .rx_fifo_full (rx_fifo_full[i]),
                .split     (fifo_split),
                .h_push    (sel & h_op == OP_TX_PUSH),
                .h_wdata   (h_wdata),
                .h_room    (h_room[i]),
                .h_pop     (sel & h_op == OP_RX_POP),
                .h_rdata   (fifo_rdata[16*i +: 16]),
                .ram_addr  (ram_addr[8*i +: 8]),
                .ram_we    (ram_we[i]),
                .ram_re    (ram_re[i]),
                .ram_wdata (ram_wdata[16*i +: 16]),
                .ram_rdata (ram_rdata[16*i +: 16])
            );

            // HOST_IRQ: a flag in IRQ_MASK [7:0], RX FIFO not empty [8], TX FIFO <= 64 words [9]
            assign irq_req[i] = |(irq[8*i +: 8] & irq_mask[10*i +: 8])
                                | (irq_mask[10*i + 8] & rx_level[8*i +: 8] != 8'd0)
                                | (irq_mask[10*i + 9] & tx_level[8*i +: 8] <= 8'd64);

            assign tk_pin[10*i +: 10] = {tpins[13*i + 12 -: 5], tpins[13*i +: 5]};
            assign pl_en[2*i +: 2]    = tout_on[2*i +: 2];
            assign pl_pin[8*i +: 8]   = tout[10*i +: 8];
        end
    endgenerate

    // ------------------------------------------------------------------ pins
    // At the next edge: the latch writes in SM order (the highest SM wins), then the timed
    // outputs' edges; the PAUs drive over the latch in SM order; PIN_INV, then open drain on the
    // bidirectional pads (outside, after a timed output's delay).
    reg [15:0] lo_d, ld_d, pm_d, pv_d;
    reg [3:0]  pq;
    integer k, b;
    always @(*) begin
        lo_d = latch_out;
        ld_d = latch_dir;
        pm_d = 16'd0;
        pv_d = 16'd0;
        pq   = 4'd0;
        for (k = 0; k < N_SM; k = k + 1) begin
            lo_d = (lo_d & ~out_we[16*k +: 16]) | (out_val[16*k +: 16] & out_we[16*k +: 16]);
            ld_d = (ld_d & ~dir_we[16*k +: 16]) | (dir_val[16*k +: 16] & dir_we[16*k +: 16]);
        end
        for (k = 0; k < N_SM; k = k + 1) begin
            for (b = 0; b < 2; b = b + 1)
                if (te_we[2*k + b])
                    lo_d[tout[10*k + 4*b +: 4]] = te_val[2*k + b];
        end
        for (k = 0; k < N_SM; k = k + 1)
            for (b = 0; b < 2; b = b + 1)
                if (pau_on[2*k + b]) begin
                    pq = pau_pin[4*k +: 4] + b[3:0];
                    pm_d[pq] = 1'b1;
                    pv_d[pq] = pau_val[2*k + b];
                end
    end

    // a pin that can clock a device comes from one flip-flop, not from the latch, the PAU's
    // override and PIN_INV changing in the same clock (a PAU releasing a pin at 1 glitched it
    // low): the register takes them as the next clock has them
    wire [15:0] inv_d  = h_wr & h_reg == A_PIN_INV ? h_wdata : inv_mask;
    assign pad_val = pad_q;
    assign pad_dir = latch_dir;
    assign pad_od  = od_mask & PADS_BIDIR;
    localparam [15:0] PADS_ONLY = PADS_OUT & ~PADS_BIDIR;
    assign pin_out = (pad_val & ~od_mask & PADS_BIDIR) | (pad_val & PADS_ONLY);
    assign pin_oe  = (latch_dir & ~(pad_val & od_mask) & PADS_BIDIR) | PADS_ONLY;

    // the select of each timed output for the next clock (ISA.md, Timed outputs): the edge its
    // SM places this clock, a timed write's or its PAU's, d ticks into the clock, is
    // n = min((d * G + 2^10) >> 11, 511) placer taps; the coarse line takes n >> 4 groups of 16,
    // the fine line, whose taps are 5/4 of a coarse one (each drives a mux), (4 (n & 15) + 2) / 5.
    // Two products per SM, of operands from registers (a timed write's delay comes from its
    // queue, the PAU's is its tx_d): n_x, the timed write (placer 1's when both have one); n_p,
    // the PAU's delay (placer 0's timed write when both have one). pin_hit, which the
    // instruction decides, only picks among them at the end.
    reg  [13:0] pl_g;                      // G, in use

    // a plain product: a hand-built radix-4 one kept LibreLane's ABC (AREA 2) busy for hours
    function [8:0] place(input [7:0] d, input [13:0] g);
        /* verilator lint_off UNUSEDSIGNAL */          // bits 10:0 are rounded off
        reg [21:0] prd;
        /* verilator lint_on UNUSEDSIGNAL */
        reg [8:0]  n;
        begin
            prd = {14'd0, d} * {8'd0, g} + 22'd1024;
            n   = prd[21:20] != 2'd0 ? 9'd511 : prd[19:11];
            case (n[3:0])                               // (4 i + 2) / 5
                4'd0:  place = {n[8:4], 4'd0};
                4'd1:  place = {n[8:4], 4'd1};
                4'd2:  place = {n[8:4], 4'd2};
                4'd3:  place = {n[8:4], 4'd2};
                4'd4:  place = {n[8:4], 4'd3};
                4'd5:  place = {n[8:4], 4'd4};
                4'd6:  place = {n[8:4], 4'd5};
                4'd7:  place = {n[8:4], 4'd6};
                4'd8:  place = {n[8:4], 4'd6};
                4'd9:  place = {n[8:4], 4'd7};
                4'd10: place = {n[8:4], 4'd8};
                4'd11: place = {n[8:4], 4'd9};
                4'd12: place = {n[8:4], 4'd10};
                4'd13: place = {n[8:4], 4'd10};
                4'd14: place = {n[8:4], 4'd11};
                default: place = {n[8:4], 4'd12};
            endcase
        end
    endfunction

    wire [9*NC-1:0] pl_n_d;
    wire [NC-1:0]   pl_new;                // a placed edge this clock
    reg  [NC-1:0]   pl_hold;               // one the clock before
    genvar s;
    generate
        for (s = 0; s < N_SM; s = s + 1) begin : g_pl
            wire [3:0]  pp0 = pl_pin[8*s +: 4];
            wire [3:0]  pp1 = pl_pin[8*s + 4 +: 4];
            wire [3:0]  pb  = pau_pin[4*s +: 4];
            wire [3:0]  pb1 = pb + 4'd1;

            wire        te0 = te_we[2*s];
            wire        te1 = te_we[2*s + 1];
            wire [7:0]  td0 = te_d[16*s +: 8];
            wire [7:0]  td1 = te_d[16*s + 8 +: 8];

            wire [7:0]  xd  = pau_d[8*s +: 8];
            wire [1:0]  ph  = pau_hit[2*s +: 2];

            // register-only operands for both products
            wire [8:0]  n_p = place(te0 & te1 ? td0 : xd, pl_g);
            wire [8:0]  n_x = place(te1 ? td1 : td0, pl_g);

            // Late instruction-dependent select (no 16:1 muxes on pau_we / pau_val)
            wire        m00   = pp0 == pb;
            wire        m01   = pp0 == pb1;
            wire        m10   = pp1 == pb;
            wire        m11   = pp1 == pb1;
            wire        hit0  = (m00 & ph[0]) | (m01 & ph[1]);
            wire        hit1  = (m10 & ph[0]) | (m11 & ph[1]);

            // a timed edge's select; else, the clock after a placed one (n != 0), the same (the
            // edge may still be in the line, up to a clock of taps plus the trees); else 0
            wire        e0    = te0 | hit0;
            wire        e1    = te1 | hit1;
            wire [8:0]  v0    = (te0 & ~te1) ? n_x : n_p;
            wire [8:0]  v1    = te1 ? n_x : n_p;
            assign pl_new[2*s]     = e0 & (v0 != 9'd0);
            assign pl_new[2*s + 1] = e1 & (v1 != 9'd0);
            assign pl_n_d[18*s +: 9]     = e0 ? v0 : pl_hold[2*s]     ? pl_n[18*s +: 9]     : 9'd0;
            assign pl_n_d[18*s + 9 +: 9] = e1 ? v1 : pl_hold[2*s + 1] ? pl_n[18*s + 9 +: 9] : 9'd0;
        end
    endgenerate

    // ------------------------------------------------------------------ calibration factors
    // R = min(floor(2^26 / (REF + 384)), 4095), rising then falling, a quotient bit a clock
    // after each 256-clock window (restoring division); in use from 32 clocks after the window's
    // last clock, for the events delivered from the 33rd (chip.py: now + 33 clocks).
    reg  [4:0]  dv_step;                 // 0: idle; 1..12 rising bits 11..0; 13..24 falling
    reg  [5:0]  dv_wait;                 // clocks since the window's last
    reg  [26:0] dv_rem;
    reg  [11:0] dv_q, dv_qr;
    reg         dv_sat, dv_satr;
    wire        dv_fall = dv_step > 5'd12;
    wire [16:0] dv_den  = (dv_fall ? {1'b0, ref_fall} : {1'b0, ref_rise}) + 17'd384;
    wire [3:0]  dv_bit  = dv_fall ? 4'd8 - dv_step[3:0] : 4'd12 - dv_step[3:0];   // 24 - step mod 16
    wire        dv_first = dv_step == 5'd1 | dv_step == 5'd13;   // a polarity's first bit
    wire [27:0] dv_num  = dv_first ? 28'd1 << 26 : {1'b0, dv_rem};
    wire [27:0] dv_sub  = {11'd0, dv_den} << dv_bit;
    wire        dv_ge   = dv_num >= dv_sub;
    wire [27:0] dv_left = dv_num - dv_sub;
    wire        dv_big  = dv_den <= 17'd16384;           // the quotient reaches 4096
    wire        win_end = now[7:0] == 8'hFF;

    // G = ((REF_RISE + REF_FALL + 768) * gain + 2^13) >> 14, a gain bit a clock from the MSB in
    // the divider's first 10 steps, of the gain during the window's last clock (a write in it
    // lands after); in use with the factors. The placers' taps carry no latches: they are faster than the
    // reference line's by a ratio of the layout (ts16: 1.54 / 1.58 / 1.59), the gain / 512.
    reg  [27:0] mg_acc;
    reg  [9:0]  mg_sh;
    wire [16:0] mg_ref  = {1'b0, ref_rise} + {1'b0, ref_fall} + 17'd768;

    // ------------------------------------------------------------------ host reads
    wire [7:0]  s_pc     = pc[8*hsm +: 8];
    wire [7:0]  s_txl    = tx_level[8*hsm +: 8];
    wire [7:0]  s_rxl    = rx_level[8*hsm +: 8];
    assign h_status = {s_pc, ovr4[hsm], late4[hsm], en[hsm], stalled4[hsm], rxfull4[hsm],
                       s_rxl == 8'd0, ~room4[hsm], s_txl == 8'd0};

    always @(*) begin
        h_rdata = 16'd0;
        if (h_op == OP_RX_POP)
            h_rdata = fifo_rdata[16*hsm +: 16];
        else if (h_op == OP_REG_RD) begin
            case (h_reg)
                6'h00:        h_rdata = h_status;
                6'h1C:        h_rdata = {s_rxl, s_txl};
                A_CTRL:       h_rdata = {12'd0, en};
                A_GPIO:       h_rdata = od_mask;
                A_PINS:       h_rdata = pin_out;
                A_PINS_OE:    h_rdata = pin_oe;
                A_PINS_IN:    h_rdata = gpio_in;
                A_IRQ_SUM:    h_rdata = {{(16-N_SM){1'b0}}, irq_req};
                A_ID:         h_rdata = {4'd1, N4, 8'h54};
                A_PADS_OUT:   h_rdata = PADS_OUT;
                A_PADS_IN:    h_rdata = PADS_IN;
                A_PADS_BIDIR: h_rdata = PADS_BIDIR;
                A_TICK_CFG:   h_rdata = {pl_gain, 5'd0, raw};
                A_REF_RISE:   h_rdata = ref_rise;
                A_REF_FALL:   h_rdata = ref_fall;
                A_NOW_LO:     h_rdata = {now[7:0], 8'd0};
                A_NOW_HI:     h_rdata = now_hi;
                A_PIN_INV:    h_rdata = inv_mask;
                default:      h_rdata = h_chip ? 16'd0 : sm_rdata[16*hsm +: 16];
            endcase
        end
    end
    assign host_irq = |irq_req;

    // ------------------------------------------------------------------ IMEM ports
    // the SM fetches; the host writes and reads while it is stopped
    wire im_host = h_valid & (h_op == OP_IMEM_WR | h_op == OP_IMEM_RD) & ~en[hsm];
    reg  im_rd_v;                          // the last clock was an IMEM_RD of a stopped SM
    reg  [1:0] im_rd_sm;
    integer m;
    always @(*) begin
        for (m = 0; m < N_SM; m = m + 1) begin
            imem_addr[8*m +: 8] = (im_host & hsm == m[1:0]) ? h_addr : sm_imem[8*m +: 8];
            imem_we[m] = im_host & hsm == m[1:0] & h_op == OP_IMEM_WR;
        end
    end
    assign imem_wdata   = h_wdata;
    assign h_imem_rdata = im_rd_v ? imem_rdata[16*im_rd_sm +: 16] : 16'd0;

    // ------------------------------------------------------------------ registers
    always @(posedge clk) begin
        if (!rst_n) begin
            {sync1, gpio_in} <= 32'd0;
            {latch_out, latch_dir, od_mask, inv_mask, pad_q} <= 80'd0;
            {en, stepping, run4} <= 12'd0;
            {im_rd_v, im_rd_sm} <= 3'd0;
            now <= 24'd0;  now_n <= 24'd1;  now_hi <= 16'd0;  raw <= 1'b0;  pl_gain <= 10'd770;
            ref_rise <= 16'h9100;  ref_fall <= 16'h9100;  sum_rise <= 16'd0;  sum_fall <= 16'd0;
            r_rise <= 12'd1789;    r_fall <= 12'd1789;
            dv_step <= 5'd0;  dv_wait <= 6'd0;  dv_rem <= 27'd0;  dv_q <= 12'd0;  dv_qr <= 12'd0;
            dv_sat <= 1'b0;   dv_satr <= 1'b0;
            mg_acc <= 28'd0;  mg_sh <= 10'd0;  pl_g <= 14'd3525;      // G of the reset REF, gain
            pl_n <= {9*NC{1'b0}};  pl_hold <= {NC{1'b0}};
        end else begin
            sync1   <= pin_in & PADS_IN;
            gpio_in <= sync1;
            latch_out <= lo_d;
            latch_dir <= ld_d;
            pad_q <= ((lo_d & ~pm_d) | (pv_d & pm_d)) ^ inv_d;
            pl_n <= pl_n_d;
            pl_hold <= pl_new;
            now <= now_n;
            now_n <= now_n + 24'd1;
            stepping  <= stepping & ~run4;
            run4      <= run_n;
            im_rd_v   <= im_host & h_op == OP_IMEM_RD;
            im_rd_sm  <= hsm;
            if (h_valid & h_op == OP_REG_RD & h_reg == A_NOW_LO)
                now_hi <= now[23:8];
            if (h_wr) begin
                if (h_reg == A_CTRL) begin
                    en <= en_new;
                    stepping <= (stepping & ~run4) | (h_wdata[11:8] & sm_mask & ~en_new);
                end
                if (h_reg == A_GPIO)     od_mask <= h_wdata;
                if (h_reg == A_TICK_CFG) begin
                    raw     <= h_wdata[0];
                    pl_gain <= h_wdata[15:6];
                end
                if (h_reg == A_PIN_INV)  inv_mask <= h_wdata;
            end

            // the reference line: sums over the window, then the factors
            if (win_end) begin
                ref_rise <= sum_rise + {8'd0, ref_k1};
                ref_fall <= sum_fall + {8'd0, ref_k0};
                sum_rise <= 16'd0;
                sum_fall <= 16'd0;
            end else begin
                sum_rise <= sum_rise + {8'd0, ref_k1};
                sum_fall <= sum_fall + {8'd0, ref_k0};
            end
            if (win_end) begin
                dv_step <= 5'd1;  dv_wait <= 6'd1;
                mg_acc  <= 28'd8;                       // 2^13 after the 10 shifts
                mg_sh   <= pl_gain;
            end else begin
                if (dv_step != 5'd0 && dv_step <= 5'd10) begin
                    mg_acc <= {mg_acc[26:0], 1'b0} + (mg_sh[9] ? {11'd0, mg_ref} : 28'd0);
                    mg_sh  <= {mg_sh[8:0], 1'b0};
                end
                if (dv_wait != 6'd0) dv_wait <= dv_wait + 6'd1;
                if (dv_step != 5'd0) begin
                    dv_rem <= dv_ge ? dv_left[26:0] : dv_num[26:0];
                    dv_q   <= {dv_first ? 11'd0 : dv_q[10:0], dv_ge};
                    if (dv_first) dv_sat <= dv_big;
                end
                if (dv_step == 5'd12) begin
                    dv_qr   <= {dv_q[10:0], dv_ge};
                    dv_satr <= dv_sat;
                end
                if (dv_step != 5'd0)
                    dv_step <= dv_step == 5'd24 ? 5'd0 : dv_step + 5'd1;
                if (dv_wait == 6'd31) begin            // in use from the next clock
                    dv_wait <= 6'd0;
                    r_rise <= dv_satr ? 12'd4095 : dv_qr;
                    r_fall <= dv_sat ? 12'd4095 : dv_q;
                    pl_g   <= mg_acc[27:14];
                end
            end
        end
    end

    // bits the arithmetic drops by design
    wire _unused = &{1'b0, tpins, dv_left[27], mg_acc[13:0]};

`ifdef FORMAL
    // the properties of the proof being run: test/formal/<proof>.vh, read as ticksplitter_props.vh
    `include "ticksplitter_props.vh"
`endif

endmodule

`default_nettype wire
