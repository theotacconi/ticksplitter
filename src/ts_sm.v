// ts_sm.v - one Ticksplitter state machine, ISA v1 (sim/model/ISA.md, emu.py): fetch, execute,
// time (T, E, S, passed), the timed-write queue, the event queues, conditions, its PAU and its
// host registers (HOST.md 0x01..0x1F, 0x30..0x3F).
//
// A clock with run = 1 is one emu.py StateMachine._clock(), in ISA.md order:
//   passed and the timed-write queue head (step 2.1)  ->  the instruction or its stall (2.2)
//   -> PAU (2.3)  ->  conditions for the next clock (2.4).
// Host register writes land at the end of the clock, over the SM's own (the host wins); reads
// take the clock-start state. CTRL.RESET (reset) lands at the end of the clock too.
//
// Fetch: the IMEM reads imem_addr at the clock edge (SRAM): imem_addr is the next PC, so instr
// is always mem[pc]. Stalls: RETRY issues the instruction again next clock; the others (WAIT,
// PULL, PUSH, IRQ wait, CRC feed) are decoded from the word and re-evaluated.
//
// Events: the chip hands over, during clock c - 1, the events due at clock c (ev_v, ev_t, ev_l:
// A then B, older first). They enter the queues at the end of clock c - 1, so the instruction of
// clock c sees them as emu.py's step 1.2 does; a channel the PAU uses hands them to the PAU in
// clock c instead (pev_*).
//
// Pins: the latch writes for the next rising edge (out_*, dir_*: deferred writes, then the
// queue's, then the instruction's, PIN_MASK applied) and the edges of the SM's two timed
// outputs (te_*: the level and its delay d in ticks after the edge).

