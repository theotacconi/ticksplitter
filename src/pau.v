// pau.v - Protocol Acceleration Unit of one state machine, ISA v1 (ISA.md, 4. The line layer;
// emu.py, the PAU parts of StateMachine): bit timing in ticks, line code, stuffing, CRC.
//
// INTERFACE STUB: the ports are the contract with ts_sm.v; the body is an idle PAU (TX and RX
// off) until the real one replaces it.
//
// A clock with run = 1 is the PAU's part of emu.py StateMachine._clock() (ISA.md, Timing within
// a clock, 2.2 then 2.3): the outputs are the clock-start state, which the instruction and host
// reads see; the instruction's operation (the inputs marked "instruction", valid only with run)
// acts first, then the PAU's own step of the clock (TX, RX with this clock's events, monitor,
// CRC feed) gives the next state.
//
// Events: ev_* are channel A's two and channel B's two deliveries of this clock (A0, A1, B0, B1,
// in time order within a channel), all of them whether the PAU uses the channel or not (it tracks
// channel A's level). uses_a / uses_b say whether the PAU takes the channel's events in the next
// clock (ISA.md, Timed inputs, routing): the SM then does not queue them.
//
// Pins: pin_on / pin_val is the PAU's drive of pin out_base [0] and out_base + 1 [1] after the
// next rising edge; pin_d [8 j +: 8] is the delay in ticks of that change after the edge, nonzero
// only on a pin in timed (the SM's timed outputs; elsewhere a change rounds up to the edge).

`default_nettype none

module pau (
    input  wire        clk,
    input  wire        rst_n,        // synchronous, active-low (chip reset)
    input  wire        reset,        // CTRL.RESET, lands at the end of this clock
    input  wire        run,          // the SM steps this clock
    input  wire [23:0] now,          // chip time in clocks

    // host configuration (HOST.md)
    input  wire [15:0] code,         // PAU_CODE
    input  wire [11:0] mode,         // PAU_MODE: [1:0] PIN2, [2] INV, [3] ALIGN, [4] EXT, [5] CPOL,
                                     // [6] CPHA, [7] STUFF_MODE, [11:8] STUFF_LEN
    input  wire [1:0]  run_len,      // PAU_CFG RUN
    input  wire [6:0]  crc_cfg,
    input  wire [31:0] crc_poly,
    input  wire [31:0] crc_res,
    input  wire [31:0] half,         // H in ticks (PAU_HALF, time half)
    input  wire [3:0]  in_base,
    input  wire [3:0]  out_base,
    input  wire [15:0] gpio_in,
    input  wire [15:0] timed,        // pins on the SM's timed outputs
    input  wire [31:0] t_cur,        // T
    input  wire        on_time,      // T is on time (not passed, T - now >= 512)

    // instruction (with run)
    input  wire        ctl_we,       // SET PAU_CTL
    input  wire [7:0]  ctl_val,
    input  wire        ctl_at_t,     // SET PAU_CTL @t
    input  wire        pin_now,      // pin out_base's latch at the clock start
    input  wire        tx_push,      // OUT PINS with TX on, room checked
    input  wire [4:0]  tx_n,         // 1..16
    input  wire [15:0] tx_bits,      // in time order (bit 0 first), zero from bit tx_n up
    input  wire        rx_take,      // IN PINS with RX on, rx_len >= rx_n checked
    input  wire [4:0]  rx_n,
    input  wire        crc_reset,    // crc_busy checked
    input  wire        crc_append,   // TX queue empty and crc_busy checked
    input  wire        tx_abort,
    input  wire        feed,         // CRC feed: one ISR bit this clock
    input  wire        feed_bit,

    // timed-input events delivered this clock
    input  wire [3:0]  ev_v,
    input  wire [3:0]  ev_l,
    input  wire [31:0] ev_t0,
    input  wire [31:0] ev_t1,
    input  wire [31:0] ev_t2,
    input  wire [31:0] ev_t3,

    output wire        tx_on,        // PAU_CTL [0]
    output wire        rx_on,        // PAU_CTL [1]
    output wire        uses_a,       // the PAU takes channel A's / B's events next clock
    output wire        uses_b,
    output wire        late,         // SET PAU_CTL @t with T not on time
    output wire [12:0] status,       // PAU status 0..12 (ISA.md, Conditions)
    output wire [4:0]  tx_len,       // bits in the TX queue
    output wire [4:0]  rx_len,
    output wire        crc_busy,     // a CRC append under way
    output wire [15:0] rx_bits,      // the oldest 16 bits of the RX queue
    output wire [1:0]  pin_on,
    output wire [1:0]  pin_val,
    output wire [15:0] pin_d,
    output wire [31:0] crc           // CRC_LO / CRC_HI, MSB-aligned
);

    assign tx_on     = 1'b0;
    assign rx_on     = 1'b0;
    assign uses_a    = 1'b0;
    assign uses_b    = 1'b0;
    assign late      = 1'b0;
    // idle: TX idle, RX idle, TX room, CRC at its initial value, the line state of in_base(+1)
    wire [31:0] crc_m  = ~(32'hFFFF_FFFF >> ({27'd0, crc_cfg[4:0]} + 32'd1));
    wire [31:0] crc_0  = crc_cfg[5] ? crc_m : 32'd0;
    wire [1:0]  pair   = {gpio_in[in_base + 4'd1], gpio_in[in_base]};
    reg  [31:0] crc_r;                // the CRC's initial value, taken at RESET
    always @(posedge clk)
        if (!rst_n | reset) crc_r <= crc_0;
    assign status    = {1'b0, pair == 2'd3, pair == 2'd2, pair == 2'd1, pair == 2'd0, 3'd0,
                        crc_r == (crc_res & crc_m), 4'b0111};
    assign tx_len  = 5'd0;
    assign rx_len  = 5'd0;
    assign crc_busy  = 1'b0;
    assign rx_bits = 16'd0;
    assign pin_on    = 2'd0;
    assign pin_val   = 2'd0;
    assign pin_d     = 16'd0;
    assign crc       = crc_r;

    wire _unused = &{1'b0, run, now, code, mode, run_len, crc_cfg[6], crc_poly,
                     half, out_base, timed, t_cur, on_time, ctl_we,
                     ctl_val, ctl_at_t, pin_now, tx_push, tx_n, tx_bits, rx_take, rx_n, crc_reset,
                     crc_append, tx_abort, feed, feed_bit, ev_v, ev_l, ev_t0, ev_t1, ev_t2, ev_t3};

endmodule

`default_nettype wire
