// pau.v - Protocol Acceleration Unit of one state machine, ISA v1 (ISA.md, 4. The line layer;
// emu.py, the PAU parts of StateMachine): bit timing in ticks, line code, stuffing, CRC.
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
// Channel-A history: by ISA.md's latency rule every event delivered before clock `now` has
// instant <= now - 640 and every event delivered in clock `now` lies in [now - 640, now - 384];
// every query instant (horizon = now - 384, monitor t_mon in (now - 640, now - 384], EXT e_b in
// [now - 640, now - 384]) is >= now - 640 and within +-256 ticks of ev_t0/ev_t1, so one flip-flop
// ch_a_lvl plus 10-bit signed compares against this clock's two deliveries (ev_t0, ev_t1) suffices.
// Monitor queue depth: a bit takes >= 2 clocks and its check settles within 4 clocks of launch,
// so 3 entries never overflow.
//
// Timing: RX decoding, destuffing, rx_t and idle comparison are computed from registers alone
// (ready before the IMEM's 5.3 ns instruction arrives), and late instruction signals (ctl_we,
// tx_push, rx_take, crc_reset, crc_append, tx_abort, feed) only select at the end.
//
// Pins: pin_on / pin_val is the PAU's drive of pin out_base [0] and out_base + 1 [1] after the
// next rising edge; where pin_hit [j], the change is pin_d ticks after the edge (only on a pin in
// timed, the SM's timed outputs; elsewhere a change rounds up to the edge). pin_d is tx_d, from
// registers: the chip's placers multiply it before pin_hit, which the instruction decides.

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
    input  wire [31:0] half,         // H in ticks (32-bit register input)
    input  wire [3:0]  in_base,
    input  wire [3:0]  out_base,
    input  wire [15:0] gpio_in,
    input  wire [15:0] timed,        // pins on the SM's timed outputs
    input  wire [1:0]  pin_en,       // PIN_MASK for out_base [0] and out_base + 1 [1]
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
    input  wire        ch_a_lvl,     // channel A level before this clock's deliveries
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
    output wire [7:0]  pin_d,
    output wire [1:0]  pin_hit,
    output wire [31:0] crc           // CRC_LO / CRC_HI, MSB-aligned
);

    // ================================================================== configuration
    wire [1:0] pin2       = mode[1:0];
    wire       inv        = mode[2];
    wire       align      = mode[3];
    wire       ext        = mode[4];
    wire       cpol       = mode[5];
    wire       cpha       = mode[6];
    wire       sequal     = mode[7];
    wire [3:0] stuff_len  = mode[11:8];
    wire [4:0] slen       = {stuff_len == 4'd0, stuff_len};       // 1..16
    wire       level_code = code[15:8] == 8'd0;                   // every second half holds
    wire       rising_smp = cpol == cpha;                         // EXT sampling edge polarity

    wire       has_p0     = pin_en[0];
    wire       has_p1     = ((pin2 == 2'd1) | (pin2 == 2'd2 & ~ext)) & pin_en[1];
    wire [1:0] is_timed   = {timed[out_base + 4'd1], timed[out_base]};

    // Explicit mux-stage shifts (avoid Yosys share pass merging << / >> across paths)
    function [31:0] shl32_ones(input [4:0] sh);
        reg [31:0] s0, s1, s2, s3;
        begin
            s0 = sh[0] ? 32'hFFFF_FFFE : 32'hFFFF_FFFF;
            s1 = sh[1] ? {s0[29:0], 2'd0}  : s0;
            s2 = sh[2] ? {s1[27:0], 4'd0}  : s1;
            s3 = sh[3] ? {s2[23:0], 8'd0}  : s2;
            shl32_ones = sh[4] ? {s3[15:0], 16'd0} : s3;
        end
    endfunction

    function [15:0] shl16(input [15:0] v, input [3:0] sh);
        reg [15:0] s0, s1, s2;
        begin
            s0 = sh[0] ? {v[14:0],  1'd0} : v;
            s1 = sh[1] ? {s0[13:0], 2'd0} : s0;
            s2 = sh[2] ? {s1[11:0], 4'd0} : s1;
            shl16 = sh[3] ? {s2[7:0], 8'd0} : s2;
        end
    endfunction

    function [15:0] shr16(input [15:0] v, input [4:0] sh);
        reg [15:0] s0, s1, s2, s3;
        begin
            s0 = sh[0] ? {1'd0, v[15:1]}  : v;
            s1 = sh[1] ? {2'd0, s0[15:2]} : s0;
            s2 = sh[2] ? {4'd0, s1[15:4]} : s1;
            s3 = sh[3] ? {8'd0, s2[15:8]} : s2;
            shr16 = sh[4] ? 16'd0 : s3;
        end
    endfunction

    // Low n bits mask (n in 1..16)
    function [15:0] mask_n(input [4:0] n);
        reg [15:0] s0, s1, s2, s3;
        begin
            s0 = n[0] ? 16'hFFFE : 16'hFFFF;
            s1 = n[1] ? {s0[13:0], 2'd0} : s0;
            s2 = n[2] ? {s1[11:0], 4'd0} : s1;
            s3 = n[3] ? {s2[7:0],  8'd0} : s2;
            mask_n = n[4] ? 16'hFFFF : ~s3;
        end
    endfunction

    // PAU_CODE action at start of half `hf` for bit b after bit p, applied to line level `lv`
    function act(input [15:0] tbl, input hf, input b, input p, input lv);
        reg [1:0] a;
        begin
            a = tbl[{hf, b, p, 1'b0} +: 2];
            act = a[1] ? a[0] : lv ^ a[0];
        end
    endfunction

    // MSB-aligned CRC (top width bits of 32; 32 - width = ~crc_cfg[4:0])
    wire [31:0] cmask = shl32_ones(~crc_cfg[4:0]);
    wire [31:0] cpoly = crc_poly & cmask;
    wire [31:0] cres  = crc_res  & cmask;
    wire [31:0] cinit = crc_cfg[5] ? cmask : 32'd0;

    function [31:0] crc_step(input [31:0] c, input b, input [31:0] poly);
        crc_step = {c[30:0], 1'b0} ^ ({32{c[31] ^ b}} & poly);
    endfunction

    // Channel-A level at instant t within [now - 640, now - 384]: |t - e| <= 256, so 10-bit
    // two's-complement sign bit gives exact at_or_after(t, e).
    function ch_a_at10(
        input [9:0] t,
        input       base,
        input [1:0] ev,
        input [1:0] el,
        input [9:0] t0,
        input [9:0] t1
    );
        /* verilator lint_off UNUSEDSIGNAL */
        reg [9:0] d0, d1;
        /* verilator lint_on UNUSEDSIGNAL */
        begin
            d0 = t - t0;
            d1 = t - t1;
            ch_a_at10 = base;
            if (ev[0]) begin
                if (~d0[9]) begin
                    ch_a_at10 = el[0];
                    if (ev[1] & ~d1[9])
                        ch_a_at10 = el[1];
                end
            end else if (ev[1] & ~d1[9]) begin
                ch_a_at10 = el[1];
            end
        end
    endfunction

    // ================================================================== state
    reg  [4:0]  ctl;                       // PAU_CTL: [0] TX, [1] RX, [2] stuff, [3] CRC, [4] monitor
    reg  [31:0] crc_r;

    // TX state
    reg  [15:0] tq_b, tq_s, tq_m, tq_c;    // 16-bit TX queue: bit, stuff, monitor, CRC
    reg  [4:0]  tq_len;
    reg  [5:0]  a_cnt;                     // CRC append bits left (0..32)
    reg         a_s, a_m;                  // append stuff & monitor flags
    reg         t_act, t_half, t_bit, t_line, t_mon, t_err;
    reg         t_p, t_last;               // bit before current; last bit started
    reg  [31:0] tx_t;                      // TX half-bit phase accumulator
    reg  [4:0]  ts_run;                    // TX stuffer run count
    reg         ts_last, ts_pend, ts_pval;

    // TX monitor queue (EXT = 0): at most 3 pending checks
    reg  [31:0] mon_t [0:2];
    reg  [2:0]  mon_l;
    reg  [1:0]  mon_n;

    // PAU pin drive state: active overrides after previous edge, and deferred next-clock updates
    reg  [1:0]  p_on, p_val;
    reg  [1:0]  p_next_v, p_next_on, p_next_val;

    // RX state
    reg  [15:0] rq_b;
    reg  [4:0]  rq_len;
    reg         r_armed, r_line, r_last, r_p;
    reg  [31:0] rx_t;
    reg  [2:0]  r_run;
    reg         r_half, r_h0, r_end;
    reg         r_idle, r_has_edge;
    reg  [31:0] r_last_edge;
    reg  [4:0]  rs_run;
    reg         rs_last, r_serr, r_ovr;

    // ================================================================== clock-start outputs
    wire        pending0    = (tq_len != 5'd0) | ts_pend | (a_cnt != 6'd0);
    // In emu.py _clock() clears _pau_next before step 2.2, so step 2.2 sees no _pau_next.
    wire        was_driving = ~t_err & (ctl[0] | t_act | pending0);
    wire [1:0]  pair        = {gpio_in[in_base + 4'd1], gpio_in[in_base]};

    assign tx_on    = ctl[0];
    assign rx_on    = ctl[1];
    assign tx_len   = tq_len;
    assign rx_len   = rq_len;
    assign crc_busy = a_cnt != 6'd0;
    assign rx_bits  = rq_b;
    assign crc      = crc_r;
    assign late     = ctl_val[0] & ~ctl[0] & ~was_driving & ctl_at_t & ~on_time;

    assign status   = {
        t_err,
        pair == 2'd3, pair == 2'd2, pair == 2'd1, pair == 2'd0,
        r_ovr,
        r_serr,
        1'b0,
        crc_r == cres,
        rq_len != 5'd0,
        tq_len == 5'd0,
        ~ctl[1] | r_idle,
        ~t_act & ~pending0 & (ctl[0] | (~(|p_next_v) & ~(|p_on)))
    };

    // ================================================================== register-only time precomputes
    wire [23:0] now_p1   = now + 24'd1;
    wire [23:0] now_p2   = now + 24'd2;
    wire [23:0] now_m2   = now - 24'd2;
    wire [31:0] horizon  = {now_m2, 8'h80};                      // now * 256 - 384

    // TX due check from registered tx_t (when ctl_we initializes tx_t it is >= now + 512, never due)
    wire [23:0] tx_dhi   = tx_t[31:8] - now_p1;
    wire        tx_due_r = tx_dhi[23] | (tx_dhi == 24'd0);
    wire [7:0]  tx_d     = tx_dhi[23] ? 8'd0 : tx_t[7:0];
    wire [31:0] tx_t_inc = tx_t + half;                          // one 32-bit adder for tx_t and t_mon

    // Monitor head due check (EXT = 0) and shared 10-bit channel-A level lookups
    wire [31:0] mon_dh   = horizon - mon_t[0];
    wire        mon_due0 = (mon_n != 2'd0) & ~mon_dh[31];
    wire        mon_old  = ~ext & ((mon_dh[30:9] != 22'd0) | (mon_dh[8] & (|mon_dh[7:0])));
    wire        ch_a_hor = ev_v[1] ? ev_l[1] : ev_v[0] ? ev_l[0] : ch_a_lvl;
    wire [9:0]  cha_q0   = ext ? ev_t2[9:0] : mon_t[0][9:0];
    wire [1:0]  cha_ev0  = mon_old ? 2'b00 : ev_v[1:0];
    wire        cha_v0   = ch_a_at10(cha_q0,      ch_a_lvl, cha_ev0,   ev_l[1:0], ev_t0[9:0], ev_t1[9:0]);
    wire        ch_a_b1  = ch_a_at10(ev_t3[9:0],  ch_a_lvl, ev_v[1:0], ev_l[1:0], ev_t0[9:0], ev_t1[9:0]);
    wire        mon_lvl0 = cha_v0;
    wire        ch_a_b0  = cha_v0;

    // Channel-B edge classification (EXT = 1)
    wire        b0_smp   = ev_v[2] & (ev_l[2] == rising_smp);
    wire        b0_shf   = ev_v[2] & (ev_l[2] != rising_smp);
    wire        b1_smp   = ev_v[3] & (ev_l[3] == rising_smp);
    wire        b1_shf   = ev_v[3] & (ev_l[3] != rising_smp);
    wire        b_smp    = b0_smp | b1_smp;
    wire        b_shf    = b0_shf | b1_shf;
    wire        b_smp_ca = b0_smp ? ch_a_b0 : ch_a_b1;

    // RX time comparisons: purely from registers (ready well before instr arrives).
    // rx_lt_c uses 2x16 carry-select on the sign bit alone (keeping only the 3 carry/sign
    // bits so unused low sum bits are pruned) and a parallel != check; rx_le_h compares
    // horizon = {now - 2, 8'h80} >= rx_t directly from now.
    wire        rx_ev_any  = ev_v[0] | ev_v[1];
    wire [31:0] rx_ev_t    = ev_v[1] ? ev_t1 : ev_t0;
    wire [31:0] rx_ev_a    = ev_v[0] ? ev_t0 : ev_t1;
    wire [31:0] rx_ev_b    = ~rx_t;
    /* verilator lint_off UNUSEDSIGNAL */
    wire [16:0] rx_cd_lo   = {1'b0, rx_ev_a[15:0]}  + {1'b0, rx_ev_b[15:0]} + 17'd1;
    wire [15:0] rx_cd_hi0  = rx_ev_a[31:16] + rx_ev_b[31:16];
    wire [15:0] rx_cd_hi1  = rx_ev_a[31:16] + rx_ev_b[31:16] + 16'd1;
    /* verilator lint_on UNUSEDSIGNAL */
    (* keep *) wire rx_cd_c16 = rx_cd_lo[16];
    (* keep *) wire rx_cd_s0  = rx_cd_hi0[15];
    (* keep *) wire rx_cd_s1  = rx_cd_hi1[15];
    wire        rx_cd_neg  = rx_cd_c16 ? rx_cd_s1 : rx_cd_s0;
    wire        rx_lt_c    = ~rx_cd_neg & (rx_ev_a != rx_t);     // before(rx_t, ev_t)
    wire        rx_h_brw   = rx_t[7] & (|rx_t[6:0]);              // 8'h80 < rx_t[7:0]
    wire [23:0] rx_h_hi    = now + ~rx_t[31:8] + {23'd0, ~rx_h_brw};
    wire        rx_le_h    = rx_h_hi[23] ^ (rx_h_hi[22:1] != 22'd0); // at_or_after(horizon, rx_t)

    wire [31:0] rx_anchor = level_code ? half : {1'b0, half[31:1]};
    wire [31:0] rx_step   = level_code ? {half[30:0], 1'b0} : half;
    wire [8:0]  gap01     = ev_t1[8:0] - ev_t0[8:0];
    wire [8:0]  gap0      = {now[0], 8'h80} - ev_t0[8:0];
    wire [8:0]  gap1      = {now[0], 8'h80} - ev_t1[8:0];
    wire        anch_sm   = rx_anchor[31:9] == 23'd0;
    wire        pre_a1_w0 = anch_sm & (rx_anchor[8:0] < gap01);
    wire        tr_aft_a0 = anch_sm & (rx_anchor[8:0] <= gap0);
    wire        tr_aft_a1 = anch_sm & (rx_anchor[8:0] <= gap1);
    wire        tr_due_n  = ev_v[1] ? tr_aft_a1
                          : ev_v[0] ? (tr_aft_a0 & ~(level_code & ~r_armed & rx_lt_c))
                          : (~r_armed & rx_le_h);
    wire        tr_due_r  = ev_v[1] ? tr_aft_a1 : ev_v[0] ? tr_aft_a0 : 1'b0;

    // RX idle comparison: purely from registers (never gated by ctl_we!)
    wire [31:0] r_le_cand = rx_ev_any ? rx_ev_t : r_last_edge;
    wire [31:0] idle_diff = horizon - r_le_cand;
    wire        idle_ge   = (half[31:29] == 3'd0) & ~idle_diff[31]
                          & (idle_diff[30:0] >= {half[28:0], 2'b00});

    // ================================================================== register-only RX decode
    // Computed completely from registers (normal case + rx_rise case), then selected at the end
    // by late ctl_1[1] and rx_rise so instr/ctl_we never sits in front of RX decoding or destuff.

    // Transition-code 2-half symbols for r_p (normal) and p=0 (rx_rise), for both r_end = 0/1
    wire s1_0_e0 = act(code, 1'b0, 1'b1, r_p, 1'b0);
    wire s1_1_e0 = act(code, 1'b1, 1'b1, r_p, s1_0_e0);
    wire s0_0_e0 = act(code, 1'b0, 1'b0, r_p, 1'b0);
    wire s0_1_e0 = act(code, 1'b1, 1'b0, r_p, s0_0_e0);
    wire s1_0_e1 = act(code, 1'b0, 1'b1, r_p, 1'b1);
    wire s1_1_e1 = act(code, 1'b1, 1'b1, r_p, s1_0_e1);
    wire s0_0_e1 = act(code, 1'b0, 1'b0, r_p, 1'b1);
    wire s0_1_e1 = act(code, 1'b1, 1'b0, r_p, s0_0_e1);

    wire r1_0_e0 = act(code, 1'b0, 1'b1, 1'b0, 1'b0);
    wire r1_1_e0 = act(code, 1'b1, 1'b1, 1'b0, r1_0_e0);
    wire r0_0_e0 = act(code, 1'b0, 1'b0, 1'b0, 1'b0);
    wire r0_1_e0 = act(code, 1'b1, 1'b0, 1'b0, r0_0_e0);
    wire r1_0_e1 = act(code, 1'b0, 1'b1, 1'b0, 1'b1);
    wire r1_1_e1 = act(code, 1'b1, 1'b1, 1'b0, r1_0_e1);
    wire r0_0_e1 = act(code, 1'b0, 1'b0, 1'b0, 1'b1);
    wire r0_1_e1 = act(code, 1'b1, 1'b0, 1'b0, r0_0_e1);

    // Normal RX step (when RX was already on: ctl[1] == 1 -> rx_rise == 0)
    reg         rn_armed, rn_line, rn_last, rn_half, rn_h0, rn_end;
    reg  [2:0]  rn_run;
    reg         rn_bv, rn_b;
    reg  [1:0]  rn_sym1, rn_sym0;

    always @(*) begin
        {rn_armed, rn_line, rn_last} = {r_armed, r_line, r_last};
        {rn_half, rn_h0, rn_end, rn_run} = {r_half, r_h0, r_end, r_run};
        rn_bv   = 1'b0;
        rn_b    = 1'b0;
        rn_sym1 = 2'd0;
        rn_sym0 = 2'd0;

        if (ext) begin
            if (b_smp) begin
                rn_b    = act(code, 1'b0, 1'b1, r_p, rn_last) == (b_smp_ca ^ inv);
                rn_last = b_smp_ca ^ inv;
                rn_bv   = 1'b1;
            end
        end else if (level_code) begin
            if (ev_v[0]) begin
                if (~rn_armed & rx_lt_c) begin
                    rn_b    = act(code, 1'b0, 1'b1, r_p, rn_last) == rn_line;
                    rn_last = rn_line;
                    rn_bv   = 1'b1;
                end
                rn_line  = ev_l[0] ^ inv;
                rn_armed = 1'b0;
            end
            if (ev_v[1]) begin
                if (~ev_v[0] & ~rn_armed & rx_lt_c) begin
                    rn_b    = act(code, 1'b0, 1'b1, r_p, rn_last) == rn_line;
                    rn_last = rn_line;
                    rn_bv   = 1'b1;
                end
                rn_line  = ev_l[1] ^ inv;
                rn_armed = 1'b0;
            end
            if (tr_due_n) begin
                rn_b    = act(code, 1'b0, 1'b1, r_p, rn_last) == rn_line;
                rn_last = rn_line;
                rn_bv   = 1'b1;
            end
        end else begin
            if (ev_v[0]) begin
                if (~rn_armed & rx_lt_c) begin
                    rn_run = rn_run + 3'd1;
                    if (rn_run > {1'b0, run_len} + 3'd2) begin
                        rn_armed = 1'b1;
                    end else if (~rn_half) begin
                        rn_h0   = rn_line;
                        rn_half = 1'b1;
                    end else begin
                        rn_sym1 = rn_end ? {s1_0_e1, s1_1_e1} : {s1_0_e0, s1_1_e0};
                        rn_sym0 = rn_end ? {s0_0_e1, s0_1_e1} : {s0_0_e0, s0_1_e0};
                        if ({rn_h0, rn_line} == rn_sym1) begin
                            rn_bv = 1'b1; rn_b = 1'b1; rn_end = rn_line; rn_half = 1'b0;
                        end else if ({rn_h0, rn_line} == rn_sym0) begin
                            rn_bv = 1'b1; rn_b = 1'b0; rn_end = rn_line; rn_half = 1'b0;
                        end else begin
                            rn_armed = 1'b1;
                        end
                    end
                end
                if (rn_armed) begin
                    rn_armed = 1'b0;
                    rn_end   = rn_line;
                    rn_h0    = align ? rn_line : rn_h0;
                    rn_half  = align;
                end
                rn_line = ev_l[0] ^ inv;
                rn_run  = 3'd0;
            end

            if (ev_v[1]) begin
                if (~rn_armed & (ev_v[0] ? pre_a1_w0 : rx_lt_c)) begin
                    rn_run = rn_run + 3'd1;
                    if (rn_run > {1'b0, run_len} + 3'd2) begin
                        rn_armed = 1'b1;
                    end else if (~rn_half) begin
                        rn_h0   = rn_line;
                        rn_half = 1'b1;
                    end else begin
                        rn_sym1 = rn_end ? {s1_0_e1, s1_1_e1} : {s1_0_e0, s1_1_e0};
                        rn_sym0 = rn_end ? {s0_0_e1, s0_1_e1} : {s0_0_e0, s0_1_e0};
                        if ({rn_h0, rn_line} == rn_sym1) begin
                            rn_bv = 1'b1; rn_b = 1'b1; rn_end = rn_line; rn_half = 1'b0;
                        end else if ({rn_h0, rn_line} == rn_sym0) begin
                            rn_bv = 1'b1; rn_b = 1'b0; rn_end = rn_line; rn_half = 1'b0;
                        end else begin
                            rn_armed = 1'b1;
                        end
                    end
                end
                if (rn_armed) begin
                    rn_armed = 1'b0;
                    rn_end   = rn_line;
                    rn_h0    = align ? rn_line : rn_h0;
                    rn_half  = align;
                end
                rn_line = ev_l[1] ^ inv;
                rn_run  = 3'd0;
            end

            if (tr_due_n) begin
                rn_run = rn_run + 3'd1;
                if (rn_run > {1'b0, run_len} + 3'd2) begin
                    rn_armed = 1'b1;
                end else if (~rn_half) begin
                    rn_h0   = rn_line;
                    rn_half = 1'b1;
                end else begin
                    rn_sym1 = rn_end ? {s1_0_e1, s1_1_e1} : {s1_0_e0, s1_1_e0};
                    rn_sym0 = rn_end ? {s0_0_e1, s0_1_e1} : {s0_0_e0, s0_1_e0};
                    if ({rn_h0, rn_line} == rn_sym1) begin
                        rn_bv = 1'b1; rn_b = 1'b1; rn_end = rn_line; rn_half = 1'b0;
                    end else if ({rn_h0, rn_line} == rn_sym0) begin
                        rn_bv = 1'b1; rn_b = 1'b0; rn_end = rn_line; rn_half = 1'b0;
                    end else begin
                        rn_armed = 1'b1;
                    end
                end
            end
        end
    end

    // rx_rise RX step (starts freshly armed from ch_a_hor ^ inv, p = 0, run = 0, half = 0)
    wire        rr_init = ch_a_hor ^ inv;
    reg         rr_armed, rr_line, rr_last, rr_half, rr_h0, rr_end;
    reg  [2:0]  rr_run;
    reg         rr_bv, rr_b;
    reg  [1:0]  rr_sym1, rr_sym0;

    always @(*) begin
        rr_armed = 1'b1;
        rr_line  = rr_init;
        rr_last  = rr_init;
        rr_end   = rr_init;
        rr_half  = 1'b0;
        rr_h0    = 1'b0;
        rr_run   = 3'd0;
        rr_bv    = 1'b0;
        rr_b     = 1'b0;
        rr_sym1  = 2'd0;
        rr_sym0  = 2'd0;

        if (ext) begin
            if (b_smp) begin
                rr_b    = act(code, 1'b0, 1'b1, 1'b0, rr_last) == (b_smp_ca ^ inv);
                rr_last = b_smp_ca ^ inv;
                rr_bv   = 1'b1;
            end
        end else if (level_code) begin
            if (ev_v[0]) begin rr_line = ev_l[0] ^ inv; rr_armed = 1'b0; end
            if (ev_v[1]) begin rr_line = ev_l[1] ^ inv; rr_armed = 1'b0; end
            if (tr_due_r) begin
                rr_b    = act(code, 1'b0, 1'b1, 1'b0, rr_last) == rr_line;
                rr_last = rr_line;
                rr_bv   = 1'b1;
            end
        end else begin
            if (ev_v[0]) begin
                rr_armed = 1'b0;
                rr_end   = rr_line;
                rr_h0    = align ? rr_line : 1'b0;
                rr_half  = align;
                rr_line  = ev_l[0] ^ inv;
                rr_run   = 3'd0;
            end
            if (ev_v[1]) begin
                if (~rr_armed & pre_a1_w0) begin
                    rr_run = 3'd1;                               // <= run_len + 2 (>= 2)
                    if (~rr_half) begin
                        rr_h0   = rr_line;
                        rr_half = 1'b1;
                    end else begin
                        rr_sym1 = rr_end ? {r1_0_e1, r1_1_e1} : {r1_0_e0, r1_1_e0};
                        rr_sym0 = rr_end ? {r0_0_e1, r0_1_e1} : {r0_0_e0, r0_1_e0};
                        if ({rr_h0, rr_line} == rr_sym1) begin
                            rr_bv = 1'b1; rr_b = 1'b1; rr_end = rr_line; rr_half = 1'b0;
                        end else if ({rr_h0, rr_line} == rr_sym0) begin
                            rr_bv = 1'b1; rr_b = 1'b0; rr_end = rr_line; rr_half = 1'b0;
                        end else begin
                            rr_armed = 1'b1;
                        end
                    end
                end
                if (rr_armed) begin
                    rr_armed = 1'b0;
                    rr_end   = rr_line;
                    rr_h0    = align ? rr_line : rr_h0;
                    rr_half  = align;
                end
                rr_line = ev_l[1] ^ inv;
                rr_run  = 3'd0;
            end
            if (tr_due_r) begin
                rr_run = 3'd1;
                if (~rr_half) begin
                    rr_h0   = rr_line;
                    rr_half = 1'b1;
                end else begin
                    rr_sym1 = rr_end ? {r1_0_e1, r1_1_e1} : {r1_0_e0, r1_1_e0};
                    rr_sym0 = rr_end ? {r0_0_e1, r0_1_e1} : {r0_0_e0, r0_1_e0};
                    if ({rr_h0, rr_line} == rr_sym1) begin
                        rr_bv = 1'b1; rr_b = 1'b1; rr_end = rr_line; rr_half = 1'b0;
                    end else if ({rr_h0, rr_line} == rr_sym0) begin
                        rr_bv = 1'b1; rr_b = 1'b0; rr_end = rr_line; rr_half = 1'b0;
                    end else begin
                        rr_armed = 1'b1;
                    end
                end
            end
        end
    end

    // Register-only destuffing for normal case (rs_run/rs_last from registers, rn_b from registers)
    wire        ds_slot_n = rs_run >= slen;
    wire        ds_drop_n = ds_slot_n & (rn_b == (sequal & ~rs_last));
    wire        ds_serr_n = ds_slot_n & ~ds_drop_n;
    wire [4:0]  ds_run_n  = ds_slot_n ? {4'd0, sequal}
                          : (sequal ? (rn_b == rs_last) : rn_b) ? rs_run + 5'd1 : {4'd0, sequal};
    // Destuffing when rx_rise = 1 (rs_run = 0 < slen, so never a stuffed slot, always kept)
    wire [4:0]  ds_run_r  = (sequal | rr_b) ? 5'd1 : 5'd0;

    // Fast parallel rx_t candidates (purely from registers!)
    wire [31:0] rx_base_sum = (rx_ev_any ? rx_ev_t : rx_t) + (rx_ev_any ? rx_anchor : rx_step);
    wire [10:0] rx_tr_lo    = {1'b0, rx_ev_t[9:0]} + {2'b0, rx_anchor[8:0]} + {1'b0, rx_step[9:0]};
    wire [21:0] rx_ev_hi1   = rx_ev_t[31:10] + 22'd1;
    wire [31:0] rx_ev_tr    = {rx_tr_lo[10] ? rx_ev_hi1 : rx_ev_t[31:10], rx_tr_lo[9:0]};

    // ================================================================== step 2.2: instruction
    wire        tx_init   = ctl_we & ctl_val[0] & ~ctl[0] & ~was_driving;
    wire        rx_rise   = ctl_we & ctl_val[1] & ~ctl[1];
    wire [15:0] tx_push_m = shl16(mask_n(tx_n), tq_len[3:0]);
    wire [15:0] tx_push_b = shl16(tx_bits, tq_len[3:0]);

    reg  [4:0]  ctl_1;
    reg  [31:0] crc_1;
    reg  [15:0] tq_b_1, tq_s_1, tq_m_1, tq_c_1;
    reg  [4:0]  tq_len_1;
    reg  [5:0]  a_cnt_1;
    reg         a_s_1, a_m_1;
    reg         t_act_1, t_half_1, t_bit_1, t_line_1, t_mon_1, t_err_1, t_p_1, t_last_1;
    reg  [31:0] tx_t_1;
    reg  [4:0]  ts_run_1;
    reg         ts_last_1, ts_pend_1, ts_pval_1;
    reg  [1:0]  mon_n_1;

    reg  [1:0]  pe_v_1, pe_on_1, pe_val_1;
    reg         s22_pin_en, s22_pin_drv;
    reg         s22_line, s22_act, s22_half;

    always @(*) begin
        ctl_1       = ctl;
        crc_1       = crc_r;
        {tq_b_1, tq_s_1, tq_m_1, tq_c_1} = {tq_b, tq_s, tq_m, tq_c};
        tq_len_1    = tq_len;
        {a_cnt_1, a_s_1, a_m_1} = {a_cnt, a_s, a_m};
        {t_act_1, t_half_1, t_bit_1, t_line_1, t_mon_1, t_err_1} = {t_act, t_half, t_bit, t_line, t_mon, t_err};
        {t_p_1, t_last_1} = {t_p, t_last};
        tx_t_1      = tx_t;
        {ts_run_1, ts_last_1, ts_pend_1, ts_pval_1} = {ts_run, ts_last, ts_pend, ts_pval};
        mon_n_1     = mon_n;

        // Start of _clock(): promote p_next to pe (delay 0) and clear pn
        pe_v_1      = p_next_v;
        pe_on_1     = p_next_on;
        pe_val_1    = p_next_val;
        s22_pin_en  = 1'b0;
        s22_pin_drv = 1'b0;
        s22_line    = t_line;
        s22_act     = t_act;
        s22_half    = t_half;

        if (ctl_we) begin
            ctl_1 = ctl_val[4:0];
            if (ctl_val[0] & ~ctl[0]) begin
                t_err_1 = 1'b0;
                if (~was_driving) begin
                    t_line_1    = pin_now ^ inv;
                    ts_run_1    = 5'd0;
                    ts_last_1   = 1'b0;
                    ts_pend_1   = 1'b0;
                    t_last_1    = 1'b0;
                    tx_t_1      = (ctl_at_t & on_time) ? t_cur : {now_p2, 8'd0};
                    s22_pin_en  = 1'b1;
                    s22_pin_drv = 1'b1;
                    s22_line    = t_line_1;
                    s22_act     = 1'b0;
                    s22_half    = t_half;
                end
            end else if (~ctl_val[0] & ctl[0] & ~(~t_err & (t_act | pending0))) begin
                s22_pin_en  = 1'b1;
                s22_pin_drv = 1'b0;
            end
        end
        if (tx_push & ~t_err) begin
            tq_b_1   = tq_b | tx_push_b;
            tq_s_1   = tq_s | (tx_push_m & {16{ctl[2]}});
            tq_m_1   = tq_m | (tx_push_m & {16{ctl[4]}});
            tq_c_1   = tq_c | (tx_push_m & {16{ctl[3]}});
            tq_len_1 = tq_len + tx_n;
        end
        if (crc_reset) begin
            crc_1 = cinit;
        end
        if (crc_append & ~t_err) begin
            a_cnt_1 = {1'b0, crc_cfg[4:0]} + 6'd1;
            a_s_1   = ctl[2];
            a_m_1   = ctl[4];
        end
        if (tx_abort) begin
            ctl_1[0]  = 1'b0;
            {tq_b_1, tq_s_1, tq_m_1, tq_c_1} = 64'd0;
            tq_len_1  = 5'd0;
            a_cnt_1   = 6'd0;
            t_act_1   = 1'b0;
            ts_pend_1 = 1'b0;
            mon_n_1   = 2'd0;
            s22_pin_en  = 1'b1;
            s22_pin_drv = 1'b0;
        end

        if (s22_pin_en) begin
            if (s22_pin_drv) begin
                if (has_p0) begin
                    pe_v_1[0]   = 1'b1;
                    pe_on_1[0]  = 1'b1;
                    pe_val_1[0] = s22_line ^ inv;
                end
                if (has_p1) begin
                    pe_v_1[1]   = 1'b1;
                    pe_on_1[1]  = 1'b1;
                    pe_val_1[1] = (pin2 == 2'd1) ? ~(s22_line ^ inv)
                                                 : (s22_act ? (cpol ^ cpha ^ s22_half) : cpol);
                end
            end else begin
                if (has_p0 | p_on[0] | pe_v_1[0]) begin
                    pe_v_1[0]   = 1'b1;
                    pe_on_1[0]  = 1'b0;
                    pe_val_1[0] = 1'b0;
                end
                if (has_p1 | p_on[1] | pe_v_1[1]) begin
                    pe_v_1[1]   = 1'b1;
                    pe_on_1[1]  = 1'b0;
                    pe_val_1[1] = 1'b0;
                end
            end
        end
    end

    // Fast path for bit 0 of TX queue (bypasses 16-bit tx_push barrel shift when starting a bit)
    wire tx_q0_b = (tq_len == 5'd0) ? tx_bits[0] : tq_b[0];
    wire tx_q0_s = (tq_len == 5'd0) ? ctl[2]     : tq_s[0];
    wire tx_q0_m = (tq_len == 5'd0) ? ctl[4]     : tq_m[0];
    wire tx_q0_c = (tq_len == 5'd0) ? ctl[3]     : tq_c[0];

    // ================================================================== step 2.3: TX (shared EXT/own)
    wire tx_pending_1 = ~tx_abort & ((tq_len != 5'd0) | (tx_push & ~t_err)
                                     | (ts_pend & ~tx_init)
                                     | (a_cnt != 6'd0) | (crc_append & ~t_err));
    wire tx_drives_1  = ~t_err_1 & (ctl_1[0] | t_act_1 | tx_pending_1);

    reg  [15:0] tq_b_2, tq_s_2, tq_m_2, tq_c_2;
    reg  [4:0]  tq_len_2;
    reg  [5:0]  a_cnt_2;
    reg         t_act_2, t_half_2, t_bit_2, t_line_2, t_mon_2, t_err_2, t_p_2, t_last_2;
    reg  [31:0] tx_t_2;
    reg  [4:0]  ts_run_2;
    reg         ts_last_2, ts_pend_2, ts_pval_2;
    reg         tx_feed, a_feed;
    reg         mon_pop, mon_push, mon_clr, mon_push_l;

    reg  [1:0]  pe_v_2, pe_on_2, pe_val_2, pe_hit_2;
    reg  [1:0]  pn_v_2, pn_on_2, pn_val_2;

    reg         tx_fail, tx_start;
    reg         tx_tb, tx_ts;
    reg         sp_en, sp_drv;
    reg  [1:0]  sp_mode;                   // 0: immediate, 1: next_clock, 2: delay tx_d
    reg         v0_t, v1_t;

    always @(*) begin
        {tq_b_2, tq_s_2, tq_m_2, tq_c_2} = {tq_b_1, tq_s_1, tq_m_1, tq_c_1};
        tq_len_2    = tq_len_1;
        a_cnt_2     = a_cnt_1;
        {t_act_2, t_half_2, t_bit_2, t_line_2, t_mon_2, t_err_2} = {t_act_1, t_half_1, t_bit_1, t_line_1, t_mon_1, t_err_1};
        {t_p_2, t_last_2} = {t_p_1, t_last_1};
        tx_t_2      = tx_t_1;
        {ts_run_2, ts_last_2, ts_pend_2, ts_pval_2} = {ts_run_1, ts_last_1, ts_pend_1, ts_pval_1};
        tx_feed     = 1'b0;
        a_feed      = 1'b0;
        mon_pop     = 1'b0;
        mon_push    = 1'b0;
        mon_clr     = tx_abort;
        mon_push_l  = 1'b0;

        pe_v_2      = pe_v_1;
        pe_on_2     = pe_on_1;
        pe_val_2    = pe_val_1;
        pe_hit_2    = 2'b00;
        pn_v_2      = 2'b00;
        pn_on_2     = 2'b00;
        pn_val_2    = 2'b00;

        tx_fail     = 1'b0;
        tx_start    = 1'b0;
        tx_tb       = 1'b0;
        tx_ts       = 1'b0;
        sp_en       = 1'b0;
        sp_drv      = 1'b0;
        sp_mode     = 2'd0;
        v0_t        = 1'b0;
        v1_t        = 1'b0;

        if (ext) begin
            if (tx_drives_1) begin
                if (t_act_1) begin
                    if (b_smp) begin
                        if (t_mon_1 & ((b_smp_ca ^ inv) != t_line_1)) begin
                            tx_fail = 1'b1;
                        end else begin
                            t_act_2 = 1'b0;
                            if ((~cpha | b1_shf) & tx_pending_1) begin
                                tx_start = 1'b1;
                                sp_en    = 1'b1;
                                sp_drv   = 1'b1;
                                sp_mode  = 2'd1;                 // next_clock
                            end else if (~ctl_1[0] & ~tx_pending_1) begin
                                sp_en    = 1'b1;
                                sp_drv   = 1'b0;
                                sp_mode  = 2'd0;                 // immediate
                            end
                        end
                    end
                end else if ((b_shf | ~cpha) & tx_pending_1) begin
                    tx_start = 1'b1;
                    sp_en    = 1'b1;
                    sp_drv   = 1'b1;
                    sp_mode  = 2'd1;                             // next_clock
                end
            end
        end else begin
            // Own clock: monitor check runs even after TX stopped driving
            if ((mon_n_1 != 2'd0) & mon_due0) begin
                mon_pop = 1'b1;
                if ((mon_lvl0 ^ inv) != mon_l[0])
                    tx_fail = 1'b1;
            end
            if (~tx_fail & tx_drives_1 & tx_due_r & ~tx_init) begin
                tx_t_2 = tx_t_inc;
                if (t_act_1 & ~t_half_1) begin                   // second half of bit
                    t_half_2 = 1'b1;
                    t_line_2 = act(code, 1'b1, t_bit_1, t_p_1, t_line_1);
                    sp_en    = 1'b1;
                    sp_drv   = 1'b1;
                    sp_mode  = 2'd2;
                end else begin
                    t_act_2 = 1'b0;
                    if (tx_pending_1) begin
                        tx_start = 1'b1;
                        sp_en    = 1'b1;
                        sp_drv   = 1'b1;
                        sp_mode  = 2'd2;
                    end else begin
                        sp_en    = 1'b1;
                        sp_drv   = ctl_1[0];                     // 0: draining done -> release
                        sp_mode  = 2'd2;
                    end
                end
            end
        end

        if (tx_fail) begin
            t_err_2   = 1'b1;
            {tq_b_2, tq_s_2, tq_m_2, tq_c_2} = 64'd0;
            tq_len_2  = 5'd0;
            a_cnt_2   = 6'd0;
            t_act_2   = 1'b0;
            ts_pend_2 = 1'b0;
            mon_clr   = 1'b1;
            sp_en     = 1'b1;
            sp_drv    = 1'b0;
            sp_mode   = 2'd0;                                    // immediate
        end else if (tx_start) begin
            if (ts_pend_1) begin
                tx_tb     = ts_pval_1;
                ts_pend_2 = 1'b0;
                ts_run_2  = {4'd0, sequal};
                ts_last_2 = ts_pval_1;
            end else begin
                if (a_cnt_1 != 6'd0) begin
                    tx_tb   = crc_1[31] ^ crc_cfg[6];
                    tx_ts   = a_s_1;
                    t_mon_2 = a_m_1;
                    a_feed  = 1'b1;
                    a_cnt_2 = a_cnt_1 - 6'd1;
                end else begin
                    tx_tb    = tx_q0_b;
                    tx_ts    = tx_q0_s;
                    t_mon_2  = tx_q0_m;
                    tx_feed  = tx_q0_c;
                    tq_b_2   = {1'b0, tq_b_1[15:1]};
                    tq_s_2   = {1'b0, tq_s_1[15:1]};
                    tq_m_2   = {1'b0, tq_m_1[15:1]};
                    tq_c_2   = {1'b0, tq_c_1[15:1]};
                    tq_len_2 = tq_len_1 - 5'd1;
                end
                if (tx_ts) begin
                    ts_run_2  = (sequal ? (tx_tb == ts_last_1) : tx_tb)
                                ? ts_run_1 + 5'd1 : {4'd0, sequal};
                    ts_last_2 = tx_tb;
                    ts_pend_2 = ts_run_2 >= slen;
                    ts_pval_2 = sequal & ~tx_tb;
                end else begin
                    ts_run_2  = 5'd0;
                    ts_last_2 = 1'b0;
                end
            end
            t_p_2    = t_last_1;
            t_last_2 = tx_tb;
            t_bit_2  = tx_tb;
            t_half_2 = 1'b0;
            t_act_2  = 1'b1;
            t_line_2 = act(code, 1'b0, tx_tb, t_last_1, t_line_1);
            if (~ext & t_mon_2) begin
                mon_push   = 1'b1;
                mon_push_l = t_line_2;
            end
        end

        if (sp_en) begin
            v0_t = t_line_2 ^ inv;
            v1_t = (pin2 == 2'd1) ? ~v0_t : (t_act_2 ? (cpol ^ cpha ^ t_half_2) : cpol);
            if (sp_drv) begin
                if (has_p0) begin
                    if (sp_mode == 2'd1 | (sp_mode == 2'd2 & ~is_timed[0] & (tx_d != 8'd0))) begin
                        pn_v_2[0] = 1'b1; pn_on_2[0] = 1'b1; pn_val_2[0] = v0_t;
                    end else begin
                        pe_v_2[0] = 1'b1; pe_on_2[0] = 1'b1; pe_val_2[0] = v0_t;
                        pe_hit_2[0] = (sp_mode == 2'd2) & is_timed[0] & (tx_d != 8'd0);
                    end
                end
                if (has_p1) begin
                    if (sp_mode == 2'd1 | (sp_mode == 2'd2 & ~is_timed[1] & (tx_d != 8'd0))) begin
                        pn_v_2[1] = 1'b1; pn_on_2[1] = 1'b1; pn_val_2[1] = v1_t;
                    end else begin
                        pe_v_2[1] = 1'b1; pe_on_2[1] = 1'b1; pe_val_2[1] = v1_t;
                        pe_hit_2[1] = (sp_mode == 2'd2) & is_timed[1] & (tx_d != 8'd0);
                    end
                end
            end else begin
                if (has_p0 | p_on[0] | pe_v_2[0]) begin
                    if (sp_mode == 2'd1 | (sp_mode == 2'd2 & ~is_timed[0] & (tx_d != 8'd0))) begin
                        pn_v_2[0] = 1'b1; pn_on_2[0] = 1'b0; pn_val_2[0] = 1'b0;
                    end else begin
                        pe_v_2[0] = 1'b1; pe_on_2[0] = 1'b0; pe_val_2[0] = 1'b0;
                        pe_hit_2[0] = (sp_mode == 2'd2) & is_timed[0] & (tx_d != 8'd0);
                    end
                end
                if (has_p1 | p_on[1] | pe_v_2[1]) begin
                    if (sp_mode == 2'd1 | (sp_mode == 2'd2 & ~is_timed[1] & (tx_d != 8'd0))) begin
                        pn_v_2[1] = 1'b1; pn_on_2[1] = 1'b0; pn_val_2[1] = 1'b0;
                    end else begin
                        pe_v_2[1] = 1'b1; pe_on_2[1] = 1'b0; pe_val_2[1] = 1'b0;
                        pe_hit_2[1] = (sp_mode == 2'd2) & is_timed[1] & (tx_d != 8'd0);
                    end
                end
            end
        end
    end

    wire tx_drives_2  = ~t_err_2 & (ctl_1[0] | t_act_2 | tx_pending_1 | (|pn_v_2));

    // ================================================================== step 2.3: RX late-select commit
    // All decoder and destuffer values are ready from registers; late ctl_1/rx_rise/rx_take select here.
    wire        rb_v    = ctl_1[1] & (rx_rise ? rr_bv : rn_bv);
    wire        rb      = rx_rise ? rr_b : rn_b;
    wire        ds_drop = ctl_1[2] & ~rx_rise & ds_drop_n;
    wire        ds_serr = ctl_1[2] & ~rx_rise & ds_serr_n;
    wire        keep_b  = rb_v & ~ds_drop;
    wire        rx_feed = keep_b & ctl_1[3] & ~tx_drives_2;

    wire [15:0] rq_b_taken   = rx_take ? shr16(rq_b, rx_n) : rq_b;
    wire [4:0]  rq_len_taken = rx_take ? (rq_len - rx_n) : rq_len;
    wire [15:0] rq_b_pre     = rx_rise ? 16'd0 : rq_b_taken;
    wire [4:0]  rq_len_pre   = rx_rise ? 5'd0  : rq_len_taken;
    wire        rq_full_pre  = rq_len_pre == 5'd16;

    reg  [15:0] rq_b_2;
    integer     ri;
    always @(*) begin
        rq_b_2 = rq_b_pre;
        for (ri = 0; ri < 16; ri = ri + 1)
            if (keep_b & ~rq_full_pre & (rq_len_pre[3:0] == ri[3:0]))
                rq_b_2[ri] = rb;
    end
    wire [4:0]  rq_len_2     = rq_len_pre + {4'd0, keep_b & ~rq_full_pre};
    wire        r_ovr_2      = (rx_rise | crc_reset ? 1'b0 : r_ovr) | (keep_b & rq_full_pre);
    wire        r_serr_2     = (rx_rise | crc_reset ? 1'b0 : r_serr) | (rb_v & ds_serr);

    wire        rs_clr       = rx_rise | (ctl_we & ~ctl_val[2]);
    wire [4:0]  rs_run_2     = (rb_v & ctl_1[2]) ? (rx_rise ? ds_run_r : ds_run_n)
                             : rs_clr ? 5'd0 : rs_run;
    wire        rs_last_2    = (rb_v & ctl_1[2]) ? rb : rs_clr ? 1'b0 : rs_last;

    wire        r_armed_2    = ctl_1[1] ? (rx_rise ? rr_armed : rn_armed) : r_armed;
    wire        r_line_2     = ctl_1[1] ? (rx_rise ? rr_line  : rn_line)  : r_line;
    wire        r_last_2     = ctl_1[1] ? (rx_rise ? rr_last  : rn_last)  : r_last;
    wire        r_half_2     = ctl_1[1] ? (rx_rise ? rr_half  : rn_half)  : r_half;
    wire        r_h0_2       = ctl_1[1] ? (rx_rise ? rr_h0    : rn_h0)    : r_h0;
    wire        r_end_2      = ctl_1[1] ? (rx_rise ? rr_end   : rn_end)   : r_end;
    wire [2:0]  r_run_2      = ctl_1[1] ? (rx_rise ? rr_run   : rn_run)   : r_run;
    wire        r_p_2        = rb_v ? rb : rx_rise ? 1'b0 : r_p;

    wire        r_has_edge_2 = ctl_1[1] ? (rx_ev_any | (~rx_rise & r_has_edge)) : r_has_edge;
    wire [31:0] r_last_edge_2 = (ctl_1[1] & rx_ev_any) ? rx_ev_t : r_last_edge;
    wire        r_idle_pre   = rx_rise ? 1'b1 : r_idle;
    wire        r_idle_ev    = rx_ev_any ? 1'b0 : r_idle_pre;
    wire        r_idle_2     = ctl_1[1] ? (r_idle_ev | (r_has_edge_2 & idle_ge)) : r_idle;

    wire        tr_due_sel   = rx_rise ? tr_due_r : tr_due_n;
    wire        rx_t_upd     = ctl_1[1] & ~ext & (rx_ev_any | tr_due_sel);
    wire [31:0] rx_t_next    = ~rx_t_upd ? rx_t : (rx_ev_any & tr_due_sel) ? rx_ev_tr : rx_base_sum;

    // ================================================================== step 2.3: CRC (merged TX/RX, then feed)
    // TX and RX CRC feeds are mutually exclusive (when TX starts a bit, tx_drives_2 = 1 -> rx_feed = 0).
    // When `feed` is asserted, no other step-2.2 PAU instruction runs, so the pre-feed CRC depends
    // only on registers (ready before the IMEM's 5.3 ns instruction arrives), avoiding two chained
    // CRC steps after late instruction signals.
    wire        tx_fail_r   = ext ? (was_driving & t_act & b_smp & t_mon & ((b_smp_ca ^ inv) != t_line))
                                  : ((mon_n != 2'd0) & mon_due0 & ((mon_lvl0 ^ inv) != mon_l[0]));
    wire        tx_start_r  = ~tx_fail_r & was_driving
                            & (ext ? (t_act ? (b_smp & (~cpha | b1_shf) & pending0)
                                            : ((b_shf | ~cpha) & pending0))
                                   : (tx_due_r & ~(t_act & ~t_half) & pending0));
    wire        tx_end_r    = ext ? b_smp : (tx_due_r & t_half);
    wire        tx_rel_def  = ~ext & was_driving & tx_due_r & t_act & t_half & (tx_d != 8'd0)
                            & (((has_p0 | p_on[0] | p_next_v[0]) & ~is_timed[0])
                             | ((has_p1 | p_on[1] | p_next_v[1]) & ~is_timed[1]));
    wire        tx_drv2_r   = ~t_err & ~tx_fail_r & (ctl[0] | pending0 | (t_act & ~tx_end_r) | tx_rel_def);
    wire        a_feed_r    = tx_start_r & ~ts_pend & (a_cnt != 6'd0);
    wire        tx_feed_r   = tx_start_r & ~ts_pend & (a_cnt == 6'd0) & tq_c[0];
    wire        rx_feed_r   = ctl[1] & rn_bv & ~(ctl[2] & ds_drop_n) & ctl[3] & ~tx_drv2_r;
    wire [31:0] crc_line_r  = a_feed_r ? {crc_r[30:0], 1'b0}
                            : (tx_feed_r | rx_feed_r) ? crc_step(crc_r, tx_feed_r ? tq_b[0] : rn_b, cpoly)
                            : crc_r;

    wire [31:0] crc_line = a_feed ? {crc_1[30:0], 1'b0}
                         : (tx_feed | rx_feed) ? crc_step(crc_1, tx_feed ? tx_tb : rb, cpoly)
                         : crc_1;
    wire [31:0] crc_4    = feed ? crc_step(crc_line_r, feed_bit, cpoly) : crc_line;

    // ================================================================== outputs: pins & uses_a/b
    assign pin_d   = tx_d;
    assign pin_hit = run ? pe_hit_2 : 2'b00;

    wire [1:0]  p_on_end  = {(pe_v_2[1] ? pe_on_2[1]  : p_on[1]),
                             (pe_v_2[0] ? pe_on_2[0]  : p_on[0])};
    wire [1:0]  p_val_end = {(pe_v_2[1] ? pe_val_2[1] : p_val[1]),
                             (pe_v_2[0] ? pe_val_2[0] : p_val[0])};

    assign pin_on  = reset ? 2'b00 : (run ? p_on_end  : p_on);
    assign pin_val = run ? p_val_end : p_val;

    wire [2:0]  ctl_use_r = {ctl[4], ctl[1:0]};
    wire [2:0]  ctl_use_1 = tx_abort ? {ctl[4], ctl[1], 1'b0}
                          : ctl_we   ? {ctl_val[4], ctl_val[1:0]}
                          : ctl_use_r;
    wire [2:0]  ctl_next  = reset ? 3'd0 : (run ? ctl_use_1 : ctl_use_r);
    assign uses_a = ctl_next[1] | (ctl_next[0] & ctl_next[2]);
    assign uses_b = ext & (ctl_next[0] | ctl_next[1]);

    // ================================================================== monitor queue next state
    wire [1:0]  mon_after_pop = mon_clr ? 2'd0 : (mon_n_1 - {1'b0, mon_pop});
    wire [1:0]  mon_n_next    = mon_after_pop + {1'b0, mon_push & ~mon_clr};

    // ================================================================== registers
    always @(posedge clk) begin
        if (!rst_n || reset) begin
            ctl         <= 5'd0;
            crc_r       <= rst_n ? cinit : 32'd0;
            {tq_b, tq_s, tq_m, tq_c} <= 64'd0;
            tq_len      <= 5'd0;
            {a_cnt, a_s, a_m} <= 8'd0;
            {t_act, t_half, t_bit, t_line, t_mon, t_err, t_p, t_last} <= 8'd0;
            tx_t        <= 32'd0;
            {ts_run, ts_last, ts_pend, ts_pval} <= 8'd0;
            mon_n       <= 2'd0;
            mon_l       <= 3'd0;
            mon_t[0]    <= 32'd0;
            mon_t[1]    <= 32'd0;
            mon_t[2]    <= 32'd0;
            {p_on, p_val, p_next_v, p_next_on, p_next_val} <= 10'd0;
            rq_b        <= 16'd0;
            rq_len      <= 5'd0;
            r_armed     <= 1'b1;
            {r_line, r_last, r_p, r_half, r_h0, r_end} <= 6'd0;
            rx_t        <= 32'd0;
            r_run       <= 3'd0;
            r_idle      <= 1'b1;
            r_has_edge  <= 1'b0;
            r_last_edge <= 32'd0;
            {rs_run, rs_last, r_serr, r_ovr} <= 8'd0;
        end else if (run) begin
            ctl         <= ctl_1;
            crc_r       <= crc_4;
            {tq_b, tq_s, tq_m, tq_c} <= {tq_b_2, tq_s_2, tq_m_2, tq_c_2};
            tq_len      <= tq_len_2;
            {a_cnt, a_s, a_m} <= {a_cnt_2, a_s_1, a_m_1};
            {t_act, t_half, t_bit, t_line, t_mon, t_err, t_p, t_last}
                        <= {t_act_2, t_half_2, t_bit_2, t_line_2, t_mon_2, t_err_2, t_p_2, t_last_2};
            tx_t        <= tx_t_2;
            {ts_run, ts_last, ts_pend, ts_pval} <= {ts_run_2, ts_last_2, ts_pend_2, ts_pval_2};

            mon_n <= mon_n_next;
            if (mon_pop) begin
                mon_t[0] <= mon_t[1];
                mon_t[1] <= mon_t[2];
                mon_l[0] <= mon_l[1];
                mon_l[1] <= mon_l[2];
            end
            if (mon_push & ~mon_clr) begin
                case (mon_after_pop)
                    2'd0:    begin mon_t[0] <= tx_t_inc; mon_l[0] <= mon_push_l; end
                    2'd1:    begin mon_t[1] <= tx_t_inc; mon_l[1] <= mon_push_l; end
                    default: begin mon_t[2] <= tx_t_inc; mon_l[2] <= mon_push_l; end
                endcase
            end

            p_on        <= p_on_end;
            p_val       <= p_val_end;
            p_next_v    <= pn_v_2;
            p_next_on   <= pn_on_2;
            p_next_val  <= pn_val_2;

            rq_b        <= rq_b_2;
            rq_len      <= rq_len_2;
            r_armed     <= r_armed_2;
            {r_line, r_last, r_p, r_half, r_h0, r_end}
                        <= {r_line_2, r_last_2, r_p_2, r_half_2, r_h0_2, r_end_2};
            rx_t        <= rx_t_next;
            r_run       <= r_run_2;
            r_idle      <= r_idle_2;
            r_has_edge  <= r_has_edge_2;
            r_last_edge <= r_last_edge_2;
            {rs_run, rs_last, r_serr, r_ovr} <= {rs_run_2, rs_last_2, r_serr_2, r_ovr_2};
        end
    end

    wire _unused = &{1'b0, ctl_val[7:5], b0_shf, ev_t2[31:10], ev_t3[31:10], rx_h_hi[0]};

endmodule

`default_nettype wire