`default_nettype none

module ts_sm (
    input  wire        clk,
    input  wire        rst_n,         // synchronous, active-low (chip reset)
    input  wire        en,            // CTRL EN: RW* registers are writable while 0
    input  wire        run,           // EN or STEP: this clock is a step
    input  wire        reset,         // CTRL.RESET, at the end of this clock
    input  wire        rcv,           // the SM runs next clock: it takes the events due then
    input  wire [23:0] now,           // chip time in clocks (now ticks = {now, 8'd0})
    input  wire [23:0] now_n,         // now + 1, from its own register

    output wire [7:0]  imem_addr,     // read at the clock edge
    input  wire [15:0] instr,         // mem[pc]

    input  wire        h_we,          // host register write, at the end of the clock
    input  wire [5:0]  h_addr,        // 0x00..0x1F, 0x30..0x3F
    input  wire [15:0] h_wdata,
    output reg  [15:0] h_rdata,       // register h_addr (0x00 STATUS and 0x1C FIFO_LEVEL: 0)

    input  wire [15:0] gpio_in,       // the pins through the synchronizer
    input  wire [15:0] latch_out,     // the shared latches, as at the clock start
    input  wire [15:0] latch_dir,
    output wire [15:0] out_we,        // latch writes at the next rising edge
    output wire [15:0] out_val,
    output wire [15:0] dir_we,
    output wire [15:0] dir_val,
    output reg  [1:0]  te_we,         // timed outputs 0, 1: an edge in the next clock
    output reg  [1:0]  te_val,
    output reg  [15:0] te_d,          // its delay after the rising edge, ticks ([8 j +: 8])
    output wire [9:0]  tout,          // OUT_TIMED in PIN_MASK: [4 j +: 4] pin, [8 + j] on (claims)
    input  wire [1:0]  tout_lost,     // a higher SM's timed output has that pin
    output wire [1:0]  tout_on,       // the timed outputs in use
    output wire [12:0] tick_pins,     // TICK_PINS
    output wire [3:0]  pau_pin,       // out_base: the PAU's pins are pau_pin + j, j = 0, 1
    output wire [1:0]  pau_on,        // the PAU drives pin j over the latch after the next edge
    output wire [1:0]  pau_val,
    output wire [1:0]  pau_hit,       // pin j's change is pau_d ticks after the edge
    output wire [7:0]  pau_d,

    input  wire [3:0]  ev_v,          // events due next clock: A0, A1, B0, B1
    input  wire [127:0] ev_t,         // their instants [32 i +: 32]
    input  wire [3:0]  ev_l,          // their levels
    input  wire        ev_a_lvl,      // channel A level before next clock's deliveries

    input  wire        tx_empty,      // TX FIFO front
    input  wire [15:0] tx_data,
    output wire        tx_pop,
    input  wire        rx_full,       // RX FIFO front
    output wire        rx_push,
    output wire [15:0] rx_data,
    input  wire        tx_fifo_empty, // the whole FIFOs: SM status 6, 7
    input  wire        rx_fifo_full,

    output reg  [7:0]  irq,           // IRQ flags
    input  wire [7:0]  peer_irq,      // the peer's, as at the clock start
    output reg         peer_we,       // IRQ peer: sets / clears the peer's flag peer_idx
    output wire [2:0]  peer_idx,
    output wire        peer_val,
    input  wire        in_we,         // the peer's write to our flag in_idx: lands after ours
    input  wire [2:0]  in_idx,
    input  wire        in_val,

    output reg  [9:0]  irq_mask,      // IRQ_MASK
    output reg  [4:0]  fifo_split,    // FIFO_SPLIT, for the FIFOs to take on RESET
    output reg  [7:0]  pc,
    output reg         stalled,
    output reg         late,
    output reg         overrun
);

    // ================================================================== host configuration
    reg  [7:0]  wrap_bot, wrap_top;
    reg  [3:0]  in_base, out_base, set_base;
    reg  [2:0]  set_count;
    reg  [15:0] pin_mask;
    reg         in_shr, out_shr;
    reg  [3:0]  push_thr, pull_thr;
    reg  [31:0] cond_cfg;
    reg  [11:0] p_mode;               // PAU_MODE
    reg  [15:0] p_code;               // PAU_CODE
    reg  [1:0]  p_run;                // PAU_CFG
    reg  [6:0]  crc_cfg;
    reg  [31:0] crc_poly, crc_res;
    reg  [3:0]  unit;
    reg  [12:0] tpins;                // TICK_PINS [12:8], [4:0]
    reg  [12:0] otimed;               // OUT_TIMED
    reg  [31:0] half;                 // H

    // ================================================================== state
    reg  [15:0] x, y, isr, osr;
    reg  [4:0]  isr_cnt, osr_cnt;
    reg  [4:0]  cnt;                  // CRC feed bits left
    reg         retry;
    reg         tmo_flag, ev_level, ev_chan;
    reg  [31:0] cond;                 // COND, slots 3..0
    reg  [15:0] prev_gpio;
    reg  [31:0] t_cur, e_cur;         // T, E
    reg  [15:0] step_s;               // S
    reg         passed;

    // timed-write queue: instant, latch (0 out, 1 dir), mask, value, forced late
    reg  [31:0] q_t   [0:3];
    reg  [3:0]  q_l, q_f;
    reg  [3:0]  q_c;                  // the entry's T[31:8] is its predecessor's, and it is not forced
    reg  [15:0] q_m   [0:3];
    reg  [15:0] q_v   [0:3];
    reg  [2:0]  q_n;
    reg  [15:0] nx_om, nx_ov, nx_dm, nx_dv;   // writes deferred to the next rising edge

    // event queues: instant and level, the oldest at 0
    reg  [31:0] ea_t  [0:3];
    reg  [31:0] eb_t  [0:3];
    reg  [3:0]  ea_l, eb_l;
    reg  [2:0]  ea_n, eb_n;

    // ================================================================== decode
    wire [2:0] op      = instr[15:13];
    wire [2:0] f_hi    = instr[7:5];          // IN src, OUT / ALU dest
    wire       f_auto  = instr[4];
    wire [4:0] n       = {instr[3:0] == 4'd0, instr[3:0]};   // IN / OUT / feed count, 1..16
    wire [2:0] alu_op  = instr[12:10];
    wire [2:0] alu_src = instr[2:0];
    wire [1:0] c_type  = instr[7:6];
    wire [7:0] target  = instr[7:0];
    wire [7:0] imm     = instr[7:0];
    wire       at_t    = instr[12];           // IN / OUT / SET
    wire       plus    = instr[11];

    localparam OP_JMP = 3'd0, OP_TIME = 3'd1, OP_IN = 3'd2, OP_OUT = 3'd3, OP_ALU = 3'd4,
               OP_WAIT = 3'd5, OP_CTRL = 3'd6, OP_SET = 3'd7;
    localparam R_PINS = 3'd0, R_PINDIRS = 3'd1, R_X = 3'd2, R_Y = 3'd3, R_ISR = 3'd4,
               R_OSR = 3'd5, R_NULL = 3'd6, R_SPECIAL = 3'd7;

    // reserved encodings execute as a NOP
    wire low3_z  = instr[10:8] == 3'd0;
    wire v_jmp   = op == OP_JMP & instr[9:8] == 2'd0 & instr[12:10] != 3'd1;
    wire t_meas  = instr[12:10] == 3'd6;
    wire t_src   = instr[2:0] == R_X | instr[2:0] == R_Y | instr[2:0] == R_OSR | instr[2:0] == R_NULL;
    wire v_time  = op == OP_TIME & (t_meas ? ~instr[9] & ~instr[8] & instr[6:4] == 3'd0 & instr[2:0] == 3'd0
                                           : instr[9] | (instr[8:3] == 6'd0 & t_src));
    wire v_in    = op == OP_IN  & low3_z & (~plus | at_t) & (~at_t | (f_hi == R_PINS));
    wire v_out   = op == OP_OUT & low3_z & (~plus | at_t) & (~at_t | (f_hi[2:1] == 2'd0));
    wire v_alu   = op == OP_ALU & instr[9:8] == 2'd0 & instr[4:3] == 2'd0;
    wire w_until = op == OP_WAIT & instr[11:10] == 2'd0 & instr[12] == 1'b0 & instr[9:0] == 10'd0;
    wire w_event = op == OP_WAIT & instr[11:10] == 2'd1 & instr[9:8] != 2'd3 & ~(instr[12] & instr[7])
                 & instr[6:0] == 7'd0;
    wire w_cond  = op == OP_WAIT & instr[11:10] == 2'd2 & instr[9:8] == 2'd0 & instr[6:2] == 5'd0;
    wire c_ok    = op == OP_CTRL & instr[12:11] == 2'd0 & low3_z;
    wire is_irq  = c_ok & c_type == 2'd0;
    wire is_fifo = c_ok & c_type == 2'd1 & instr[2:0] == 3'd0;
    wire is_fl   = c_ok & c_type == 2'd2 & instr[5:3] == 3'd0;
    wire is_pau  = c_ok & c_type == 2'd3 & (instr[5:4] == 2'd3 | instr[3:0] == 4'd0);
    wire is_feed = is_pau & instr[5:4] == 2'd3;
    wire set_at  = op == OP_SET & (~plus | at_t);
    wire set_ok  = set_at & instr[10:8] <= 3'd4
                 & ~(at_t & (instr[10:8] == 3'd2 | instr[10:8] == 3'd3));

    wire [7:0] pc_next  = (pc == wrap_top) ? wrap_bot : pc + 8'd1;
    wire [4:0] pull_at  = {pull_thr == 4'd0, pull_thr};
    wire [4:0] push_at  = {push_thr == 4'd0, push_thr};
    wire       n_is_16  = instr[3:0] == 4'd0;
    wire [3:0] n_rem    = 4'd0 - instr[3:0];                 // 16 - n, in 0..15

    // Explicit mux-stage shift/rotate/mask helpers so Yosys' share pass does not merge
    // IN, OUT, SET and TIME shifters across exclusive instruction branches.
    function [15:0] shl16_4(input [15:0] v, input [3:0] sh);
        reg [15:0] s0, s1, s2;
        begin
            s0 = sh[0] ? {v[14:0],  1'd0} : v;
            s1 = sh[1] ? {s0[13:0], 2'd0} : s0;
            s2 = sh[2] ? {s1[11:0], 4'd0} : s1;
            shl16_4 = sh[3] ? {s2[7:0], 8'd0} : s2;
        end
    endfunction

    function [15:0] shr16_4(input [15:0] v, input [3:0] sh);
        reg [15:0] s0, s1, s2;
        begin
            s0 = sh[0] ? {1'd0, v[15:1]}  : v;
            s1 = sh[1] ? {2'd0, s0[15:2]} : s0;
            s2 = sh[2] ? {4'd0, s1[15:4]} : s1;
            shr16_4 = sh[3] ? {8'd0, s2[15:8]} : s2;
        end
    endfunction

    function [15:0] rotl16(input [15:0] v, input [3:0] sh);
        reg [15:0] s0, s1, s2;
        begin
            s0 = sh[0] ? {v[14:0],  v[15]}    : v;
            s1 = sh[1] ? {s0[13:0], s0[15:14]} : s0;
            s2 = sh[2] ? {s1[11:0], s1[15:12]} : s1;
            rotl16 = sh[3] ? {s2[7:0], s2[15:8]} : s2;
        end
    endfunction

    function [15:0] shl16_8(input [7:0] v, input [3:0] sh);
        reg [15:0] s0, s1, s2;
        begin
            s0 = sh[0] ? {7'd0, v, 1'd0} : {8'd0, v};
            s1 = sh[1] ? {s0[13:0], 2'd0} : s0;
            s2 = sh[2] ? {s1[11:0], 4'd0} : s1;
            shl16_8 = sh[3] ? {s2[7:0], 8'd0} : s2;
        end
    endfunction

    function [15:0] mask16_n(input [3:0] n4);
        reg [15:0] s0, s1, s2, s3;
        begin
            s0 = n4[0] ? 16'hFFFE : 16'hFFFF;
            s1 = n4[1] ? {s0[13:0], 2'd0} : s0;
            s2 = n4[2] ? {s1[11:0], 4'd0} : s1;
            s3 = n4[3] ? {s2[7:0],  8'd0} : s2;
            mask16_n = (n4 == 4'd0) ? 16'hFFFF : ~s3;
        end
    endfunction

    wire [15:0] m_n = mask16_n(instr[3:0]);                  // the low n bits

    // ================================================================== time
    wire [31:0] now_t   = {now, 8'd0};
    wire [31:0] d_tn    = t_cur - now_t;                     // T - now
    wire        ge_t    = d_tn[31] | (d_tn == 32'd0);        // now at or after T
    wire        passed_e = passed | ge_t;                    // step 2.1
    wire        on_time = ~passed_e & ~d_tn[31] & (d_tn[30:9] != 22'd0);   // T - now >= 512

    // the duration d << U (TIME) and S << U (@t+): flat operand select before the unit shifter
    wire        tm_op   = op == OP_TIME;
    wire        sh_imm  = tm_op & instr[9];
    wire        sh_x    = tm_op & ~instr[9] & (instr[2:0] == R_X);
    wire        sh_y    = tm_op & ~instr[9] & (instr[2:0] == R_Y);
    wire        sh_osr  = tm_op & ~instr[9] & (instr[2:0] == R_OSR);
    wire [15:0] sh_in   = ({16{~tm_op}} & step_s)
                        | ({16{sh_imm}} & {7'd0, instr[8:0]})
                        | ({16{sh_x}}   & x)
                        | ({16{sh_y}}   & y)
                        | ({16{sh_osr}} & osr);
    wire [30:0] dl0     = unit[0] ? {14'd0, sh_in, 1'd0} : {15'd0, sh_in};
    wire [30:0] dl1     = unit[1] ? {dl0[28:0], 2'd0} : dl0;
    wire [30:0] dl2     = unit[2] ? {dl1[26:0], 4'd0} : dl1;
    wire [30:0] delta   = unit[3] ? {dl2[22:0], 8'd0} : dl2;
    // one 32-bit 4x8 carry-select adder: T +- delta, now + delta, E + delta, T + S << U.
    // (* keep *) on the 5 byte carry-out bits alone stops ABC from rippling across bytes
    // while still letting ABC fold the sum bits and muxes for area.
    wire [31:0] add_a   = tm_op & instr[12:10] == 3'd3 ? e_cur
                        : tm_op & (instr[12:10] == 3'd2 | instr[12:10] == 3'd4) ? now_t : t_cur;
    wire        add_sub = tm_op & instr[12:10] == 3'd1;
    wire [31:0] add_b   = {1'b0, delta} ^ {32{add_sub}};
    wire [8:0]  ts_b0   = {1'b0, add_a[7:0]}   + {1'b0, add_b[7:0]}   + {8'd0, add_sub};
    wire [8:0]  ts_b1_0 = {1'b0, add_a[15:8]}  + {1'b0, add_b[15:8]};
    wire [8:0]  ts_b1_1 = {1'b0, add_a[15:8]}  + {1'b0, add_b[15:8]}  + 9'd1;
    wire [8:0]  ts_b2_0 = {1'b0, add_a[23:16]} + {1'b0, add_b[23:16]};
    wire [8:0]  ts_b2_1 = {1'b0, add_a[23:16]} + {1'b0, add_b[23:16]} + 9'd1;
    wire [7:0]  ts_b3_0 = add_a[31:24]         + add_b[31:24];
    wire [7:0]  ts_b3_1 = add_a[31:24]         + add_b[31:24]         + 8'd1;
    (* keep *) wire ts_c0   = ts_b0[8];
    (* keep *) wire ts_c1_0 = ts_b1_0[8];
    (* keep *) wire ts_c1_1 = ts_b1_1[8];
    (* keep *) wire ts_c2_0 = ts_b2_0[8];
    (* keep *) wire ts_c2_1 = ts_b2_1[8];
    wire        ts_c1   = ts_c0 ? ts_c1_1 : ts_c1_0;
    wire        ts_c2   = ts_c1 ? ts_c2_1 : ts_c2_0;
    wire [31:0] t_sum   = {ts_c2 ? ts_b3_1      : ts_b3_0,
                           ts_c1 ? ts_b2_1[7:0] : ts_b2_0[7:0],
                           ts_c0 ? ts_b1_1[7:0] : ts_b1_0[7:0],
                           ts_b0[7:0]};
    // time at least (used only when passed_e = 0, so 0 < d_tn < 2^31): delta > d_tn[30:0]
    // 8 nibbles reduced in a 3-level tree (faster than 8-bit bytes, half the area of a bit tree).
    wire [7:0]  cg0 = {delta[30:28] > d_tn[30:28], delta[27:24] > d_tn[27:24],
                       delta[23:20] > d_tn[23:20], delta[19:16] > d_tn[19:16],
                       delta[15:12] > d_tn[15:12], delta[11:8]  > d_tn[11:8],
                       delta[7:4]   > d_tn[7:4],   delta[3:0]   > d_tn[3:0]};
    wire [7:1]  ce0 = {delta[30:28] == d_tn[30:28], delta[27:24] == d_tn[27:24],
                       delta[23:20] == d_tn[23:20], delta[19:16] == d_tn[19:16],
                       delta[15:12] == d_tn[15:12], delta[11:8]  == d_tn[11:8],
                       delta[7:4]   == d_tn[7:4]};
    wire [3:0]  cg1 = {cg0[7] | (ce0[7] & cg0[6]), cg0[5] | (ce0[5] & cg0[4]),
                       cg0[3] | (ce0[3] & cg0[2]), cg0[1] | (ce0[1] & cg0[0])};
    wire [3:1]  ce1 = {ce0[7] & ce0[6], ce0[5] & ce0[4], ce0[3] & ce0[2]};
    wire [1:0]  cg2 = {cg1[3] | (ce1[3] & cg1[2]), cg1[1] | (ce1[1] & cg1[0])};
    wire        ce2 = ce1[3] & ce1[2];
    wire        cand_af = cg2[1] | (ce2 & cg2[0]);
    // measure: (now - T) >> U or (E - T) >> U, saturated. Both differences are computed from
    // registers alone so instr[7] selects after the 32-bit subtractors.
    function [15:0] measure(input [31:0] d, input [3:0] u);
        reg [31:0] s0, s1, s2, s3;
        begin
            s0 = u[0] ? {1'd0, d[31:1]} : d;
            s1 = u[1] ? {2'd0, s0[31:2]} : s0;
            s2 = u[2] ? {4'd0, s1[31:4]} : s1;
            s3 = u[3] ? {8'd0, s2[31:8]} : s2;
            measure = d[31] ? 16'd0 : (s3[31:16] != 16'd0) ? 16'hFFFF : s3[15:0];
        end
    endfunction
    wire [31:0] d_nt = ~d_tn + 32'd1;                        // now - T, from register-only d_tn
    wire [31:0] d_et = e_cur - t_cur;                        // E - T, register-only
    wire [15:0] meas = measure(instr[7] ? d_nt : d_et, unit);

    // IN @t: s(T) = T rounded up to a clock; e = now - s(T) in clocks
    wire [23:0] s_c     = t_cur[31:8] + {23'd0, t_cur[7:0] != 8'd0};
    wire [23:0] e_c     = now - s_c;
    wire        smp_wait = ~passed_e | e_c == 24'd0 | e_c == 24'd1;
    wire        smp_late = ~(passed_e & e_c == 24'd2);

    // ================================================================== timed outputs
    wire        tc0 = otimed[4]  & pin_mask[otimed[3:0]];
    wire        tc1 = otimed[12] & pin_mask[otimed[11:8]];
    wire        to1 = tc1 & ~tout_lost[1];
    wire        to0 = tc0 & ~tout_lost[0] & ~(to1 & otimed[11:8] == otimed[3:0]);   // one per pin
    wire [15:0] tp0 = to0 ? 16'd1 << otimed[3:0] : 16'd0;
    wire [15:0] tp1 = to1 ? 16'd1 << otimed[11:8] : 16'd0;
    assign tout = {tc1, tc0, otimed[11:8], otimed[3:0]};
    assign tout_on = {to1, to0};
    assign tick_pins = tpins;

    // ================================================================== step 2.1: queue head
    // Pop the consecutive entries due in the next clock [now + 256, now + 512), as emu.py
    // _pop_tw_queue: a late one (forced, or its instant past) alone, at the next edge. Only the
    // head compares its instant with now: an entry after a due one is due exactly when it shares
    // its clock (q_c, found when it was queued), else it is late or later and the pops stop.
    // The head is late (forced, or its clock T[31:8] before now + 1) only from the clock it
    // becomes the head (a due head pops): h_late is found a clock ahead, for the next head.
    // The rest is parallel, every term from registers: which entries are due, which touch a
    // timed output, and which pairs would place two edges on one output this clock.
    reg         h_late;
    wire [3:0]  q_vld  = {q_n > 3'd3, q_n > 3'd2, q_n > 3'd1, q_n > 3'd0};
    wire [3:0]  q_due  = {q_c[3:1], q_t[0][31:8] == now_n & ~h_late} & q_vld;
    wire        lp     = q_vld[0] & h_late;                     // the late head pops alone
    reg  [3:0]  raw_tch0, raw_tch1, cfl0, cfl1;
    reg  [3:0]  tch0, tch1, cfl, pr;                            // touches output 0 / 1, conflict, pops
    reg  [2:0]  npop;
    reg         pl_late;
    reg  [15:0] pp_om, pp_ov, pp_dm, pp_dv;        // the pops' writes at the next edge
    reg  [15:0] pn_om, pn_ov, pn_dm, pn_dv;        // and those rounded up to the edge after
    reg  [1:0]  ar_v, ar_val;
    reg  [7:0]  ar_d0, ar_d1;
    reg  [15:0] q_pm;
    integer i, k2;
    always @(*) begin
        for (i = 0; i < 4; i = i + 1) begin
            raw_tch0[i] = ~q_l[i] & q_m[i][otimed[3:0]];
            raw_tch1[i] = ~q_l[i] & q_m[i][otimed[11:8]];
            tch0[i] = raw_tch0[i] & to0;
            tch1[i] = raw_tch1[i] & to1;
        end
        cfl0 = 4'd0;
        cfl1 = 4'd0;
        for (i = 1; i < 4; i = i + 1)
            for (k2 = 0; k2 < i; k2 = k2 + 1)
                if (q_t[k2][7:0] != q_t[i][7:0]) begin
                    if (raw_tch0[k2] & raw_tch0[i]) cfl0[i] = 1'b1;
                    if (raw_tch1[k2] & raw_tch1[i]) cfl1[i] = 1'b1;
                end
        cfl = (cfl0 & {4{to0}}) | (cfl1 & {4{to1}});
        pr[0] = q_due[0];
        for (i = 1; i < 4; i = i + 1)
            pr[i] = pr[i - 1] & q_due[i] & ~cfl[i];
        npop    = lp ? 3'd1 : {2'd0, pr[0]} + {2'd0, pr[1]} + {2'd0, pr[2]} + {2'd0, pr[3]};
        pl_late = lp | (pr[0] & q_due[1] & cfl[1]) | (pr[1] & q_due[2] & cfl[2])
                     | (pr[2] & q_due[3] & cfl[3]);             // a second edge on an output: waits

        // the timed outputs' edges: all pops touching one share its delay; the last sets the level
        ar_v = 2'd0;  ar_val = 2'd0;  ar_d0 = 8'd0;  ar_d1 = 8'd0;
        for (i = 0; i < 4; i = i + 1) begin
            if (pr[i] & tch0[i]) begin ar_v[0] = 1'b1; ar_d0 = ar_d0 | q_t[i][7:0]; ar_val[0] = q_v[i][otimed[3:0]]; end
            if (pr[i] & tch1[i]) begin ar_v[1] = 1'b1; ar_d1 = ar_d1 | q_t[i][7:0]; ar_val[1] = q_v[i][otimed[11:8]]; end
        end

        // the latch writes, in program order: at the next edge, or the edge after (T[7:0] != 0)
        {pp_om, pp_ov, pp_dm, pp_dv, pn_om, pn_ov, pn_dm, pn_dv} = 128'd0;
        q_pm = 16'd0;
        if (lp) begin
            if (q_l[0]) begin pp_dm = q_m[0]; pp_dv = q_v[0]; end
            else        begin pp_om = q_m[0]; pp_ov = q_v[0]; end
        end
        for (i = 0; i < 4; i = i + 1) begin
            q_pm = q_m[i] & ~(q_l[i] ? 16'd0 : tp0 | tp1);
            if (pr[i]) begin
                if (q_t[i][7:0] == 8'd0) begin
                    if (q_l[i]) begin pp_dm = pp_dm | q_pm; pp_dv = (pp_dv & ~q_pm) | (q_v[i] & q_pm); end
                    else        begin pp_om = pp_om | q_pm; pp_ov = (pp_ov & ~q_pm) | (q_v[i] & q_pm); end
                end else begin
                    if (q_l[i]) begin pn_dm = pn_dm | q_pm; pn_dv = (pn_dv & ~q_pm) | (q_v[i] & q_pm); end
                    else        begin pn_om = pn_om | q_pm; pn_ov = (pn_ov & ~q_pm) | (q_v[i] & q_pm); end
                end
            end
        end
    end
    wire [2:0] q_left = q_n - npop;
    // what the instruction sees, from the head alone: entries left (untimed writes wait), full
    wire        q_busy = q_n != 3'd0;
    wire        q_full = q_n == 3'd4 & ~h_late & ~q_due[0];

    // ================================================================== PAU
    wire        p_ctl_we, p_tx_push, p_rx_take, p_crc_reset, p_append, p_abort, p_feed;
    wire        p_feed_bit;
    wire       pau_tx, pau_rx;
    wire [12:0] pau_status;           // PAU state at the clock start, as the instruction sees it
    wire [4:0]  tx_len, rx_len;
    wire        crc_busy;
    wire [15:0] rx_bits;
    wire [31:0] crc;
    wire        pau_late;
    wire        uses_a, uses_b;       // the PAU takes channel A / B's events next clock

    // ================================================================== conditions
    wire [15:0] sm_status = {2'd0, passed_e, overrun, late, ev_chan, ev_level, gpio_in != prev_gpio,
                             rx_fifo_full, tx_fifo_empty, isr_cnt >= push_at, osr_cnt >= pull_at,
                             tmo_flag, x == y, y == 16'd0, x == 16'd0};
    wire [15:0] status_w  = {pau_status[7:0], sm_status[7:0]};
    wire [127:0] sig      = {3'd0, pau_status, sm_status, y, x, peer_irq, peer_irq, irq, irq, 32'd0};
    wire [3:0] cond_seen;
    genvar k;
    generate
        for (k = 0; k < 4; k = k + 1) begin : g_cond
            wire [3:0] pin = cond[8*k +: 4] + (cond[8*k + 4] ? in_base : 4'd0);
            wire       val = cond[8*k + 6:8*k + 5] == 2'd0 ? gpio_in[pin] : sig[cond[8*k +: 7]];
            assign cond_seen[k] = val ^ cond[8*k + 7];
        end
    endgenerate

    // ================================================================== operands
    function [15:0] rev16;
        input [15:0] v;
        integer j;
        for (j = 0; j < 16; j = j + 1) rev16[j] = v[15 - j];
    endfunction

    // IN / ALU source. Every value it reads is an argument (Icarus re-evaluates a function call
    // only when its arguments change).
    function [15:0] operand;
        input [2:0]  code;
        input [15:0] v_pins, v_dirs, v_x, v_y, v_isr, v_osr, v_status;
        case (code)
            R_PINS:    operand = v_pins;
            R_PINDIRS: operand = v_dirs;
            R_X:       operand = v_x;
            R_Y:       operand = v_y;
            R_ISR:     operand = v_isr;
            R_OSR:     operand = v_osr;
            R_SPECIAL: operand = v_status;
            default:   operand = 16'd0;
        endcase
    endfunction

    wire [15:0] gpio_sh = shr16_4(gpio_in, in_base);         // register-only
    wire        in_pau  = f_hi == R_PINS & pau_rx;
    wire [15:0] in_raw  = in_pau ? rx_bits
                        : f_hi == R_PINS    ? gpio_sh
                        : f_hi == R_PINDIRS ? 16'd0
                        : operand(f_hi, gpio_in, latch_dir, x, y, isr, osr, status_w);
    wire [15:0] in_v    = in_raw & m_n;
    wire [15:0] isr_sh  = shr16_4(in_shr ? isr : rev16(isr), instr[3:0]);
    wire [15:0] isr_sft = n_is_16 ? 16'd0 : (in_shr ? isr_sh : rev16(isr_sh));
    wire [15:0] in_shl  = shl16_4(in_v, n_rem);
    wire [15:0] isr_in  = isr_sft | (in_shr ? in_shl : (in_pau ? rev16(in_shl) : in_v));
    wire [5:0]  isr_sum = isr_cnt + n;
    wire [4:0]  isr_cnt_in = isr_sum > 6'd16 ? 5'd16 : isr_sum[4:0];

    // One rotl16 produces both out_v (low n bits) and osr_out (remaining bits) for both shift dirs
    wire [15:0] osr_rot = rotl16(out_shr ? rev16(osr) : osr, instr[3:0]);
    wire [15:0] out_v   = (out_shr ? osr : osr_rot) & m_n;
    wire [15:0] osr_out = out_shr ? rev16(osr_rot & ~m_n) : (osr_rot & ~m_n);
    wire [5:0]  osr_sum = osr_cnt + n;
    wire [4:0]  osr_cnt_out = osr_sum > 6'd16 ? 5'd16 : osr_sum[4:0];
    wire [15:0] tx_bits = (out_shr ? osr : rev16(osr)) & m_n;

    // OUT pin value aligned to out_base: single rotate by out_base + (out_shr ? 0 : n mod 16)
    // matches (out_v << out_base) on every bit inside out_m.
    wire [3:0]  out_pin_sh = out_shr ? out_base : (out_base + instr[3:0]);
    wire [15:0] out_pin_v  = rotl16(osr, out_pin_sh);
    wire [15:0] set_pin_v  = shl16_8(imm, set_base);

    // Register-only threshold precomputes for autopush, autopull and PAU queue room checks
    wire        isr_ge_push   = isr_cnt >= push_at;
    wire [4:0]  need_push     = push_at - isr_cnt;
    wire        isr_will_push = isr_ge_push | n_is_16 | (~need_push[4] & (instr[3:0] >= need_push[3:0]));
    wire        osr_ge_pull   = osr_cnt >= pull_at;
    wire [4:0]  need_pull     = pull_at - osr_cnt;
    wire        osr_will_pull = osr_ge_pull | n_is_16 | (~need_pull[4] & (instr[3:0] >= need_pull[3:0]));
    wire [4:0]  tx_room       = 5'd16 - tx_len;
    wire        tx_no_room    = ~tx_room[4] & (n_is_16 | (tx_room[3:0] < instr[3:0]));
    wire        rx_short      = ~rx_len[4]  & (n_is_16 | (rx_len[3:0]  < instr[3:0]));

    reg  [15:0] alu_d, alu_r;
    wire [15:0] alu_s = operand(alu_src, gpio_in, latch_dir, x, y, isr, osr, status_w);
    always @(*) begin
        case (f_hi)
            R_PINS:    alu_d = latch_out;
            R_PINDIRS: alu_d = latch_dir;
            R_X:       alu_d = x;
            R_Y:       alu_d = y;
            R_ISR:     alu_d = isr;
            R_OSR:     alu_d = osr;
            default:   alu_d = 16'd0;
        endcase
    end
    wire [15:0] alu_b      = alu_s ^ {16{alu_op[0]}};
    wire [15:0] alu_addsub = alu_d + alu_b + {15'd0, alu_op[0]};
    always @(*) begin
        case (alu_op)
            3'd0:    alu_r = alu_s;
            3'd1:    alu_r = rev16(alu_s);
            3'd2:    alu_r = alu_d & alu_s;
            3'd3:    alu_r = alu_d | alu_s;
            3'd4:    alu_r = alu_d ^ alu_s;
            3'd5:    alu_r = ~(alu_d ^ alu_s);
            default: alu_r = alu_addsub;
        endcase
    end

    // pin groups from a base stop at pin 15 (ISA.md, Multiple state machines)
    wire [15:0] out_m  = shl16_4(m_n, out_base);
    wire [6:0]  set_m_lo = set_count == 3'd0 ? 7'h00 : set_count == 3'd1 ? 7'h01
                         : set_count == 3'd2 ? 7'h03 : set_count == 3'd3 ? 7'h07
                         : set_count == 3'd4 ? 7'h0F : set_count == 3'd5 ? 7'h1F
                         : set_count == 3'd6 ? 7'h3F : 7'h7F;
    wire [15:0] set_m  = shl16_8({1'b0, set_m_lo}, set_base);
    wire [15:0] set_mp = set_m & pin_mask;
    wire [15:0] out_mp = out_m & pin_mask;

    wire [3:0]  feed_r   = (stalled & ~retry) ? cnt[3:0] : instr[3:0];   // 0: 16
    wire [3:0]  feed_idx = in_shr ? 4'd0 - feed_r : feed_r - 4'd1;

    wire        ph_stall = run & stalled & ~retry;
    wire        ph_exec  = run & (~stalled | retry);

    // WAIT event: `after t` drops each watched channel's head if its instant is at or before T,
    // and in a clock that drops one no event is taken. Comparisons are computed from registers
    // alone and selected by the instruction late.
    wire [1:0]  w_ch    = instr[9:8];
    wire        w_aft   = instr[7];
    /* verilator lint_off UNUSEDSIGNAL */
    wire [31:0] dt_a    = t_cur - ea_t[0];            // T at or after A's head: bit 31 clear
    wire [31:0] dt_b    = t_cur - eb_t[0];            // T at or after B's head: bit 31 clear
    /* verilator lint_on UNUSEDSIGNAL */
    wire        has_a   = ea_n != 3'd0;
    wire        has_b   = eb_n != 3'd0;
    wire        st_a    = has_a & ~dt_a[31];          // A's head is at or before T
    wire        st_b    = has_b & ~dt_b[31];          // B's head is at or before T
    wire [31:0] d_ab    = ea_t[0] - eb_t[0];
    wire        b_bef   = ~d_ab[31] & (d_ab != 32'd0); // B's head strictly before A's
    wire        b_wins  = (~has_a | b_bef) & has_b;
    wire        drop_a  = w_aft & w_ch != 2'd1 & st_a;
    wire        drop_b  = w_aft & w_ch != 2'd0 & st_b;
    wire        w_drop  = drop_a | drop_b;
    wire        sel_b   = (w_ch == 2'd1 & has_b) | (w_ch == 2'd2 & b_wins);
    wire        take_b  = ~w_drop & sel_b;
    wire        take_a  = ~w_drop & ~sel_b & w_ch != 2'd1 & has_a;

    // ================================================================== direct decoded controls
    // Decoded per-path so pin writes, timed-write queue, T update, FIFO handshakes and PAU
    // actions do not serialize through one shared retry_d / case funnel.
    wire        out_pin_op    = ph_exec & v_out & (f_hi[2:1] == 2'd0) & ~(f_hi == R_PINS & pau_tx);
    wire        out_pin_ok    = out_pin_op & ~(f_auto & osr_ge_pull) & ~(at_t ? q_full : q_busy);
    wire        set_pin_op    = ph_exec & set_at & (instr[10:9] == 2'd0);
    wire        set_pin_ok    = set_pin_op & ~(at_t ? q_full : q_busy);
    wire        alu_pin_op    = ph_exec & (op == OP_ALU) & v_alu & (f_hi[2:1] == 2'd0);
    wire        alu_pin_ok    = alu_pin_op & ~q_busy;

    // Timed-write queue append (only OP_OUT @t or OP_SET @t; op[2] distinguishes SET from OUT)
    wire        tw_ok         = (out_pin_ok | set_pin_ok) & at_t;
    wire        qw            = tw_ok & (on_time | q_busy);
    wire        qw_f          = qw & ~on_time;
    wire        qw_l          = op[2] ? instr[8] : instr[5];
    wire [15:0] qw_m          = op[2] ? set_mp : out_mp;
    wire [15:0] qw_v          = (op[2] ? set_pin_v : out_pin_v) & qw_m;

    // Immediate (next-edge) instruction pin writes
    wire        imm_go        = ~q_busy & (~at_t | ~on_time);
    wire        out_imm       = out_pin_ok & imm_go;
    wire        set_imm       = set_pin_ok & imm_go;
    wire        alu_imm       = alu_pin_ok;
    wire [15:0] imm_m         = alu_imm ? pin_mask : set_imm ? set_mp : out_imm ? out_mp : 16'd0;
    wire [15:0] imm_v         = ~op[2] ? out_pin_v : op[1] ? set_pin_v : alu_r;
    wire        imm_is_d      = (op == OP_SET) ? instr[8] : instr[5];
    wire [15:0] wo_m          = imm_is_d ? 16'd0 : imm_m;
    wire [15:0] wd_m          = imm_is_d ? imm_m : 16'd0;

    // T update enable
    wire        t_we_time     = v_time
                              & (~instr[12] | (~instr[11] & ~instr[10] & (passed_e | cand_af)));
    wire        t_we_in       = v_in  & ~in_pau & at_t & plus
                              & ~smp_wait & ~(f_auto & isr_will_push & rx_full);
    wire        t_we_out      = v_out & at_t & plus & ~(f_hi == R_PINS & pau_tx)
                              & ~(f_auto & osr_ge_pull) & ~q_full;
    wire        t_we_set      = (op == OP_SET) & at_t & plus
                              & ((instr[10:8] == 3'd4) | ((instr[10:9] == 2'd0) & ~q_full));
    wire        t_we          = ph_exec & (t_we_time | t_we_in | t_we_out | t_we_set);
    wire [31:0] t_d2          = t_we ? t_sum : t_cur;

    // PAU commands
    assign      p_ctl_we      = ph_exec & set_at & (instr[10:8] == 3'd4);
    assign      p_abort       = ph_exec & is_pau & (instr[5:4] == 2'd2);
    assign      p_crc_reset   = ph_exec & is_pau & (instr[5:4] == 2'd0) & ~crc_busy;
    assign      p_append      = ph_exec & is_pau & (instr[5:4] == 2'd1) & ~crc_busy & (tx_len == 5'd0);
    assign      p_feed        = (ph_stall & is_feed) | (ph_exec & is_feed & ~crc_busy);
    assign      p_tx_push     = ph_exec & v_out & (f_hi == R_PINS) & pau_tx
                              & ~(f_auto & osr_ge_pull) & ~tx_no_room;
    assign      p_rx_take     = ph_exec & v_in & in_pau & ~rx_short;
    assign      p_feed_bit    = isr[feed_idx];

    // FIFO handshakes
    wire        out_stall_any = (f_hi == R_PINS & pau_tx) ? tx_no_room
                              : ((f_hi[2:1] == 2'd0) & (at_t ? q_full : q_busy));
    wire        stall_push    = ph_stall & ~w_event & ~w_cond & ~(is_fifo & instr[5])
                              & ~is_irq & ~is_feed;
    wire        tx_can_pop    = run & ~tx_empty;
    wire        pull_hi       = (instr[15:12] == 4'b1100) & (instr[11:8] == 4'b0000);
    wire        pull_lo       = (instr[7:5] == 3'b011) & (instr[2:0] == 3'b000);
    wire        pull_pop      = pull_hi & pull_lo & ((stalled & ~retry) | ~instr[3] | osr_ge_pull);
    wire        out_pop       = (~stalled | retry) & v_out & f_auto
                              & (osr_ge_pull | (~out_stall_any & osr_will_pull));
    assign      tx_pop        = tx_can_pop & (pull_pop | out_pop);
    wire        push_exec     = ph_exec & is_fifo & ~instr[5] & (~instr[3] | isr_ge_push);
    wire        in_push_exec  = ph_exec & v_in & ~(in_pau ? rx_short : (at_t & smp_wait))
                              & f_auto & isr_will_push;
    assign      rx_push       = ~rx_full & (stall_push | push_exec | in_push_exec);
    assign      rx_data       = (ph_exec & (op == OP_IN)) ? isr_in : isr;

    wire        flush_q       = ph_exec & is_fl & instr[0];

    // ================================================================== next state
    reg  [7:0]  pc_d;
    reg  [15:0] x_d, y_d, isr_d, osr_d;
    reg  [4:0]  isr_cnt_d, osr_cnt_d, cnt_d;
    reg         stalled_d, retry_d, tmo_flag_d, done;
    reg  [7:0]  irq_d, done_pc;
    reg  [31:0] cond_d, e_d;
    reg  [15:0] s_d;
    reg         late_d, ev_level_d, ev_chan_d;
    reg  [31:0] half_d;

    wire        irq_sel  = instr[3] ? peer_irq[instr[2:0]] : irq[instr[2:0]];
    // wait cond until t clears tmo_flag before testing the condition (emu.py _wait): if the slot
    // itself reads sm_status[3] (tmo_flag, 0x63), its pre-polarity bit is 0.
    wire [7:0]  w_cond_b = cond[8*instr[1:0] +: 8];
    wire        w_cval   = (instr[12] & (w_cond_b[6:0] == 7'h63)) ? w_cond_b[7] : cond_seen[instr[1:0]];
    wire        w_met    = w_cval == instr[7];
    wire        untimed_busy = q_busy;

    assign peer_idx = instr[2:0];
    assign peer_val = ~instr[5];

    always @(*) begin
        pc_d = pc;  x_d = x;  y_d = y;  isr_d = isr;  osr_d = osr;
        isr_cnt_d = isr_cnt;  osr_cnt_d = osr_cnt;  cnt_d = cnt;
        stalled_d = stalled;  retry_d = 1'b0;  tmo_flag_d = tmo_flag;
        irq_d = irq;  cond_d = cond;
        e_d = e_cur;  s_d = step_s;  half_d = half;
        late_d = late | pl_late | (tw_ok & ~on_time) | (p_ctl_we & pau_late);
        ev_level_d = ev_level;  ev_chan_d = ev_chan;
        peer_we = 1'b0;
        done = 1'b0;
        done_pc = pc_next;

        if (ph_stall) begin
            if (w_event) begin
                if (take_a | take_b) begin
                    e_d = sel_b ? eb_t[0] : ea_t[0];
                    ev_level_d = sel_b ? eb_l[0] : ea_l[0];
                    ev_chan_d = sel_b;
                    done = 1'b1;
                end else if (instr[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                    done = 1'b1;
                end
            end else if (w_cond) begin
                if (w_met)
                    done = 1'b1;
                else if (instr[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                    done = 1'b1;
                end
            end else if (is_fifo & instr[5]) begin              // PULL
                if (~tx_empty) begin
                    osr_d = tx_data;
                    osr_cnt_d = 5'd0;
                    done = 1'b1;
                end
            end else if (is_irq) begin
                done = ~irq_sel;
            end else if (is_feed) begin
                cnt_d = cnt - 5'd1;
                done = cnt == 5'd1;
            end else if (~rx_full) begin                        // PUSH, IN autopush
                isr_d = 16'd0;
                isr_cnt_d = 5'd0;
                done = 1'b1;
            end

        end else if (ph_exec) begin
            stalled_d = 1'b0;
            done = 1'b1;
            case (op)
            OP_JMP: if (v_jmp) case (instr[12:10])
                3'd0: done_pc = target;
                3'd2: begin
                    if (x != 16'd0) done_pc = target;
                    x_d = x - 16'd1;
                end
                3'd3: begin
                    if (y != 16'd0) done_pc = target;
                    y_d = y - 16'd1;
                end
                default: if (cond_seen[instr[11:10]]) done_pc = target;
            endcase

            OP_TIME: if (v_time) case (instr[12:10])
                3'd5: half_d = {1'b0, delta};
                3'd6: if (instr[3]) y_d = meas; else x_d = meas;
                3'd7: s_d = sh_in;
                default: ;
            endcase

            OP_IN: if (v_in) begin
                if (in_pau & rx_short) begin
                    retry_d = 1'b1;
                end else if (~in_pau & at_t & (smp_wait
                             | (f_auto & isr_will_push & rx_full))) begin
                    retry_d = 1'b1;                             // the sample is not through yet
                end else begin
                    if (~in_pau & at_t)
                        late_d = late_d | smp_late;
                    isr_d = isr_in;
                    isr_cnt_d = isr_cnt_in;
                    if (f_auto & isr_will_push) begin
                        if (~rx_full) begin
                            isr_d = 16'd0;
                            isr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;                   // PUSH stall
                            done = 1'b0;
                        end
                    end
                end
            end

            OP_OUT: if (v_out) begin
                if (f_auto & osr_ge_pull) begin                 // autopull, then issue again
                    if (~tx_empty) begin
                        osr_d = tx_data;
                        osr_cnt_d = 5'd0;
                    end
                    retry_d = 1'b1;
                end else if (out_stall_any) begin
                    retry_d = 1'b1;
                end else begin
                    osr_d = osr_out;
                    osr_cnt_d = osr_cnt_out;
                    if (f_auto & osr_will_pull & ~tx_empty) begin
                        osr_d = tx_data;
                        osr_cnt_d = 5'd0;
                    end
                    case (f_hi)
                        R_X:       x_d = out_v;
                        R_Y:       y_d = out_v;
                        R_ISR:     begin isr_d = out_v; isr_cnt_d = n; end
                        R_SPECIAL: done_pc = out_v[7:0];
                        default:   ;
                    endcase
                end
            end

            OP_ALU: if (v_alu) begin
                if ((f_hi == R_PINS | f_hi == R_PINDIRS) & untimed_busy)
                    retry_d = 1'b1;
                else case (f_hi)
                    R_X:       x_d = alu_r;
                    R_Y:       y_d = alu_r;
                    R_ISR:     begin isr_d = alu_r; isr_cnt_d = 5'd0; end
                    R_OSR:     begin osr_d = alu_r; osr_cnt_d = 5'd0; end
                    R_SPECIAL: cond_d[8*alu_r[9:8] +: 8] = alu_r[7:0];
                    default:   ;
                endcase
            end

            OP_WAIT: if (w_until) begin
                if (~passed_e) retry_d = 1'b1;
            end else if (w_event) begin
                if (instr[12]) tmo_flag_d = 1'b0;
                if (take_a | take_b) begin
                    e_d = sel_b ? eb_t[0] : ea_t[0];
                    ev_level_d = sel_b ? eb_l[0] : ea_l[0];
                    ev_chan_d = sel_b;
                end else if (instr[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                end else begin
                    stalled_d = 1'b1;
                    done = 1'b0;
                end
            end else if (w_cond) begin
                if (instr[12]) tmo_flag_d = 1'b0;
                if (w_met) ;
                else if (instr[12] & passed_e) tmo_flag_d = 1'b1;
                else begin
                    stalled_d = 1'b1;
                    done = 1'b0;
                end
            end

            default: begin                                      // OP_CTRL, OP_SET
                if (is_irq) begin
                    if (instr[3])
                        peer_we = 1'b1;
                    else
                        irq_d[instr[2:0]] = ~instr[5];
                    if (instr[4] & ~instr[5]) begin
                        stalled_d = 1'b1;
                        done = 1'b0;
                    end
                end else if (is_fifo) begin
                    if (instr[5]) begin                         // PULL
                        if (instr[3] & ~osr_ge_pull) begin
                        end else if (~tx_empty) begin
                            osr_d = tx_data;
                            osr_cnt_d = 5'd0;
                        end else if (~instr[4]) begin
                            osr_d = x;
                            osr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;
                            done = 1'b0;
                        end
                    end else begin                              // PUSH
                        if (instr[3] & ~isr_ge_push) begin
                        end else if (~rx_full | ~instr[4]) begin
                            isr_d = 16'd0;
                            isr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;
                            done = 1'b0;
                        end
                    end
                end else if (is_pau) begin
                    case (instr[5:4])
                        2'd0: if (crc_busy) retry_d = 1'b1;
                        2'd1: if (crc_busy | (tx_len != 5'd0)) retry_d = 1'b1;
                        2'd2: ;
                        default: if (crc_busy) retry_d = 1'b1; else begin   // CRC feed, a bit a clock
                            if (n != 5'd1) begin
                                cnt_d = n - 5'd1;
                                stalled_d = 1'b1;
                                done = 1'b0;
                            end
                        end
                    endcase
                end else if (op == OP_SET & set_ok) begin
                    case (instr[10:8])
                        3'd0: if (at_t ? q_full : untimed_busy) retry_d = 1'b1;
                        3'd1: if (at_t ? q_full : untimed_busy) retry_d = 1'b1;
                        3'd2: x_d = {8'd0, imm};
                        3'd3: y_d = {8'd0, imm};
                        default: ;
                    endcase
                end
            end
            endcase

            if (retry_d) begin
                stalled_d = 1'b1;
                done = 1'b0;
            end
        end

        if (done) begin
            stalled_d = 1'b0;
            pc_d = done_pc;
        end
    end

    // the SM's writes at the next edge: deferred, then the queue's, then the instruction's
    wire [15:0] om1 = nx_om | pp_om;
    wire [15:0] ov1 = (nx_ov & ~pp_om) | pp_ov;
    wire [15:0] dm1 = nx_dm | pp_dm;
    wire [15:0] dv1 = (nx_dv & ~pp_dm) | pp_dv;
    assign out_we  = run ? om1 | wo_m : 16'd0;
    assign out_val = (ov1 & ~wo_m) | (imm_v & wo_m);
    assign dir_we  = run ? dm1 | wd_m : 16'd0;
    assign dir_val = (dv1 & ~wd_m) | (imm_v & wd_m);
    always @(*) begin
        te_we  = run ? ar_v : 2'd0;
        te_val = ar_val;
        te_d   = {ar_d1, ar_d0};
    end

    // the PAU drives pin out_base, and out_base + 1 with PIN2
    wire [1:0]  pd_on;
    wire [1:0]  pau_pin_en = {pin_mask[out_base + 4'd1], pin_mask[out_base]};
    assign pau_on  = pd_on & pau_pin_en;
    assign pau_pin = out_base;

    // events due next clock, as channel A / B deliver them (emu.py deliver_event)
    wire [31:0] ev_t0 = ev_t[31:0],   ev_t1 = ev_t[63:32];
    wire [31:0] ev_t2 = ev_t[95:64],  ev_t3 = ev_t[127:96];
    reg  [3:0]  pev_v, pev_l;           // this clock's deliveries, for the PAU
    reg         pev_a_lvl;              // channel A level before this clock's deliveries
    reg  [31:0] pev_t [0:3];

    pau u_pau (
        .clk        (clk),
        .rst_n      (rst_n),
        .reset      (reset),
        .run        (run),
        .now        (now),
        .code       (p_code),
        .mode       (p_mode),
        .run_len    (p_run),
        .crc_cfg    (crc_cfg),
        .crc_poly   (crc_poly),
        .crc_res    (crc_res),
        .half       (half),
        .in_base    (in_base),
        .out_base   (out_base),
        .gpio_in    (gpio_in),
        .timed      (tp0 | tp1),
        .pin_en     (pau_pin_en),
        .t_cur      (t_cur),
        .on_time    (on_time),
        .ctl_we     (p_ctl_we),
        .ctl_val    (imm),
        .ctl_at_t   (at_t),
        .pin_now    (latch_out[out_base]),
        .tx_push    (p_tx_push),
        .tx_n       (n),
        .tx_bits    (tx_bits),
        .rx_take    (p_rx_take),
        .rx_n       (n),
        .crc_reset  (p_crc_reset),
        .crc_append (p_append),
        .tx_abort   (p_abort),
        .feed       (p_feed),
        .feed_bit   (p_feed_bit),
        .ev_v       (pev_v),
        .ev_l       (pev_l),
        .ch_a_lvl   (pev_a_lvl),
        .ev_t0      (pev_t[0]),
        .ev_t1      (pev_t[1]),
        .ev_t2      (pev_t[2]),
        .ev_t3      (pev_t[3]),
        .tx_on      (pau_tx),
        .rx_on      (pau_rx),
        .uses_a     (uses_a),
        .uses_b     (uses_b),
        .late       (pau_late),
        .status     (pau_status),
        .tx_len   (tx_len),
        .rx_len   (rx_len),
        .crc_busy   (crc_busy),
        .rx_bits  (rx_bits),
        .pin_on     (pd_on),
        .pin_val    (pau_val),
        .pin_d      (pau_d),
        .pin_hit    (pau_hit),
        .crc        (crc)
    );

    // ================================================================== host registers
    wire stopped = ~en;
    wire hw = h_we;

    always @(*) begin
        case (h_addr)
            6'h01: h_rdata = {wrap_top, wrap_bot};
            6'h03: h_rdata = {1'b0, set_count, set_base, out_base, in_base};
            6'h04: h_rdata = pin_mask;
            6'h05: h_rdata = {pull_thr, push_thr, 6'd0, out_shr, in_shr};
            6'h08: h_rdata = cond_cfg[15:0];
            6'h09: h_rdata = cond_cfg[31:16];
            6'h0A: h_rdata = {4'd0, p_mode};
            6'h0B: h_rdata = {9'd0, crc_cfg};
            6'h0C: h_rdata = crc_poly[15:0];
            6'h0D: h_rdata = crc_poly[31:16];
            6'h0E: h_rdata = crc_res[15:0];
            6'h0F: h_rdata = crc_res[31:16];
            6'h10: h_rdata = {8'd0, irq};
            6'h11: h_rdata = {8'd0, pc};
            6'h12: h_rdata = x;
            6'h13: h_rdata = y;
            6'h14: h_rdata = isr;
            6'h15: h_rdata = osr;
            6'h16: h_rdata = {3'd0, osr_cnt, 3'd0, isr_cnt};
            6'h17: h_rdata = cond[15:0];
            6'h18: h_rdata = cond[31:16];
            6'h19: h_rdata = crc[15:0];
            6'h1A: h_rdata = crc[31:16];
            6'h1B: h_rdata = status_w;
            6'h1D: h_rdata = {6'd0, irq_mask};
            6'h30: h_rdata = p_code;
            6'h31: h_rdata = {14'd0, p_run};
            6'h32: h_rdata = {11'd0, fifo_split};
            6'h33: h_rdata = {12'd0, unit};
            6'h34: h_rdata = {3'd0, tpins};
            6'h35: h_rdata = {3'd0, otimed};
            6'h36: h_rdata = half[15:0];
            6'h37: h_rdata = half[31:16];
            6'h38: h_rdata = t_cur[15:0];
            6'h39: h_rdata = t_cur[31:16];
            6'h3A: h_rdata = e_cur[15:0];
            6'h3B: h_rdata = e_cur[31:16];
            default: h_rdata = 16'd0;
        endcase
    end

    // ================================================================== registers
    // IRQ flags at the clock end: this SM's write, the peer's, then the host's (clear, set)
    wire [7:0] irq_run  = run ? irq_d : irq;
    wire [7:0] irq_peer = in_we ? (irq_run & ~(8'd1 << in_idx)) | ({7'd0, in_val} << in_idx) : irq_run;
    wire [7:0] irq_host = (hw & h_addr == 6'h10) ? (irq_peer & ~h_wdata[7:0]) | h_wdata[15:8] : irq_peer;
    wire [4:0] hcnt_i = h_wdata[4:0] > 5'd16 ? 5'd16 : h_wdata[4:0];
    wire [4:0] hcnt_o = h_wdata[12:8] > 5'd16 ? 5'd16 : h_wdata[12:8];

    assign imem_addr = (!rst_n | reset) ? 8'd0 : (hw & stopped & h_addr == 6'h11) ? h_wdata[7:0]
                     : run ? pc_d : pc;

    // the timed-write queue after this clock: pops, FLUSH, then the instruction's entry
    wire [2:0] q_keep = flush_q ? 3'd0 : q_left;
    wire [1:0] q_nh   = run ? npop[1:0] : 2'd0;                 // the next head, if it is kept
    /* verilator lint_off UNUSEDSIGNAL */
    wire [23:0] q_nd  = now_n - q_t[q_nh][31:8];                // its clock at or before now + 1
    /* verilator lint_on UNUSEDSIGNAL */
    wire       h_late_n = (q_keep != 3'd0 | ~run) ? q_f[q_nh] | ~q_nd[23] : qw_f;
    wire [1:0] q_last = q_n[1:0] - 2'd1;
    wire [23:0] q_tail = q_t[q_last][31:8];        // the last entry's clock (kept when q_keep != 0)

    // the event queues after this clock: decode ea_n/eb_n once to one-hot (ea_bp == k is
    // en_a[k+1], ea_bn+1 == k is en_a[k-1]) and let the decoded instruction select late.
    wire        a_pop  = ~reset & run & w_event & (drop_a | take_a);
    wire        b_pop  = ~reset & run & w_event & (drop_b | take_b);
    wire        a_clr  = ~reset & ph_exec & is_fl & instr[1];
    wire        b_clr  = ~reset & ph_exec & is_fl & instr[2];
    wire        a_en   = rcv & ~uses_a;
    wire        b_en   = rcv & ~uses_b;
    wire [2:0]  ea_bn  = reset ? 3'd0 : ea_n;
    wire [2:0]  eb_bn  = reset ? 3'd0 : eb_n;
    wire [4:0]  en_a   = {ea_bn == 3'd4, ea_bn == 3'd3, ea_bn == 3'd2, ea_bn == 3'd1, ea_bn == 3'd0};
    wire [4:0]  en_b   = {eb_bn == 3'd4, eb_bn == 3'd3, eb_bn == 3'd2, eb_bn == 3'd1, eb_bn == 3'd0};
    wire [3:0]  en_am1 = {en_a[2:0], 1'b0};
    wire [3:0]  en_bm1 = {en_b[2:0], 1'b0};
    wire [3:0]  en_ap0 = {en_a[3:1], 1'b0};
    wire [3:0]  en_bp0 = {en_b[3:1], 1'b0};
    wire [3:0]  a_w0, a_w1, b_w0, b_w1;
    generate
        for (k = 0; k < 4; k = k + 1) begin : g_evw
            wire a0_n = ev_v[0] & en_a[k];
            wire a0_p = ev_v[0] & en_a[k + 1];
            wire a0_c = ev_v[0] & (k == 0);
            wire a1_n = ev_v[1] & (ev_v[0] ? en_am1[k] : en_a[k]);
            wire a1_p = ev_v[1] & (ev_v[0] ? en_ap0[k] : en_a[k + 1]);
            wire a1_c = ev_v[1] & (ev_v[0] ? (k == 1) : (k == 0));
            assign a_w0[k] = a_en & (a_pop ? a0_p : a_clr ? a0_c : a0_n);
            assign a_w1[k] = a_en & (a_pop ? a1_p : a_clr ? a1_c : a1_n);

            wire b0_n = ev_v[2] & en_b[k];
            wire b0_p = ev_v[2] & en_b[k + 1];
            wire b0_c = ev_v[2] & (k == 0);
            wire b1_n = ev_v[3] & (ev_v[2] ? en_bm1[k] : en_b[k]);
            wire b1_p = ev_v[3] & (ev_v[2] ? en_bp0[k] : en_b[k + 1]);
            wire b1_c = ev_v[3] & (ev_v[2] ? (k == 1) : (k == 0));
            assign b_w0[k] = b_en & (b_pop ? b0_p : b_clr ? b0_c : b0_n);
            assign b_w1[k] = b_en & (b_pop ? b1_p : b_clr ? b1_c : b1_n);
        end
    endgenerate
    wire [2:0] a_base = a_clr ? 3'd0 : a_pop ? (ea_n - 3'd1) : ea_bn;
    wire [2:0] b_base = b_clr ? 3'd0 : b_pop ? (eb_n - 3'd1) : eb_bn;
    wire       a_in0  = a_en & ev_v[0], a_in1 = a_en & ev_v[1];
    wire       b_in0  = b_en & ev_v[2], b_in1 = b_en & ev_v[3];
    wire [2:0] a_n1   = a_base + {2'd0, a_in0 & a_base != 3'd4};
    wire [2:0] a_n2   = a_n1 + {2'd0, a_in1 & a_n1 != 3'd4};
    wire [2:0] b_n1   = b_base + {2'd0, b_in0 & b_base != 3'd4};
    wire [2:0] b_n2   = b_n1 + {2'd0, b_in1 & b_n1 != 3'd4};
    wire       ovr    = (a_in0 & a_base == 3'd4) | (a_in1 & a_n1 == 3'd4)
                      | (b_in0 & b_base == 3'd4) | (b_in1 & b_n1 == 3'd4);

    integer j;
    always @(posedge clk) begin
        if (!rst_n) begin
            wrap_bot <= 8'd0;   wrap_top <= 8'd255;
            in_base <= 4'd0;    out_base <= 4'd0; set_base <= 4'd0;  set_count <= 3'd5;
            pin_mask <= 16'hFFFF;
            in_shr <= 1'b1;     out_shr <= 1'b1;  push_thr <= 4'd0;  pull_thr <= 4'd0;
            cond_cfg <= 32'hE400_6160;
            p_mode <= 12'd0;    p_code <= 16'h00FA;   p_run <= 2'd0;
            fifo_split <= 5'd0;
            crc_cfg <= 7'd0;  crc_poly <= 32'd0;  crc_res <= 32'd0;
            irq_mask <= 10'h0FF;
            unit <= 4'd0;  tpins <= 13'd0;  otimed <= 13'd0;  half <= 32'd256;
        end else begin
            if (run) half <= half_d;
            if (hw) begin
                case (h_addr)
                    6'h01: {wrap_top, wrap_bot} <= h_wdata;
                    6'h03: {set_count, set_base, out_base, in_base} <= h_wdata[14:0];
                    6'h04: pin_mask <= h_wdata;
                    6'h05: {pull_thr, push_thr, out_shr, in_shr} <= {h_wdata[15:8], h_wdata[1:0]};
                    6'h07: cond_cfg[8*h_wdata[9:8] +: 8] <= h_wdata[7:0];
                    6'h0A: p_mode <= h_wdata[11:0];
                    6'h0B: crc_cfg <= h_wdata[6:0];
                    6'h0C: crc_poly[15:0] <= h_wdata;
                    6'h0D: crc_poly[31:16] <= h_wdata;
                    6'h0E: crc_res[15:0] <= h_wdata;
                    6'h0F: crc_res[31:16] <= h_wdata;
                    6'h1D: irq_mask <= h_wdata[9:0];
                    6'h30: p_code <= h_wdata;
                    6'h31: p_run <= h_wdata[1:0];
                    6'h32: fifo_split <= h_wdata[4:0];
                    6'h33: unit <= h_wdata[3:0];
                    6'h34: tpins <= {h_wdata[12:8], 3'd0, h_wdata[4:0]};
                    6'h35: otimed <= {h_wdata[12:8], 3'd0, h_wdata[4:0]};
                    6'h36: half[15:0] <= h_wdata;
                    6'h37: half[31:16] <= h_wdata;
                    default: ;
                endcase
            end
        end

        if (!rst_n || reset) begin
            pc <= 8'd0;
            x <= 16'd0;          y <= 16'd0;          isr <= 16'd0;        osr <= 16'd0;
            isr_cnt <= 5'd0;     osr_cnt <= 5'd16;
            cnt <= 5'd0;         stalled <= 1'b0;     retry <= 1'b0;
            tmo_flag <= 1'b0;    ev_level <= 1'b0;    ev_chan <= 1'b0;
            irq <= 8'd0;
            t_cur <= 32'd0;      e_cur <= 32'd0;      step_s <= 16'd0;     passed <= 1'b1;
            late <= 1'b0;        overrun <= 1'b0;
            q_n <= 3'd0;
            h_late <= 1'b0;
            {nx_om, nx_ov, nx_dm, nx_dv} <= 64'd0;
            if (!rst_n) begin
                cond <= 32'hE400_6160;
                prev_gpio <= 16'd0;
            end else begin
                cond <= cond_cfg;
                prev_gpio <= gpio_in;
            end
        end else begin
            if (run) begin
                {pc, x, y, isr, osr} <= {pc_d, x_d, y_d, isr_d, osr_d};
                {isr_cnt, osr_cnt, cnt} <= {isr_cnt_d, osr_cnt_d, cnt_d};
                {stalled, retry, tmo_flag} <= {stalled_d, retry_d, tmo_flag_d};
                cond <= cond_d;
                prev_gpio <= gpio_in;
                t_cur <= t_d2;   e_cur <= e_d;   step_s <= s_d;
                passed <= t_we ? 1'b0 : passed_e;
                late <= late_d;
                ev_level <= ev_level_d;   ev_chan <= ev_chan_d;
                {nx_om, nx_ov, nx_dm, nx_dv} <= {pn_om, pn_ov, pn_dm, pn_dv};
                // queue: shift out the pops, keep or flush the rest, append the instruction's
                for (j = 0; j < 4; j = j + 1)
                    if (j + {29'd0, npop} < 4) begin
                        q_t[j] <= q_t[j + {29'd0, npop}];  q_m[j] <= q_m[j + {29'd0, npop}];  q_v[j] <= q_v[j + {29'd0, npop}];
                        q_l[j] <= q_l[j + {29'd0, npop}];  q_f[j] <= q_f[j + {29'd0, npop}];
                        q_c[j] <= q_c[j + {29'd0, npop}];
                    end
                if (qw) begin
                    q_t[q_left[1:0]] <= t_cur;  q_m[q_left[1:0]] <= qw_m;  q_v[q_left[1:0]] <= qw_v;
                    q_l[q_left[1:0]] <= qw_l;   q_f[q_left[1:0]] <= qw_f;
                    q_c[q_left[1:0]] <= q_left != 3'd0 & on_time & t_cur[31:8] == q_tail;
                end
                q_n <= qw ? q_left + 3'd1 : q_keep;
            end
            h_late <= h_late_n;
            overrun <= overrun | ovr;
            irq <= irq_host;
            if (hw & stopped) begin
                case (h_addr)
                    6'h11: pc <= h_wdata[7:0];
                    6'h12: x <= h_wdata;
                    6'h13: y <= h_wdata;
                    6'h14: isr <= h_wdata;
                    6'h15: osr <= h_wdata;
                    6'h16: {osr_cnt, isr_cnt} <= {hcnt_o, hcnt_i};
                    6'h38: begin t_cur[15:0] <= h_wdata;  passed <= 1'b0; end
                    6'h39: begin t_cur[31:16] <= h_wdata; passed <= 1'b0; end
                    default: ;
                endcase
            end
        end

        // event queues (reset clears them before the events due next clock enter)
        if (!rst_n) begin
            ea_n <= 3'd0;  eb_n <= 3'd0;
        end else begin
            for (j = 0; j < 3; j = j + 1) begin
                if (a_w1[j])      begin ea_t[j] <= ev_t1;     ea_l[j] <= ev_l[1];   end
                else if (a_w0[j]) begin ea_t[j] <= ev_t0;     ea_l[j] <= ev_l[0];   end
                else if (a_pop)   begin ea_t[j] <= ea_t[j+1]; ea_l[j] <= ea_l[j+1]; end
                if (b_w1[j])      begin eb_t[j] <= ev_t3;     eb_l[j] <= ev_l[3];   end
                else if (b_w0[j]) begin eb_t[j] <= ev_t2;     eb_l[j] <= ev_l[2];   end
                else if (b_pop)   begin eb_t[j] <= eb_t[j+1]; eb_l[j] <= eb_l[j+1]; end
            end
            if (a_w1[3])      begin ea_t[3] <= ev_t1; ea_l[3] <= ev_l[1]; end
            else if (a_w0[3]) begin ea_t[3] <= ev_t0; ea_l[3] <= ev_l[0]; end
            if (b_w1[3])      begin eb_t[3] <= ev_t3; eb_l[3] <= ev_l[3]; end
            else if (b_w0[3]) begin eb_t[3] <= ev_t2; eb_l[3] <= ev_l[2]; end
            ea_n <= a_n2;  eb_n <= b_n2;
        end

        // the deliveries of next clock, for the PAU (all of them: it tracks channel A's level)
        pev_v <= rcv ? ev_v : 4'd0;
        pev_l <= ev_l;
        pev_a_lvl <= !rst_n ? 1'b0 : ev_a_lvl;
        pev_t[0] <= ev_t0;  pev_t[1] <= ev_t1;  pev_t[2] <= ev_t2;  pev_t[3] <= ev_t3;
    end

`ifdef FORMAL
    // test/formal/sm_pins.sby: a pin outside PIN_MASK is never the SM's. PIN_MASK may change
    // while the SM runs and a write already queued keeps the mask it was issued under, so the
    // pins allowed are every mask in force since the last reset (chip or CTRL.RESET, which
    // empties the queues). Every input is free: any instruction stream, host writes at any
    // time, any events and FIFO states.
    reg        f_init = 1'b1;
    reg [15:0] f_allowed;
    always @(posedge clk) begin
        f_init <= 1'b0;
        if (!rst_n || reset)
            f_allowed <= (hw && h_addr == 6'h04) ? h_wdata : pin_mask;
        else
            f_allowed <= f_allowed | pin_mask | ((hw && h_addr == 6'h04) ? h_wdata : 16'd0);
    end
    always @(*) begin
        if (f_init)
            assume (!rst_n);
        if (!f_init && rst_n) begin
            assert ((out_we & ~(f_allowed | pin_mask)) == 16'd0);
            assert ((dir_we & ~(f_allowed | pin_mask)) == 16'd0);
            if (te_we[0]) assert (f_allowed[otimed[3:0]] | pin_mask[otimed[3:0]]);
            if (te_we[1]) assert (f_allowed[otimed[11:8]] | pin_mask[otimed[11:8]]);
            if (pau_on[0]) assert (pin_mask[out_base]);
            if (pau_on[1]) assert (pin_mask[out_base + 4'd1]);
            // invariants for k-induction: what waits to be written keeps to the same pins
            assert (q_n <= 3'd4);
            if (q_n > 3'd0) assert ((q_m[0] & ~(f_allowed | pin_mask)) == 16'd0);
            if (q_n > 3'd1) assert ((q_m[1] & ~(f_allowed | pin_mask)) == 16'd0);
            if (q_n > 3'd2) assert ((q_m[2] & ~(f_allowed | pin_mask)) == 16'd0);
            if (q_n > 3'd3) assert ((q_m[3] & ~(f_allowed | pin_mask)) == 16'd0);
            assert (((nx_om | nx_dm) & ~(f_allowed | pin_mask)) == 16'd0);
        end
    end
`endif

endmodule

`default_nettype wire
