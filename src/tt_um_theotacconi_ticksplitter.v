// tt_um_theotacconi_ticksplitter.v - Tiny Tapeout top level of Ticksplitter (HOST.md, Pins and
// SPI).
//
//   ui_in[0] SCLK, ui_in[1] MOSI, ui_in[2] CS_N      uo_out[0] MISO, uo_out[1] HOST_IRQ
//   pin k = uio[k] (k < 8): bidirectional, direction latch, open drain
//   pin 8 + k = uo_out[k] (output) and ui_in[k] (input) for the pads the host does not use:
//   pin 10 output only (its input pad is CS_N), pins 11..15 output and input, pins 8, 9 none
//
// The chip core (ticksplitter.v) is chip.py without its delay lines and memories, here:
// - a timed input per SM channel (tick_in.v) on the pad its TICK_PINS names, raw from the pad
//   (the line samples it asynchronously), and the reference line, a tick_in fed by the clock;
// - a timed output per SM output (tick_out in tick_line.v / tick_line_cells.v): the pin's level
//   as the clock edge leaves it, delayed by the taps the core asks for, replaces the pin's pad;
// - the SM's IMEM (256 x 16) and FIFO SRAM (256 x 16): imem.v and fifo_ram.v here, the IHP
//   macros in the ASIC build (imem_sram.v, fifo_ram_sram.v, same ports).
// One SM: two do not fit 8x4 tiles (KNOWLEDGE.md, Ticksplitter area); the FPGA build has one too.

