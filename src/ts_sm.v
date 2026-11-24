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
    output wire [15:0] pau_we,        // pins the PAU drives over the latch after the next edge
    output wire [15:0] pau_val,
    output wire [15:0] pau_d,         // delay of the PAU's change on pin out_base [7:0], out_base + 1 [15:8]
    output wire [3:0]  pau_pin,       // out_base

    input  wire [3:0]  ev_v,          // events due next clock: A0, A1, B0, B1
    input  wire [127:0] ev_t,         // their instants [32 i +: 32]
    input  wire [3:0]  ev_l,          // their levels

    input  wire        tx_empty,      // TX FIFO front
    input  wire [15:0] tx_data,
    output reg         tx_pop,
    input  wire        rx_full,       // RX FIFO front
    output reg         rx_push,
    output reg  [15:0] rx_data,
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
    wire v_jmp   = op == OP_JMP & instr[9:8] == 2'd0 & instr[12:10] != 3'd1;
    wire t_meas  = instr[12:10] == 3'd6;
    wire t_src   = instr[2:0] == R_X | instr[2:0] == R_Y | instr[2:0] == R_OSR | instr[2:0] == R_NULL;
    wire v_time  = op == OP_TIME & (t_meas ? ~instr[9] & ~instr[8] & instr[6:4] == 3'd0 & instr[2:0] == 3'd0
                                           : instr[9] | (instr[8:3] == 6'd0 & t_src));
    wire v_inout = (op == OP_IN | op == OP_OUT) & instr[10:8] == 3'd0 & (~plus | at_t)
                 & (~at_t | (op == OP_IN ? f_hi == R_PINS : f_hi == R_PINS | f_hi == R_PINDIRS));
    wire v_alu   = op == OP_ALU & instr[9:8] == 2'd0 & instr[4:3] == 2'd0;
    wire w_until = op == OP_WAIT & instr[11:10] == 2'd0 & instr[12] == 1'b0 & instr[9:0] == 10'd0;
    wire w_event = op == OP_WAIT & instr[11:10] == 2'd1 & instr[9:8] != 2'd3 & ~(instr[12] & instr[7])
                 & instr[6:0] == 7'd0;
    wire w_cond  = op == OP_WAIT & instr[11:10] == 2'd2 & instr[9:8] == 2'd0 & instr[6:2] == 5'd0;
    wire c_ok    = op == OP_CTRL & instr[12:8] == 5'd0;
    wire is_irq  = c_ok & c_type == 2'd0;
    wire is_fifo = c_ok & c_type == 2'd1 & instr[2:0] == 3'd0;
    wire is_fl   = c_ok & c_type == 2'd2 & instr[5:3] == 3'd0;
    wire is_pau  = c_ok & c_type == 2'd3 & (instr[5:4] == 2'd3 | instr[3:0] == 4'd0);
    wire is_feed = is_pau & instr[5:4] == 2'd3;
    wire set_ok  = op == OP_SET & instr[10:8] <= 3'd4 & (~plus | at_t)
                 & ~(at_t & (instr[10:8] == 3'd2 | instr[10:8] == 3'd3));

    wire [7:0] pc_next  = (pc == wrap_top) ? wrap_bot : pc + 8'd1;
    wire [4:0] pull_at  = {pull_thr == 4'd0, pull_thr};
    wire [4:0] push_at  = {push_thr == 4'd0, push_thr};
    wire [15:0] m_n     = ~(16'hFFFF << n);                 // the low n bits

    // ================================================================== time
    wire [31:0] now_t   = {now, 8'd0};
    wire [31:0] d_tn    = t_cur - now_t;                     // T - now
    wire        ge_t    = d_tn[31] | (d_tn == 32'd0);        // now at or after T
    wire        passed_e = passed | ge_t;                    // step 2.1
    wire        on_time = ~passed_e & ~d_tn[31] & (d_tn[30:9] != 22'd0);   // T - now >= 512

    // the duration d << U (TIME) and S << U (@t+)
    reg  [15:0] t_d;
    always @(*) begin
        if (instr[9])
            t_d = {7'd0, instr[8:0]};
        else case (instr[2:0])
            R_X:     t_d = x;
            R_Y:     t_d = y;
            R_OSR:   t_d = osr;
            default: t_d = 16'd0;
        endcase
    end
    wire        tm_op   = op == OP_TIME;
    wire [15:0] sh_in   = tm_op ? t_d : step_s;
    // The shifts by UNIT are mux stages: as << / >> Yosys' share pass merges them with the
    // instruction's shifters, which puts the adder in front of IN and OUT.
    wire [30:0] dl0     = unit[0] ? {14'd0, sh_in, 1'd0} : {15'd0, sh_in};
    wire [30:0] dl1     = unit[1] ? {dl0[28:0], 2'd0} : dl0;
    wire [30:0] dl2     = unit[2] ? {dl1[26:0], 4'd0} : dl1;
    wire [30:0] delta   = unit[3] ? {dl2[22:0], 8'd0} : dl2;
    // one adder: T +- delta, now + delta, E + delta, T + S << U
    wire [31:0] add_a   = tm_op & instr[12:10] == 3'd3 ? e_cur
                        : tm_op & (instr[12:10] == 3'd2 | instr[12:10] == 3'd4) ? now_t : t_cur;
    wire        add_sub = tm_op & instr[12:10] == 3'd1;
    wire [31:0] t_sum   = add_cs(add_a, {1'b0, delta} ^ {32{add_sub}}, add_sub);
    wire [31:0] cand_t  = {1'b0, delta} - d_tn;                  // time at least: cand - T
    wire        cand_af = ~cand_t[31] & (cand_t != 32'd0);
    // measure: (now - T) >> U or (E - T) >> U, saturated: 0 when negative, 0xFFFF when it does
    // not fit. Its own subtractor (on the shared adder it was the critical path); the shift is
    // mux stages (see delta).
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
    wire [15:0] meas    = measure((instr[7] ? now_t : e_cur) - t_cur, unit);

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
            tch0[i] = ~q_l[i] & q_m[i][otimed[3:0]] & to0;
            tch1[i] = ~q_l[i] & q_m[i][otimed[11:8]] & to1;
        end
        cfl = 4'd0;
        for (i = 1; i < 4; i = i + 1)
            for (k2 = 0; k2 < i; k2 = k2 + 1)
                if (q_t[k2][7:0] != q_t[i][7:0] & ((tch0[k2] & tch0[i]) | (tch1[k2] & tch1[i])))
                    cfl[i] = 1'b1;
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
    reg        p_ctl_we, p_tx_push, p_rx_take, p_crc_reset, p_append, p_abort, p_feed;
    reg        p_feed_bit;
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
    // a + b + c, carry select over bytes: a 32-bit ripple after the instruction's operand
    // would be the critical path (6.5 ns of the slow corner)
    function [31:0] add_cs(input [31:0] a, input [31:0] d, input c);
        reg [8:0] s0, s1;
        reg       cy;
        integer   b;
        begin
            s0 = {1'b0, a[7:0]} + {1'b0, d[7:0]} + {8'd0, c};
            add_cs[7:0] = s0[7:0];
            cy = s0[8];
            for (b = 1; b < 4; b = b + 1) begin
                s0 = {1'b0, a[8*b +: 8]} + {1'b0, d[8*b +: 8]};
                s1 = {1'b0, a[8*b +: 8]} + {1'b0, d[8*b +: 8]} + 9'd1;
                add_cs[8*b +: 8] = cy ? s1[7:0] : s0[7:0];
                cy = cy ? s1[8] : s0[8];
            end
        end
    endfunction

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

    wire        in_pau  = f_hi == R_PINS & pau_rx;
    wire [15:0] in_src  = in_pau ? (in_shr ? rx_bits : rev16(rx_bits) >> (5'd16 - n))
                        : f_hi == R_PINS    ? gpio_in >> in_base
                        : f_hi == R_PINDIRS ? 16'd0
                        : operand(f_hi, gpio_in, latch_dir, x, y, isr, osr, status_w);
    wire [15:0] in_v    = in_src & m_n;
    wire [15:0] isr_in  = in_shr ? (isr >> n) | (in_v << (5'd16 - n)) : (isr << n) | in_v;
    wire [5:0]  isr_sum = isr_cnt + n;
    wire [4:0]  isr_cnt_in = isr_sum > 6'd16 ? 5'd16 : isr_sum[4:0];

    wire [15:0] out_v   = out_shr ? osr & m_n : (osr >> (5'd16 - n)) & m_n;
    wire [15:0] osr_out = out_shr ? osr >> n : osr << n;
    wire [5:0]  osr_sum = osr_cnt + n;
    wire [4:0]  osr_cnt_out = osr_sum > 6'd16 ? 5'd16 : osr_sum[4:0];
    wire [15:0] tx_bits = out_shr ? out_v : rev16(osr) & m_n;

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
        case (alu_op)
            3'd0:    alu_r = alu_s;
            3'd1:    alu_r = rev16(alu_s);
            3'd2:    alu_r = alu_d & alu_s;
            3'd3:    alu_r = alu_d | alu_s;
            3'd4:    alu_r = alu_d ^ alu_s;
            3'd5:    alu_r = ~(alu_d ^ alu_s);
            3'd6:    alu_r = alu_d + alu_s;
            default: alu_r = alu_d - alu_s;
        endcase
    end

    // pin groups from a base stop at pin 15 (ISA.md, Multiple state machines)
    wire [15:0] out_m = m_n << out_base;
    wire [15:0] set_m = {9'd0, ~(7'h7F << set_count)} << set_base;

    wire [3:0]  feed_r   = (stalled & ~retry) ? cnt[3:0] : instr[3:0];   // 0: 16
    wire [3:0]  feed_idx = in_shr ? 4'd0 - feed_r : feed_r - 4'd1;

    wire        ph_stall = run & stalled & ~retry;
    wire        ph_exec  = run & (~stalled | retry);

    // WAIT event: `after t` drops the queued events at or before T, then the oldest is taken.
    // What the instruction can choose is found from the registers alone: the events `after t`
    // would drop (dr_a, dr_b), and whether B's head comes first with and without the drops.
    wire [1:0] w_ch  = instr[9:8];
    wire       w_aft = instr[7];
    reg  [2:0] dr_a, dr_b;
    reg        go_a, go_b;
    /* verilator lint_off UNUSEDSIGNAL */
    reg [31:0] dt_a, dt_b;
    /* verilator lint_on UNUSEDSIGNAL */
    always @(*) begin
        dr_a = 3'd0;  dr_b = 3'd0;  go_a = 1'b1;  go_b = 1'b1;
        for (i = 0; i < 4; i = i + 1) begin
            dt_a = t_cur - ea_t[i];      // T at or after the event: bit 31 clear
            dt_b = t_cur - eb_t[i];
            if (go_a & (i < ea_n) & ~dt_a[31]) dr_a = i[2:0] + 3'd1; else go_a = 1'b0;
            if (go_b & (i < eb_n) & ~dt_b[31]) dr_b = i[2:0] + 3'd1; else go_b = 1'b0;
        end
    end
    wire [31:0] d_ab0 = ea_t[0] - eb_t[0];
    wire [31:0] d_ab1 = ea_t[dr_a[1:0]] - eb_t[dr_b[1:0]];
    wire        bef0  = ~d_ab0[31] & (d_ab0 != 32'd0);         // B's head before A's
    wire        bef1  = ~d_ab1[31] & (d_ab1 != 32'd0);         // and after the drops
    wire [2:0]  da    = w_aft & w_ch != 2'd1 ? dr_a : 3'd0;    // events dropped by after t
    wire [2:0]  db    = w_aft & w_ch != 2'd0 ? dr_b : 3'd0;
    wire [2:0]  ra    = ea_n - da;       // left after the drops
    wire [2:0]  rb    = eb_n - db;
    wire [31:0] ha_t  = ea_t[da[1:0]];   // their heads
    wire [31:0] hb_t  = eb_t[db[1:0]];
    wire        b_bef = w_aft ? bef1 : bef0;                   // both channels: drops on both
    wire        take_b = (w_ch == 2'd1 | (w_ch == 2'd2 & (ra == 3'd0 | b_bef))) & rb != 3'd0;
    wire        take_a = ~take_b & w_ch != 2'd1 & ra != 3'd0;

    // ================================================================== next state
    reg  [7:0]  pc_d;
    reg  [15:0] x_d, y_d, isr_d, osr_d;
    reg  [4:0]  isr_cnt_d, osr_cnt_d, cnt_d;
    reg         stalled_d, retry_d, tmo_flag_d, done;
    reg  [7:0]  irq_d, done_pc;
    reg  [31:0] cond_d, t_d2, e_d;
    reg  [15:0] s_d;
    reg         t_we, late_d, ev_level_d, ev_chan_d;
    reg  [31:0] half_d;
    reg  [15:0] wo_m, wo_v, wd_m, wd_v;  // the instruction's untimed or late writes, next edge
    reg         qw, qw_f, qw_l;          // the instruction queues a timed write
    reg  [15:0] qw_m, qw_v;
    reg         wr_t, wr_l;              // a timed write issues (latch wr_l)
    reg  [15:0] wr_m, wr_v;
    reg         flush_q;
    reg  [2:0]  pop_a, pop_b;            // events consumed by the instruction (drops + take)
    reg         clr_a, clr_b;

    wire        irq_sel  = instr[3] ? peer_irq[instr[2:0]] : irq[instr[2:0]];
    wire        w_met    = cond_seen[instr[1:0]] == instr[7];
    wire        untimed_busy = q_busy;

    assign peer_idx = instr[2:0];
    assign peer_val = ~instr[5];

    always @(*) begin
        pc_d = pc;  x_d = x;  y_d = y;  isr_d = isr;  osr_d = osr;
        isr_cnt_d = isr_cnt;  osr_cnt_d = osr_cnt;  cnt_d = cnt;
        stalled_d = stalled;  retry_d = 1'b0;  tmo_flag_d = tmo_flag;
        irq_d = irq;  cond_d = cond;
        t_d2 = t_cur;  e_d = e_cur;  s_d = step_s;  t_we = 1'b0;  half_d = half;
        late_d = late | pl_late;  ev_level_d = ev_level;  ev_chan_d = ev_chan;
        {wo_m, wo_v, wd_m, wd_v} = 64'd0;
        {qw, qw_f, qw_l, wr_t, wr_l, flush_q} = 6'd0;
        qw_m = 16'd0;  qw_v = 16'd0;  wr_m = 16'd0;  wr_v = 16'd0;
        pop_a = 3'd0;  pop_b = 3'd0;  clr_a = 1'b0;  clr_b = 1'b0;
        tx_pop = 1'b0;  rx_push = 1'b0;  rx_data = isr;  peer_we = 1'b0;
        {p_ctl_we, p_tx_push, p_rx_take, p_crc_reset, p_append, p_abort, p_feed} = 7'd0;
        p_feed_bit = isr[feed_idx];
        done = 1'b0;
        done_pc = pc_next;

        if (ph_stall) begin
            if (w_event) begin
                pop_a = da;  pop_b = db;
                if (take_a | take_b) begin
                    pop_a = da + {2'd0, take_a};  pop_b = db + {2'd0, take_b};
                    e_d = take_b ? hb_t : ha_t;
                    ev_level_d = take_b ? eb_l[db[1:0]] : ea_l[da[1:0]];
                    ev_chan_d = take_b;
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
                    tx_pop = 1'b1;
                    osr_d = tx_data;
                    osr_cnt_d = 5'd0;
                    done = 1'b1;
                end
            end else if (is_irq) begin
                done = ~irq_sel;
            end else if (is_feed) begin
                p_feed = 1'b1;
                cnt_d = cnt - 5'd1;
                done = cnt == 5'd1;
            end else if (~rx_full) begin                        // PUSH, IN autopush
                rx_push = 1'b1;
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
                3'd4: if (passed_e | cand_af) begin t_d2 = t_sum; t_we = 1'b1; end
                3'd5: half_d = {1'b0, delta};
                3'd6: if (instr[3]) y_d = meas; else x_d = meas;
                3'd7: s_d = t_d;
                default: begin t_d2 = t_sum; t_we = 1'b1; end
            endcase

            OP_IN: if (v_inout) begin
                if (in_pau & (rx_len < n)) begin
                    retry_d = 1'b1;
                end else if (~in_pau & at_t & (smp_wait
                             | (f_auto & (isr_cnt_in >= push_at) & rx_full))) begin
                    retry_d = 1'b1;                             // the sample is not through yet
                end else begin
                    if (~in_pau & at_t) begin
                        late_d = late_d | smp_late;
                        if (plus) begin t_d2 = t_sum; t_we = 1'b1; end
                    end
                    p_rx_take = in_pau;
                    isr_d = isr_in;
                    isr_cnt_d = isr_cnt_in;
                    if (f_auto & (isr_cnt_in >= push_at)) begin
                        rx_data = isr_in;
                        if (~rx_full) begin
                            rx_push = 1'b1;
                            isr_d = 16'd0;
                            isr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;                   // PUSH stall
                            done = 1'b0;
                        end
                    end
                end
            end

            OP_OUT: if (v_inout) begin
                if (f_auto & (osr_cnt >= pull_at)) begin        // autopull, then issue again
                    if (~tx_empty) begin
                        tx_pop = 1'b1;
                        osr_d = tx_data;
                        osr_cnt_d = 5'd0;
                    end
                    retry_d = 1'b1;
                end else if (f_hi == R_PINS & pau_tx ? (5'd16 - tx_len < n)
                             : (f_hi == R_PINS | f_hi == R_PINDIRS)
                               & (at_t ? q_full : untimed_busy)) begin
                    retry_d = 1'b1;
                end else begin
                    osr_d = osr_out;
                    osr_cnt_d = osr_cnt_out;
                    if (f_auto & (osr_cnt_out >= pull_at) & ~tx_empty) begin
                        tx_pop = 1'b1;
                        osr_d = tx_data;
                        osr_cnt_d = 5'd0;
                    end
                    case (f_hi)
                        R_PINS: if (pau_tx) p_tx_push = 1'b1;
                                else begin wr_t = at_t; wr_m = out_m; wr_v = out_v << out_base; end
                        R_PINDIRS: begin wr_t = at_t; wr_l = 1'b1; wr_m = out_m; wr_v = out_v << out_base; end
                        R_X:       x_d = out_v;
                        R_Y:       y_d = out_v;
                        R_ISR:     begin isr_d = out_v; isr_cnt_d = n; end
                        R_SPECIAL: done_pc = out_v[7:0];
                        default:   ;
                    endcase
                    if (at_t & plus & ~(f_hi == R_PINS & pau_tx)) begin t_d2 = t_sum; t_we = 1'b1; end
                end
            end

            OP_ALU: if (v_alu) begin
                if ((f_hi == R_PINS | f_hi == R_PINDIRS) & untimed_busy)
                    retry_d = 1'b1;
                else case (f_hi)
                    R_PINS:    begin wr_m = 16'hFFFF; wr_v = alu_r; end
                    R_PINDIRS: begin wr_l = 1'b1; wr_m = 16'hFFFF; wr_v = alu_r; end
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
                pop_a = da;  pop_b = db;
                if (take_a | take_b) begin
                    pop_a = da + {2'd0, take_a};  pop_b = db + {2'd0, take_b};
                    e_d = take_b ? hb_t : ha_t;
                    ev_level_d = take_b ? eb_l[db[1:0]] : ea_l[da[1:0]];
                    ev_chan_d = take_b;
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
                        if (instr[3] & (osr_cnt < pull_at)) begin
                        end else if (~tx_empty) begin
                            tx_pop = 1'b1;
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
                        if (instr[3] & (isr_cnt < push_at)) begin
                        end else if (~rx_full | ~instr[4]) begin
                            rx_push = ~rx_full;
                            isr_d = 16'd0;
                            isr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;
                            done = 1'b0;
                        end
                    end
                end else if (is_fl) begin
                    flush_q = instr[0];
                    clr_a = instr[1];
                    clr_b = instr[2];
                end else if (is_pau) begin
                    case (instr[5:4])
                        2'd0: if (crc_busy) retry_d = 1'b1; else p_crc_reset = 1'b1;
                        2'd1: if (crc_busy | (tx_len != 5'd0)) retry_d = 1'b1; else p_append = 1'b1;
                        2'd2: p_abort = 1'b1;
                        default: if (crc_busy) retry_d = 1'b1; else begin   // CRC feed, a bit a clock
                            p_feed = 1'b1;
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
                              else begin wr_t = at_t; wr_m = set_m; wr_v = {8'd0, imm} << set_base; end
                        3'd1: if (at_t ? q_full : untimed_busy) retry_d = 1'b1;
                              else begin wr_t = at_t; wr_l = 1'b1; wr_m = set_m; wr_v = {8'd0, imm} << set_base; end
                        3'd2: x_d = {8'd0, imm};
                        3'd3: y_d = {8'd0, imm};
                        default: p_ctl_we = 1'b1;
                    endcase
                    if (at_t & plus & ~retry_d) begin t_d2 = t_sum; t_we = 1'b1; end
                end
            end
            endcase

            // the pin write: untimed at the next edge; timed into the queue, or late
            if (~retry_d & (|wr_m | wr_t)) begin
                if (~wr_t) begin
                    if (wr_l) begin wd_m = wr_m & pin_mask; wd_v = wr_v & pin_mask; end
                    else      begin wo_m = wr_m & pin_mask; wo_v = wr_v & pin_mask; end
                end else if (on_time) begin
                    qw = 1'b1;  qw_l = wr_l;  qw_m = wr_m & pin_mask;  qw_v = wr_v & wr_m & pin_mask;
                end else begin
                    late_d = 1'b1;
                    if (~q_busy) begin
                        if (wr_l) begin wd_m = wr_m & pin_mask; wd_v = wr_v & wr_m & pin_mask; end
                        else      begin wo_m = wr_m & pin_mask; wo_v = wr_v & wr_m & pin_mask; end
                    end else begin
                        qw = 1'b1;  qw_f = 1'b1;  qw_l = wr_l;  qw_m = wr_m & pin_mask;
                        qw_v = wr_v & wr_m & pin_mask;
                    end
                end
            end

            if (retry_d) begin
                stalled_d = 1'b1;
                done = 1'b0;
                t_we = 1'b0;  t_d2 = t_cur;
            end
        end

        if (done) begin
            stalled_d = 1'b0;
            pc_d = done_pc;
        end
        late_d = late_d | (p_ctl_we & pau_late);
    end

    // the SM's writes at the next edge: deferred, then the queue's, then the instruction's
    wire [15:0] om1 = nx_om | pp_om;
    wire [15:0] ov1 = (nx_ov & ~pp_om) | pp_ov;
    wire [15:0] dm1 = nx_dm | pp_dm;
    wire [15:0] dv1 = (nx_dv & ~pp_dm) | pp_dv;
    assign out_we  = run ? om1 | wo_m : 16'd0;
    assign out_val = (ov1 & ~wo_m) | wo_v;
    assign dir_we  = run ? dm1 | wd_m : 16'd0;
    assign dir_val = (dv1 & ~wd_m) | wd_v;
    always @(*) begin
        te_we  = run ? ar_v : 2'd0;
        te_val = ar_val;
        te_d   = {ar_d1, ar_d0};
    end

    // the PAU drives pin out_base, and out_base + 1 with PIN2
    wire [1:0]  pd_on, pd_val;
    wire [15:0] pd_d;
    wire [15:0] pm0 = 16'd1 << out_base;
    wire [15:0] pm1 = 16'd1 << (out_base + 4'd1);
    assign pau_we  = ((pd_on[0] ? pm0 : 16'd0) | (pd_on[1] ? pm1 : 16'd0)) & pin_mask;
    assign pau_val = (pd_val[0] ? pm0 : 16'd0) | (pd_val[1] ? pm1 : 16'd0);
    assign pau_d   = pd_d;
    assign pau_pin = out_base;

    // events due next clock, as channel A / B deliver them (emu.py deliver_event)
    wire [31:0] ev_t0 = ev_t[31:0],   ev_t1 = ev_t[63:32];
    wire [31:0] ev_t2 = ev_t[95:64],  ev_t3 = ev_t[127:96];
    reg  [3:0]  pev_v, pev_l;           // this clock's deliveries, for the PAU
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
        .pin_en     ({pin_mask[out_base + 4'd1], pin_mask[out_base]}),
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
        .pin_val    (pd_val),
        .pin_d      (pd_d),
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

    // the event queues after this clock: the instruction's pops (or FLUSH), then the events due
    // next clock (dropped while the PAU uses the channel; full: overrun)
    wire [2:0] a_keep = clr_a ? 3'd0 : ea_n - pop_a;
    wire [2:0] b_keep = clr_b ? 3'd0 : eb_n - pop_b;
    wire [2:0] a_base = (reset | ~run) ? (reset ? 3'd0 : ea_n) : a_keep;
    wire [2:0] b_base = (reset | ~run) ? (reset ? 3'd0 : eb_n) : b_keep;
    wire [2:0] a_off  = (reset | ~run) ? 3'd0 : pop_a;
    wire [2:0] b_off  = (reset | ~run) ? 3'd0 : pop_b;
    wire       a_in0  = rcv & ev_v[0] & ~uses_a, a_in1 = rcv & ev_v[1] & ~uses_a;
    wire       b_in0  = rcv & ev_v[2] & ~uses_b, b_in1 = rcv & ev_v[3] & ~uses_b;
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
                    q_t[q_keep[1:0]] <= t_cur;  q_m[q_keep[1:0]] <= qw_m;  q_v[q_keep[1:0]] <= qw_v;
                    q_l[q_keep[1:0]] <= qw_l;   q_f[q_keep[1:0]] <= qw_f;
                    q_c[q_keep[1:0]] <= q_keep != 3'd0 & ~qw_f & t_cur[31:8] == q_tail;
                end
                q_n <= q_keep + {2'd0, qw};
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
            for (j = 0; j < 4; j = j + 1) begin
                if (j + {29'd0, a_off} < 4) begin ea_t[j] <= ea_t[j + {29'd0, a_off}];  ea_l[j] <= ea_l[j + {29'd0, a_off}]; end
                if (j + {29'd0, b_off} < 4) begin eb_t[j] <= eb_t[j + {29'd0, b_off}];  eb_l[j] <= eb_l[j + {29'd0, b_off}]; end
            end
            if (a_in0 & a_base != 3'd4) begin ea_t[a_base[1:0]] <= ev_t0;  ea_l[a_base[1:0]] <= ev_l[0]; end
            if (a_in1 & a_n1 != 3'd4)   begin ea_t[a_n1[1:0]] <= ev_t1;    ea_l[a_n1[1:0]] <= ev_l[1]; end
            if (b_in0 & b_base != 3'd4) begin eb_t[b_base[1:0]] <= ev_t2;  eb_l[b_base[1:0]] <= ev_l[2]; end
            if (b_in1 & b_n1 != 3'd4)   begin eb_t[b_n1[1:0]] <= ev_t3;    eb_l[b_n1[1:0]] <= ev_l[3]; end
            ea_n <= a_n2;  eb_n <= b_n2;
        end

        // the deliveries of next clock, for the PAU (all of them: it tracks channel A's level)
        pev_v <= rcv ? ev_v : 4'd0;
        pev_l <= ev_l;
        pev_t[0] <= ev_t0;  pev_t[1] <= ev_t1;  pev_t[2] <= ev_t2;  pev_t[3] <= ev_t3;
    end

endmodule

`default_nettype wire