`default_nettype none

module tt_um_theotacconi_ticksplitter #(
    // taps the reference line's encoder skips: the clock reaches its input before its latches
    // (tick_in.v); the FPGA's flip-flops on the inverted clock sample ~20 taps late (tang_top.v)
    parameter REF_LEAD = 16
) (
    input  wire [7:0] ui_in,
    output wire [7:0] uo_out,
    input  wire [7:0] uio_in,
    output wire [7:0] uio_out,
    output wire [7:0] uio_oe,
    input  wire       ena,       // always 1 when powered
    input  wire       clk,
    input  wire       rst_n
);

`ifndef TS_N_SM
`define TS_N_SM 1                        // SMs on the core: its area (ISA.md, Multiple state machines)
`endif
    localparam N_SM = `TS_N_SM;
    localparam NC   = 2;                 // timed input lines and placers, shared by the SMs

    wire        h_valid;
    wire [2:0]  h_op;
    wire [1:0]  h_sm;
    wire [7:0]  h_addr;
    wire [15:0] h_wdata, h_rdata, h_imem_rdata, h_status;
    wire        host_irq, miso;
    wire [15:0] pin_in = {ui_in[7:3], 3'b000, uio_in};
    wire [15:0] pin_out, pin_oe, pad_val, pad_dir, pad_od;

    wire [5*NC-1:0] tk_pin;
    wire [2*NC-1:0] tk_ev;
    wire [8*NC-1:0] tk_k0, tk_k1;
    wire [NC-1:0]   tk_lvl, pl_en;
    wire [7:0]      ref_k0, ref_k1;
    wire [4*NC-1:0] pl_pin;
    wire [9*NC-1:0] pl_n;

    wire [8*N_SM-1:0]  imem_addr;
    wire [N_SM-1:0]    imem_we, ram_we, ram_re;
    wire [15:0]        imem_wdata;
    wire [16*N_SM-1:0] imem_rdata, ram_wdata, ram_rdata;
    wire [8*N_SM-1:0]  ram_addr;

    spi u_spi (
        .clk          (clk),
        .rst_n        (rst_n),
        .sclk         (ui_in[0]),
        .mosi         (ui_in[1]),
        .cs_n         (ui_in[2]),
        .miso         (miso),
        .h_valid      (h_valid),
        .h_op         (h_op),
        .h_sm         (h_sm),
        .h_addr       (h_addr),
        .h_wdata      (h_wdata),
        .h_rdata      (h_rdata),
        .h_imem_rdata (h_imem_rdata),
        .h_status     (h_status)
    );

    ticksplitter #(.N_SM(N_SM)) u_chip (
        .clk          (clk),
        .rst_n        (rst_n),
        .h_valid      (h_valid),
        .h_op         (h_op),
        .h_sm         (h_sm),
        .h_addr       (h_addr),
        .h_wdata      (h_wdata),
        .h_rdata      (h_rdata),
        .h_imem_rdata (h_imem_rdata),
        .h_status     (h_status),
        .host_irq     (host_irq),
        .pin_in       (pin_in),
        .pin_out      (pin_out),
        .pin_oe       (pin_oe),
        .pad_val      (pad_val),
        .pad_dir      (pad_dir),
        .pad_od       (pad_od),
        .tk_pin       (tk_pin),
        .tk_ev        (tk_ev),
        .tk_k0        (tk_k0),
        .tk_k1        (tk_k1),
        .tk_lvl       (tk_lvl),
        .ref_k0       (ref_k0),
        .ref_k1       (ref_k1),
        .pl_en        (pl_en),
        .pl_pin       (pl_pin),
        .pl_n         (pl_n),
        .imem_addr    (imem_addr),
        .imem_we      (imem_we),
        .imem_wdata   (imem_wdata),
        .imem_rdata   (imem_rdata),
        .ram_addr     (ram_addr),
        .ram_we       (ram_we),
        .ram_re       (ram_re),
        .ram_wdata    (ram_wdata),
        .ram_rdata    (ram_rdata)
    );

    // the timed inputs and outputs, and the reference line (its falling edge is code k0)
    wire [NC-1:0] placed;
    genvar c;
    generate
        for (c = 0; c < NC; c = c + 1) begin : g_ch
            wire din = tk_pin[5*c + 4] & pin_in[tk_pin[5*c +: 4]];
            tick_in u_in (.clk(clk), .rst_n(rst_n), .din(din), .ev(tk_ev[2*c +: 2]),
                          .k0(tk_k0[8*c +: 8]), .k1(tk_k1[8*c +: 8]), .lvl(tk_lvl[c]));
            tick_out u_out (.d(pad_val[pl_pin[4*c +: 4]]), .sel(pl_n[9*c +: 9]), .q(placed[c]));
        end
    endgenerate
    wire [1:0] ref_ev;
    wire       ref_lvl;
    tick_in #(.LEAD(REF_LEAD)) u_ref (.clk(clk), .rst_n(rst_n), .din(clk), .ev(ref_ev),
                                .k0(ref_k0), .k1(ref_k1), .lvl(ref_lvl));

    // a timed output's pin takes its line (the core gives each pin one at most): a push-pull pin
    // its level, an open-drain pin its enable (drive low while the placed level is 0), so an
    // open-drain edge is placed like a push-pull one (ISA.md, Timed outputs)
    reg [15:0] pads, oes;
    integer p;
    always @(*) begin
        pads = pin_out;
        oes  = pin_oe;
        for (p = 0; p < NC; p = p + 1)
            if (pl_en[p]) begin
                if (pad_od[pl_pin[4*p +: 4]])
                    oes[pl_pin[4*p +: 4]] = pad_dir[pl_pin[4*p +: 4]] & ~placed[p];
                else
                    pads[pl_pin[4*p +: 4]] = placed[p];
            end
    end

    // each SM's IMEM and FIFO SRAM, named for the macro placement (src/config.json)
    imem u_imem0 (.clk(clk), .addr(imem_addr[7:0]), .we(imem_we[0]), .wdata(imem_wdata),
                  .rdata(imem_rdata[15:0]));
    fifo_ram u_ram0 (.clk(clk), .addr(ram_addr[7:0]), .we(ram_we[0]), .re(ram_re[0]),
                     .wdata(ram_wdata[15:0]), .rdata(ram_rdata[15:0]));
    generate
        if (N_SM > 1) begin : g_sm1
            imem u_imem1 (.clk(clk), .addr(imem_addr[15:8]), .we(imem_we[1]), .wdata(imem_wdata),
                          .rdata(imem_rdata[31:16]));
            fifo_ram u_ram1 (.clk(clk), .addr(ram_addr[15:8]), .we(ram_we[1]), .re(ram_re[1]),
                             .wdata(ram_wdata[31:16]), .rdata(ram_rdata[31:16]));
        end
    endgenerate

    assign uo_out  = {pads[15:10], host_irq, miso};
    assign uio_out = pads[7:0];
    assign uio_oe  = oes[7:0];

    wire _unused = &{ena, pads[9:8], oes[15:8], ref_ev, ref_lvl, 1'b0};

endmodule

`default_nettype wire
