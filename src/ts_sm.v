// ts_sm.v - the Ticksplitter core: NCTX state machines (contexts) taking turns at one decoder,
// ALU and time arithmetic, ISA v1 (sim/model/ISA.md, emu.py, chip.py): fetch, execute, time (T,
// E, S, passed), the timed-write queues, the event queues of the 2 timed input lines, the
// conditions, the PAU and the SMs' host registers (HOST.md 0x01..0x1F, 0x30..0x3F).
//
// Slots: clock now has slot now[1:0]; its holder cur (the highest SM whose SHARE[3:0] claims it)
// issues: the instruction or its stall (step 2.2), passed (2.1) and the conditions (2.4) run on
// cur's registers, selected from its bank and written back at the clock end (wr). Every enabled
// SM pops its own timed-write queue every clock (ts_twq, step 2.1); the lines deliver to their
// owners' queues and the PAU runs for its owner every clock (1.2, 2.3). NCTX = 1: SM 0 holds
// every slot and owns every resource, and this is the one-SM core of v1 (tag v1-safe).
//
// A clock with wr = 1 is one emu.py StateMachine._clock() of cur, in ISA.md order:
//   passed and the timed-write queue head (step 2.1)  ->  the instruction or its stall (2.2)
//   -> PAU (2.3)  ->  conditions for the next clock (2.4).
// Host register writes land at the end of the clock, over the SM's own (the host wins); reads
// take the clock-start state. CTRL.RESET (reset) lands at the end of the clock too.
//
// Fetch: each SM's IMEM reads its imem_addr at the clock edge (SRAM): imem_addr is the next PC,
// so instr is always mem[pc]. Stalls: RETRY issues the instruction again in the SM's next slot;
// the others (WAIT, PULL, PUSH, IRQ wait, CRC feed) are decoded from the word and re-evaluated.
//
// Resources (SHARE[8:4], the highest claimant owns): the PAU, timed input lines 0 and 1, placers
// 0 and 1. An SM's channel A is the first line it owns, B the second; its timed output 0 the
// first placer it owns, output 1 the second.
//
// Events: the chip hands over, during clock c - 1, the events due at clock c on each line (ev_v,
// ev_t, ev_l: line 0 then 1, older first). They enter the line's queue at the end of clock c - 1,
// so the instruction of clock c sees them as emu.py's step 1.2 does; a line the PAU uses hands
// them to the PAU in clock c instead (pev_*).
//
// Pins: each SM's latch writes for the next rising edge (out_*, dir_*: deferred writes, then its
// queue's, then the instruction's, PIN_MASK applied) and the edges of the two placers (te_*: the
// level and its delay d in ticks after the edge).

`default_nettype none

module ts_sm #(
    parameter NCTX = 1                // 1, 2 or 4 SMs on the core
) (
    input  wire               clk,
    input  wire               rst_n,         // synchronous, active-low (chip reset)
    input  wire [NCTX-1:0]    en,            // CTRL EN: RW* registers are writable while 0
    input  wire [NCTX-1:0]    run,           // EN or a STEP under way: the SM keeps time this clock
    input  wire [NCTX-1:0]    reset,         // CTRL.RESET, at the end of this clock
    input  wire [NCTX-1:0]    rcv,           // the SM runs next clock: it takes the events due then
    input  wire [23:0]        now,           // chip time in clocks (now ticks = {now, 8'd0})
    input  wire [23:0]        now_n,         // now + 1, from its own register
    output wire [NCTX-1:0]    turn,          // the SM issues this clock (its slot, and run)

    output wire [8*NCTX-1:0]  imem_addr,     // read at the clock edge
    input  wire [16*NCTX-1:0] instr,         // mem[pc] of each SM

    input  wire               h_we,          // host register write, at the end of the clock
    input  wire [1:0]         h_sm,          // its SM (< NCTX)
    input  wire [5:0]         h_addr,        // 0x00..0x1F, 0x30..0x3F
    input  wire [15:0]        h_wdata,
    output wire [15:0]        h_rdata,       // register h_addr of SM h_sm (0x00 STATUS, 0x1C: 0)

    input  wire [15:0]        gpio_in,       // the pins through the synchronizer
    input  wire [15:0]        latch_out,     // the shared latches, as at the clock start
    input  wire [15:0]        latch_dir,
    output wire [16*NCTX-1:0] out_we,        // each SM's latch writes at the next rising edge
    output wire [16*NCTX-1:0] out_val,
    output wire [16*NCTX-1:0] dir_we,
    output wire [16*NCTX-1:0] dir_val,
    output wire [1:0]         te_we,         // placers 0, 1: an edge in the next clock
    output wire [1:0]         te_val,
    output wire [15:0]        te_d,          // its delay after the rising edge, ticks ([8 p +: 8])
    output wire [1:0]         pl_on,         // the placers in use
    output wire [7:0]         pl_pin,        // their pins ([4 p +: 4])
    output wire [9:0]         tk_pin,        // the lines' {on, pin} ([5 l +: 5])
    output wire [3:0]         pau_pin,       // out_base of the PAU's owner: pins pau_pin + j
    output wire [1:0]         pau_on,        // the PAU drives pin j over the latch after the next edge
    output wire [1:0]         pau_val,
    output wire [1:0]         pau_hit,       // pin j's change is pau_d ticks after the edge
    output wire [7:0]         pau_d,

    input  wire [3:0]         ev_v,          // events due next clock: line 0 first, second, line 1 ..
    input  wire [127:0]       ev_t,          // their instants [32 i +: 32]
    input  wire [3:0]         ev_l,          // their levels
    input  wire [1:0]         ev_lvl,        // each line's level before next clock's deliveries

    input  wire [NCTX-1:0]    tx_empty,      // TX FIFO fronts
    input  wire [16*NCTX-1:0] tx_data,
    output wire [NCTX-1:0]    tx_pop,
    input  wire [NCTX-1:0]    rx_full,       // RX FIFO fronts
    output wire [NCTX-1:0]    rx_push,
    output wire [16*NCTX-1:0] rx_data,
    input  wire [NCTX-1:0]    tx_fifo_empty, // the whole FIFOs: SM status 6, 7
    input  wire [NCTX-1:0]    rx_fifo_full,

    output wire [8*NCTX-1:0]  irq,           // IRQ flags
    output wire [10*NCTX-1:0] irq_mask,      // IRQ_MASK
    output wire [5*NCTX-1:0]  fifo_split,    // FIFO_SPLIT, for the FIFOs to take on RESET
    output wire [8*NCTX-1:0]  pc,
    output wire [NCTX-1:0]    stalled,
    output wire [NCTX-1:0]    late,
    output wire [NCTX-1:0]    overrun
);


    // ================================================================== the SMs' registers
    // each SM's bank, flattened: SM k's copy of r is r_v[W k +: W]; r is cur's (the issuing SM)
    wire [8*NCTX-1:0] wrap_bot_v;
    wire [8*NCTX-1:0] wrap_top_v;
    wire [4*NCTX-1:0] in_base_v;
    wire [4*NCTX-1:0] out_base_v;
    wire [4*NCTX-1:0] set_base_v;
    wire [3*NCTX-1:0] set_count_v;
    wire [16*NCTX-1:0] pin_mask_v;
    wire [1*NCTX-1:0] in_shr_v;
    wire [1*NCTX-1:0] out_shr_v;
    wire [1*NCTX-1:0] strict_v;
    wire [4*NCTX-1:0] push_thr_v;
    wire [4*NCTX-1:0] pull_thr_v;
    wire [32*NCTX-1:0] cond_cfg_v;
    wire [12*NCTX-1:0] p_mode_v;
    wire [16*NCTX-1:0] p_code_v;
    wire [2*NCTX-1:0] p_run_v;
    wire [7*NCTX-1:0] crc_cfg_v;
    wire [32*NCTX-1:0] crc_poly_v;
    wire [32*NCTX-1:0] crc_res_v;
    wire [10*NCTX-1:0] irq_mask_r_v;
    wire [5*NCTX-1:0] fifo_split_r_v;
    wire [4*NCTX-1:0] unit_v;
    wire [13*NCTX-1:0] tpins_v;
    wire [13*NCTX-1:0] otimed_v;
    wire [32*NCTX-1:0] half_v;
    wire [9*NCTX-1:0] share_v;
    wire [8*NCTX-1:0] pc_r_v;
    wire [16*NCTX-1:0] x_v;
    wire [16*NCTX-1:0] y_v;
    wire [16*NCTX-1:0] isr_v;
    wire [16*NCTX-1:0] osr_v;
    wire [5*NCTX-1:0] isr_cnt_v;
    wire [5*NCTX-1:0] osr_cnt_v;
    wire [5*NCTX-1:0] cnt_v;
    wire [1*NCTX-1:0] stalled_r_v;
    wire [1*NCTX-1:0] retry_v;
    wire [1*NCTX-1:0] tmo_flag_v;
    wire [1*NCTX-1:0] ev_level_v;
    wire [1*NCTX-1:0] ev_chan_v;
    wire [32*NCTX-1:0] cond_v;
    wire [16*NCTX-1:0] prev_gpio_v;
    wire [32*NCTX-1:0] t_cur_v;
    wire [32*NCTX-1:0] e_cur_v;
    wire [16*NCTX-1:0] step_s_v;
    wire [1*NCTX-1:0] passed_v;
    wire [1*NCTX-1:0] late_r_v;
    wire [1*NCTX-1:0] overrun_r_v;
    wire [8*NCTX-1:0] irq_r_v;
    wire [16*NCTX-1:0] lead_v;
    wire [9*NCTX-1:0] qmax_v;

    // ================================================================== slots and owners
    // cur: the holder of this clock's slot (the highest SM whose SHARE claims it); the owner of
    // each resource likewise. Everything here is from registers.
    reg  [1:0]  cur, o_pau, o_l0, o_l1, o_p0, o_p1;
    reg         held, h_pau, h_l0, h_l1, h_p0, h_p1;
    integer s;
    always @(*) begin
        {cur, o_pau, o_l0, o_l1, o_p0, o_p1} = 12'd0;
        {held, h_pau, h_l0, h_l1, h_p0, h_p1} = 6'd0;
        for (s = 0; s < NCTX; s = s + 1) begin
            if (share_v[9*s + {30'd0, now[1:0]}]) begin cur = s[1:0];   held = 1'b1;  end
            if (share_v[9*s + 4])        begin o_pau = s[1:0]; h_pau = 1'b1; end
            if (share_v[9*s + 5])        begin o_l0 = s[1:0];  h_l0 = 1'b1;  end
            if (share_v[9*s + 6])        begin o_l1 = s[1:0];  h_l1 = 1'b1;  end
            if (share_v[9*s + 7])        begin o_p0 = s[1:0];  h_p0 = 1'b1;  end
            if (share_v[9*s + 8])        begin o_p1 = s[1:0];  h_p1 = 1'b1;  end
        end
    end
    localparam CB = NCTX > 1 ? $clog2(NCTX) : 1;          // an SM's index bits
    wire [CB-1:0] cur_i = cur[CB-1:0], o_pau_i = o_pau[CB-1:0], o_l0_i = o_l0[CB-1:0];
    wire [CB-1:0] o_l1_i = o_l1[CB-1:0], o_p0_i = o_p0[CB-1:0], o_p1_i = o_p1[CB-1:0];
    wire        run_c   = held & run[cur_i];                 // cur issues this clock
    wire        own_pau = h_pau & o_pau == cur;
    // line 1 is its owner's channel B when it owns line 0 too, else A; placer 1 likewise
    wire        j_l1    = h_l0 & o_l0 == o_l1;
    wire        j_p1    = h_p0 & o_p0 == o_p1;


    // cur's registers, as the instruction sees them
    wire [7:0] wrap_bot = wrap_bot_v[8*cur +: 8];
    wire [7:0] wrap_top = wrap_top_v[8*cur +: 8];
    wire [3:0] in_base = in_base_v[4*cur +: 4];
    wire [3:0] out_base = out_base_v[4*cur +: 4];
    wire [3:0] set_base = set_base_v[4*cur +: 4];
    wire [2:0] set_count = set_count_v[3*cur +: 3];
    wire [15:0] pin_mask = pin_mask_v[16*cur +: 16];
    wire        in_shr = in_shr_v[cur_i];
    wire        out_shr = out_shr_v[cur_i];
    wire        strict = strict_v[cur_i];
    wire [3:0] push_thr = push_thr_v[4*cur +: 4];
    wire [3:0] pull_thr = pull_thr_v[4*cur +: 4];
    wire [3:0] unit = unit_v[4*cur +: 4];
    wire [31:0] half = half_v[32*cur +: 32];
    wire [15:0] x = x_v[16*cur +: 16];
    wire [15:0] y = y_v[16*cur +: 16];
    wire [15:0] isr = isr_v[16*cur +: 16];
    wire [15:0] osr = osr_v[16*cur +: 16];
    wire [4:0] isr_cnt = isr_cnt_v[5*cur +: 5];
    wire [4:0] osr_cnt = osr_cnt_v[5*cur +: 5];
    wire [4:0] cnt = cnt_v[5*cur +: 5];
    wire        retry = retry_v[cur_i];
    wire        tmo_flag = tmo_flag_v[cur_i];
    wire        ev_level = ev_level_v[cur_i];
    wire        ev_chan = ev_chan_v[cur_i];
    wire [31:0] cond = cond_v[32*cur +: 32];
    wire [15:0] prev_gpio = prev_gpio_v[16*cur +: 16];
    wire [31:0] t_cur = t_cur_v[32*cur +: 32];
    wire [31:0] e_cur = e_cur_v[32*cur +: 32];
    wire [15:0] step_s = step_s_v[16*cur +: 16];
    wire        passed = passed_v[cur_i];
    wire [15:0] lead = lead_v[16*cur +: 16];
    wire [8:0] qmax = qmax_v[9*cur +: 9];
    wire [7:0]  pc_c     = pc_r_v[8*cur +: 8];
    wire        stalled_c = stalled_r_v[cur_i];
    wire        late_c   = late_r_v[cur_i];
    wire        overrun_c = overrun_r_v[cur_i];
    wire [7:0]  irq_c    = irq_r_v[8*cur +: 8];
    wire [15:0] instr_c  = instr[16*cur +: 16];
    wire        tx_empty_c = tx_empty[cur_i];
    wire [15:0] tx_data_c  = tx_data[16*cur +: 16];
    wire        rx_full_c  = rx_full[cur_i];
    wire        tx_fifo_empty_c = tx_fifo_empty[cur_i];
    wire        rx_fifo_full_c  = rx_fifo_full[cur_i];
    wire [1:0]  peer     = cur ^ 2'd1;
    reg         peer_we;               // IRQ peer: sets / clears the peer's flag peer_idx
    wire [2:0]  peer_idx;
    wire        peer_val;
    wire        tx_pop_c, rx_push_c;
    wire [15:0] rx_data_c;
    wire [7:0]  peer_irq = {30'd0, peer} < NCTX ? irq_r_v[8*peer +: 8] : 8'd0;

    // ================================================================== decode
    wire [2:0] op      = instr_c[15:13];
    wire [2:0] f_hi    = instr_c[7:5];          // IN src, OUT / ALU dest
    wire       f_auto  = instr_c[4];
    wire [4:0] n       = {instr_c[3:0] == 4'd0, instr_c[3:0]};   // IN / OUT / feed count, 1..16
    wire [2:0] alu_op  = instr_c[12:10];
    wire [2:0] alu_src = instr_c[2:0];
    wire [1:0] c_type  = instr_c[7:6];
    wire [7:0] target  = instr_c[7:0];
    wire [7:0] imm     = instr_c[7:0];
    wire       at_t    = instr_c[12];           // IN / OUT / SET
    wire       plus    = instr_c[11];

    localparam OP_JMP = 3'd0, OP_TIME = 3'd1, OP_IN = 3'd2, OP_OUT = 3'd3, OP_ALU = 3'd4,
               OP_WAIT = 3'd5, OP_CTRL = 3'd6, OP_SET = 3'd7;
    localparam R_PINS = 3'd0, R_PINDIRS = 3'd1, R_X = 3'd2, R_Y = 3'd3, R_ISR = 3'd4,
               R_OSR = 3'd5, R_NULL = 3'd6, R_SPECIAL = 3'd7;

    // reserved encodings execute as a NOP
    wire low3_z  = instr_c[10:8] == 3'd0;
    wire v_jmp   = op == OP_JMP & instr_c[9:8] == 2'd0 & instr_c[12:10] != 3'd1;
    wire t_meas  = instr_c[12:10] == 3'd6;
    wire t_src   = instr_c[2:0] == R_X | instr_c[2:0] == R_Y | instr_c[2:0] == R_OSR | instr_c[2:0] == R_NULL;
    wire v_time  = op == OP_TIME & (t_meas ? ~instr_c[9] & ~instr_c[8] & instr_c[6:4] == 3'd0 & instr_c[2:0] == 3'd0
                                           : instr_c[9] | (instr_c[8:3] == 6'd0 & t_src));
    wire v_in    = op == OP_IN  & low3_z & (~plus | at_t) & (~at_t | (f_hi == R_PINS));
    wire v_out   = op == OP_OUT & low3_z & (~plus | at_t) & (~at_t | (f_hi[2:1] == 2'd0));
    wire v_alu   = op == OP_ALU & instr_c[9:8] == 2'd0 & instr_c[4:3] == 2'd0;
    wire w_until = op == OP_WAIT & instr_c[11:10] == 2'd0 & instr_c[12] == 1'b0 & instr_c[9:0] == 10'd0;
    wire w_event = op == OP_WAIT & instr_c[11:10] == 2'd1 & instr_c[9:8] != 2'd3 & ~(instr_c[12] & instr_c[7])
                 & instr_c[6:0] == 7'd0;
    wire w_cond  = op == OP_WAIT & instr_c[11:10] == 2'd2 & instr_c[9:8] == 2'd0 & instr_c[6:2] == 5'd0;
    wire c_ok    = op == OP_CTRL & instr_c[12:11] == 2'd0 & low3_z;
    wire is_irq  = c_ok & c_type == 2'd0;
    wire is_fifo = c_ok & c_type == 2'd1 & instr_c[2:0] == 3'd0;
    wire is_fl   = c_ok & c_type == 2'd2 & instr_c[5:3] == 3'd0;
    wire is_pau  = c_ok & c_type == 2'd3 & (instr_c[5:4] == 2'd3 | instr_c[3:0] == 4'd0) & own_pau;
    wire is_feed = is_pau & instr_c[5:4] == 2'd3;
    wire set_at  = op == OP_SET & (~plus | at_t);
    wire set_ok  = set_at & instr_c[10:8] <= 3'd4
                 & ~(at_t & (instr_c[10:8] == 3'd2 | instr_c[10:8] == 3'd3));

    wire [7:0] pc_next  = (pc_c == wrap_top) ? wrap_bot : pc_c + 8'd1;
    wire [4:0] pull_at  = {pull_thr == 4'd0, pull_thr};
    wire [4:0] push_at  = {push_thr == 4'd0, push_thr};
    wire       n_is_16  = instr_c[3:0] == 4'd0;
    wire [3:0] n_rem    = 4'd0 - instr_c[3:0];                 // 16 - n, in 0..15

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

    wire [15:0] m_n = mask16_n(instr_c[3:0]);                  // the low n bits

    // ================================================================== time
    wire [31:0] now_t   = {now, 8'd0};
    wire [31:0] d_tn    = t_cur - now_t;                     // T - now
    wire        tn_nz   = d_tn[30:0] != 31'd0;
    wire        ge_t    = d_tn[31] ? tn_nz : ~tn_nz;         // now at or after T: (now - T)[31] = 0
    wire        passed_e = passed | ge_t;                    // step 2.1
    wire        on_time = ~passed_e & ~d_tn[31] & (d_tn[30:9] != 22'd0);   // T - now >= 512

    // the duration d << U (TIME) and S << U (@t+): flat operand select before the unit shifter
    wire        tm_op   = op == OP_TIME;
    wire        sh_imm  = tm_op & instr_c[9];
    wire        sh_x    = tm_op & ~instr_c[9] & (instr_c[2:0] == R_X);
    wire        sh_y    = tm_op & ~instr_c[9] & (instr_c[2:0] == R_Y);
    wire        sh_osr  = tm_op & ~instr_c[9] & (instr_c[2:0] == R_OSR);
    wire [15:0] sh_in   = ({16{~tm_op}} & step_s)
                        | ({16{sh_imm}} & {7'd0, instr_c[8:0]})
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
    wire [31:0] add_a   = tm_op & instr_c[12:10] == 3'd3 ? e_cur
                        : tm_op & (instr_c[12:10] == 3'd2 | instr_c[12:10] == 3'd4) ? now_t : t_cur;
    wire        add_sub = tm_op & instr_c[12:10] == 3'd1;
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
    // time at least (used only when passed_e = 0, so 0 < d_tn <= 2^31): {0, delta} > d_tn
    // 8 nibbles reduced in a 3-level tree (faster than 8-bit bytes, half the area of a bit tree).
    wire [7:0]  cg0 = {{1'b0, delta[30:28]} > d_tn[31:28], delta[27:24] > d_tn[27:24],
                       delta[23:20] > d_tn[23:20], delta[19:16] > d_tn[19:16],
                       delta[15:12] > d_tn[15:12], delta[11:8]  > d_tn[11:8],
                       delta[7:4]   > d_tn[7:4],   delta[3:0]   > d_tn[3:0]};
    wire [7:1]  ce0 = {{1'b0, delta[30:28]} == d_tn[31:28], delta[27:24] == d_tn[27:24],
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
    // registers alone so instr_c[7] selects after the 32-bit subtractors.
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
    wire [15:0] meas = measure(instr_c[7] ? d_nt : d_et, unit);

    // IN @t: s(T) = T rounded up to a clock; e = now - s(T) in clocks
    wire [23:0] s_c     = t_cur[31:8] + {23'd0, t_cur[7:0] != 8'd0};
    wire [23:0] e_c     = now - s_c;
    wire        smp_wait = ~passed_e | e_c == 24'd0 | e_c == 24'd1;
    wire        smp_late = ~(passed_e & e_c == 24'd2);

    // ================================================================== timed outputs
    // Each SM's outputs 0, 1 (its first and second placer, if it owns them), in PIN_MASK; a pin
    // claimed by a higher SM's output is lost (ISA.md, Timed outputs), output 1 over output 0.
    wire [2*NCTX-1:0] tc;                 // configured: enabled, a placer, the pin in PIN_MASK
    wire [2*NCTX-1:0] to;                 // in use
    wire [16*NCTX-1:0] tpm;               // pins on an SM's timed outputs
    genvar kk;
    generate
        for (kk = 0; kk < NCTX; kk = kk + 1) begin : g_to
            wire [12:0] ot = otimed_v[13*kk +: 13];
            wire [15:0] pm = pin_mask_v[16*kk +: 16];
            wire        _unused_ot = &{1'b0, ot[7:5]};
            wire [1:0]  np = {1'b0, h_p0 & o_p0 == kk} + {1'b0, h_p1 & o_p1 == kk};
            assign tc[2*kk]     = ot[4]  & pm[ot[3:0]]  & np != 2'd0;
            assign tc[2*kk + 1] = ot[12] & pm[ot[11:8]] & np == 2'd2;
            reg [1:0] lost;
            integer q;
            always @(*) begin
                lost = 2'd0;
                for (q = kk + 1; q < NCTX; q = q + 1) begin
                    if ((tc[2*q] & otimed_v[13*q +: 4] == ot[3:0]) | (tc[2*q + 1] & otimed_v[13*q + 8 +: 4] == ot[3:0]))
                        lost[0] = 1'b1;
                    if ((tc[2*q] & otimed_v[13*q +: 4] == ot[11:8]) | (tc[2*q + 1] & otimed_v[13*q + 8 +: 4] == ot[11:8]))
                        lost[1] = 1'b1;
                end
            end
            assign to[2*kk + 1] = tc[2*kk + 1] & ~lost[1];
            assign to[2*kk]     = tc[2*kk] & ~lost[0] & ~(to[2*kk + 1] & ot[11:8] == ot[3:0]);   // one per pin
            assign tpm[16*kk +: 16] = (to[2*kk] ? 16'd1 << ot[3:0] : 16'd0) | (to[2*kk + 1] ? 16'd1 << ot[11:8] : 16'd0);
        end
    endgenerate

    // ================================================================== step 2.1: the queues
    // Each SM's timed-write queue pops every clock the SM runs (ts_twq); cur's appends.
    wire [NCTX-1:0]    qb_v, qf_v, pll_v;
    wire [16*NCTX-1:0] om1_v, ov1_v, dm1_v, dv1_v;
    wire [2*NCTX-1:0]  ar_v_v, ar_val_v;
    wire [16*NCTX-1:0] ar_d_v;
    wire        q_busy = qb_v[cur_i];
    wire        q_full = qf_v[cur_i];


    // ================================================================== PAU (cur's view: an SM without it sees it off)
    wire        p_ctl_we, p_tx_push, p_rx_take, p_crc_reset, p_append, p_abort, p_feed;
    wire        p_feed_bit;
    wire        u_tx_on, u_rx_on, u_crc_busy, pau_late;
    wire [12:0] u_status;
    wire [4:0]  u_tx_len, u_rx_len;
    wire [15:0] u_rx_bits;
    wire [31:0] crc;
    wire        uses_a, uses_b;       // the PAU takes its owner's channel A / B events next clock
    wire [1:0]  pair_c  = {gpio_in[in_base + 4'd1], gpio_in[in_base]};
    wire        pau_tx  = own_pau & u_tx_on;
    wire        pau_rx  = own_pau & u_rx_on;
    wire [12:0] pau_status = own_pau ? u_status
                           : {1'b0, pair_c == 2'd3, pair_c == 2'd2, pair_c == 2'd1, pair_c == 2'd0, 8'd0};
    wire [4:0]  tx_len  = own_pau ? u_tx_len : 5'd0;
    wire [4:0]  rx_len  = own_pau ? u_rx_len : 5'd0;
    wire        crc_busy = own_pau & u_crc_busy;
    wire [15:0] rx_bits = u_rx_bits;

    // ================================================================== cur's event channels
    // channel A: the first line cur owns; B: line 1 when it owns both
    reg  [2:0]  en_n0, en_n1;             // the lines' queue lengths
    reg  [31:0] el_t0 [0:3];
    reg  [31:0] el_t1 [0:3];
    reg  [3:0]  el_l0, el_l1;
    wire        ha_c = (h_l0 & o_l0 == cur) | (h_l1 & o_l1 == cur);
    wire        la_c = ~(h_l0 & o_l0 == cur);              // A's line
    wire        hb_c = h_l0 & o_l0 == cur & h_l1 & o_l1 == cur;
    wire [2:0]  ca_n = ~ha_c ? 3'd0 : la_c ? en_n1 : en_n0;
    wire [2:0]  cb_n = hb_c ? en_n1 : 3'd0;
    wire [31:0] ca_t = la_c ? el_t1[0] : el_t0[0];
    wire [31:0] cb_t = el_t1[0];
    wire        ca_l = la_c ? el_l1[0] : el_l0[0];
    wire        cb_l = el_l1[0];

    // ================================================================== conditions
    wire [15:0] sm_status = {2'd0, passed_e, overrun_c, late_c, ev_chan, ev_level, gpio_in != prev_gpio,
                             rx_fifo_full_c, tx_fifo_empty_c, isr_cnt >= push_at, osr_cnt >= pull_at,
                             tmo_flag, x == y, y == 16'd0, x == 16'd0};
    wire [15:0] status_w  = {pau_status[7:0], sm_status[7:0]};
    wire [127:0] sig      = {3'd0, pau_status, sm_status, y, x, peer_irq, peer_irq, irq_c, irq_c, 32'd0};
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
    wire [15:0] isr_sh  = shr16_4(in_shr ? isr : rev16(isr), instr_c[3:0]);
    wire [15:0] isr_sft = n_is_16 ? 16'd0 : (in_shr ? isr_sh : rev16(isr_sh));
    wire [15:0] in_shl  = shl16_4(in_v, n_rem);
    wire [15:0] isr_in  = isr_sft | (in_shr ? in_shl : (in_pau ? rev16(in_shl) : in_v));
    wire [5:0]  isr_sum = isr_cnt + n;
    wire [4:0]  isr_cnt_in = isr_sum > 6'd16 ? 5'd16 : isr_sum[4:0];

    // One rotl16 produces both out_v (low n bits) and osr_out (remaining bits) for both shift dirs
    wire [15:0] osr_rot = rotl16(out_shr ? rev16(osr) : osr, instr_c[3:0]);
    wire [15:0] out_v   = (out_shr ? osr : osr_rot) & m_n;
    wire [15:0] osr_out = out_shr ? rev16(osr_rot & ~m_n) : (osr_rot & ~m_n);
    wire [5:0]  osr_sum = osr_cnt + n;
    wire [4:0]  osr_cnt_out = osr_sum > 6'd16 ? 5'd16 : osr_sum[4:0];
    wire [15:0] tx_bits = (out_shr ? osr : rev16(osr)) & m_n;

    // OUT pin value aligned to out_base: single rotate by out_base + (out_shr ? 0 : n mod 16)
    // matches (out_v << out_base) on every bit inside out_m.
    wire [3:0]  out_pin_sh = out_shr ? out_base : (out_base + instr_c[3:0]);
    wire [15:0] out_pin_v  = rotl16(osr, out_pin_sh);
    wire [15:0] set_pin_v  = shl16_8(imm, set_base);

    // Register-only threshold precomputes for autopush, autopull and PAU queue room checks
    wire        isr_ge_push   = isr_cnt >= push_at;
    wire [4:0]  need_push     = push_at - isr_cnt;
    wire        isr_will_push = isr_ge_push | n_is_16 | (~need_push[4] & (instr_c[3:0] >= need_push[3:0]));
    wire        osr_ge_pull   = osr_cnt >= pull_at;
    wire [4:0]  need_pull     = pull_at - osr_cnt;
    wire        osr_will_pull = osr_ge_pull | n_is_16 | (~need_pull[4] & (instr_c[3:0] >= need_pull[3:0]));
    wire [4:0]  tx_room       = 5'd16 - tx_len;
    wire        tx_no_room    = ~tx_room[4] & (n_is_16 | (tx_room[3:0] < instr_c[3:0]));
    wire        rx_short      = ~rx_len[4]  & (n_is_16 | (rx_len[3:0]  < instr_c[3:0]));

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

    wire [3:0]  feed_r   = (stalled_c & ~retry) ? cnt[3:0] : instr_c[3:0];   // 0: 16
    wire [3:0]  feed_idx = in_shr ? 4'd0 - feed_r : feed_r - 4'd1;

    wire        ph_stall = run_c & stalled_c & ~retry;
    wire        ph_exec  = run_c & (~stalled_c | retry);

    // WAIT event: `after t` drops each watched channel's head if its instant is at or before T,
    // and in a clock that drops one no event is taken. Comparisons are computed from registers
    // alone and selected by the instruction late.
    wire [1:0]  w_ch    = instr_c[9:8];
    wire        w_aft   = instr_c[7];
    /* verilator lint_off UNUSEDSIGNAL */
    wire [31:0] dt_a    = t_cur - ca_t;            // T at or after A's head: bit 31 clear
    wire [31:0] dt_b    = t_cur - cb_t;            // T at or after B's head: bit 31 clear
    /* verilator lint_on UNUSEDSIGNAL */
    wire        has_a   = ca_n != 3'd0;
    wire        has_b   = cb_n != 3'd0;
    wire        st_a    = has_a & ~dt_a[31];          // A's head is at or before T
    wire        st_b    = has_b & ~dt_b[31];          // B's head is at or before T
    wire [31:0] d_ab    = ca_t - cb_t;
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
    wire        set_pin_op    = ph_exec & set_at & (instr_c[10:9] == 2'd0);
    wire        set_pin_ok    = set_pin_op & ~(at_t ? q_full : q_busy);
    wire        alu_pin_op    = ph_exec & (op == OP_ALU) & v_alu & (f_hi[2:1] == 2'd0);
    wire        alu_pin_ok    = alu_pin_op & ~q_busy;

    // Timed-write queue append (only OP_OUT @t or OP_SET @t; op[2] distinguishes SET from OUT)
    wire        tw_ok         = (out_pin_ok | set_pin_ok) & at_t;
    wire        qw            = tw_ok & (on_time | (q_busy & ~strict));   // strict: a late one is dropped
    wire        qw_f          = qw & ~on_time;
    wire        qw_l          = op[2] ? instr_c[8] : instr_c[5];
    wire [15:0] qw_m          = op[2] ? set_mp : out_mp;
    wire [15:0] qw_v          = (op[2] ? set_pin_v : out_pin_v) & qw_m;

    // Immediate (next-edge) instruction pin writes
    wire        imm_go        = ~q_busy & (~at_t | (~on_time & ~strict));
    wire        out_imm       = out_pin_ok & imm_go;
    wire        set_imm       = set_pin_ok & imm_go;
    wire        alu_imm       = alu_pin_ok;
    wire [15:0] imm_m         = alu_imm ? pin_mask : set_imm ? set_mp : out_imm ? out_mp : 16'd0;
    wire [15:0] imm_v         = ~op[2] ? out_pin_v : op[1] ? set_pin_v : alu_r;
    wire        imm_is_d      = (op == OP_SET) ? instr_c[8] : instr_c[5];
    wire [15:0] wo_m          = imm_is_d ? 16'd0 : imm_m;
    wire [15:0] wd_m          = imm_is_d ? imm_m : 16'd0;

    // T update enable
    wire        t_we_time     = v_time
                              & (~instr_c[12] | (~instr_c[11] & ~instr_c[10] & (passed_e | cand_af)));
    wire        t_we_in       = v_in  & ~in_pau & at_t & plus
                              & ~smp_wait & ~(f_auto & isr_will_push & rx_full_c);
    wire        t_we_out      = v_out & at_t & plus & ~(f_hi == R_PINS & pau_tx)
                              & ~(f_auto & osr_ge_pull) & ~q_full;
    wire        t_we_set      = (op == OP_SET) & at_t & plus
                              & ((instr_c[10:8] == 3'd4 & own_pau) | ((instr_c[10:9] == 2'd0) & ~q_full));
    wire        t_we          = ph_exec & (t_we_time | t_we_in | t_we_out | t_we_set);
    wire [31:0] t_d2          = t_we ? t_sum : t_cur;

    // PAU commands
    wire        p_ctl_op      = ph_exec & set_at & (instr_c[10:8] == 3'd4) & own_pau;
    assign      p_ctl_we      = p_ctl_op & ~(strict & pau_late);   // strict: a late TX start is dropped
    assign      p_abort       = ph_exec & is_pau & (instr_c[5:4] == 2'd2);
    assign      p_crc_reset   = ph_exec & is_pau & (instr_c[5:4] == 2'd0) & ~crc_busy;
    assign      p_append      = ph_exec & is_pau & (instr_c[5:4] == 2'd1) & ~crc_busy & (tx_len == 5'd0);
    assign      p_feed        = (ph_stall & is_feed) | (ph_exec & is_feed & ~crc_busy);
    assign      p_tx_push     = ph_exec & v_out & (f_hi == R_PINS) & pau_tx
                              & ~(f_auto & osr_ge_pull) & ~tx_no_room;
    assign      p_rx_take     = ph_exec & v_in & in_pau & ~rx_short;
    assign      p_feed_bit    = isr[feed_idx];

    // FIFO handshakes
    wire        out_stall_any = (f_hi == R_PINS & pau_tx) ? tx_no_room
                              : ((f_hi[2:1] == 2'd0) & (at_t ? q_full : q_busy));
    wire        stall_push    = ph_stall & ~w_event & ~w_cond & ~(is_fifo & instr_c[5])
                              & ~is_irq & ~is_feed;
    wire        tx_can_pop    = run_c & ~tx_empty_c;
    wire        pull_hi       = (instr_c[15:12] == 4'b1100) & (instr_c[11:8] == 4'b0000);
    wire        pull_lo       = (instr_c[7:5] == 3'b011) & (instr_c[2:0] == 3'b000);
    wire        pull_pop      = pull_hi & pull_lo & ((stalled_c & ~retry) | ~instr_c[3] | osr_ge_pull);
    wire        out_pop       = (~stalled_c | retry) & v_out & f_auto
                              & (osr_ge_pull | (~out_stall_any & osr_will_pull));
    assign      tx_pop_c      = tx_can_pop & (pull_pop | out_pop);
    wire        push_exec     = ph_exec & is_fifo & ~instr_c[5] & (~instr_c[3] | isr_ge_push);
    wire        in_push_exec  = ph_exec & v_in & ~(in_pau ? rx_short : (at_t & smp_wait))
                              & f_auto & isr_will_push;
    assign      rx_push_c     = ~rx_full_c & (stall_push | push_exec | in_push_exec);
    assign      rx_data_c     = (ph_exec & (op == OP_IN)) ? isr_in : isr;

    wire        flush_q       = ph_exec & is_fl & instr_c[0];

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

    wire        irq_sel  = instr_c[3] ? peer_irq[instr_c[2:0]] : irq_c[instr_c[2:0]];
    // wait cond until t clears tmo_flag before testing the condition (emu.py _wait): if the slot
    // itself reads sm_status[3] (tmo_flag, 0x63), its pre-polarity bit is 0.
    wire [7:0]  w_cond_b = cond[8*instr_c[1:0] +: 8];
    wire        w_cval   = (instr_c[12] & (w_cond_b[6:0] == 7'h63)) ? w_cond_b[7] : cond_seen[instr_c[1:0]];
    wire        w_met    = w_cval == instr_c[7];
    wire        untimed_busy = q_busy;

    assign peer_idx = instr_c[2:0];
    assign peer_val = ~instr_c[5];

    always @(*) begin
        pc_d = pc_c;  x_d = x;  y_d = y;  isr_d = isr;  osr_d = osr;
        isr_cnt_d = isr_cnt;  osr_cnt_d = osr_cnt;  cnt_d = cnt;
        stalled_d = stalled_c;  retry_d = 1'b0;  tmo_flag_d = tmo_flag;
        irq_d = irq_c;  cond_d = cond;
        e_d = e_cur;  s_d = step_s;  half_d = half;
        late_d = (tw_ok & ~on_time) | (p_ctl_op & pau_late);
        ev_level_d = ev_level;  ev_chan_d = ev_chan;
        peer_we = 1'b0;
        done = 1'b0;
        done_pc = pc_next;

        if (ph_stall) begin
            if (w_event) begin
                if (take_a | take_b) begin
                    e_d = sel_b ? cb_t : ca_t;
                    ev_level_d = sel_b ? cb_l : ca_l;
                    ev_chan_d = sel_b;
                    done = 1'b1;
                end else if (instr_c[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                    done = 1'b1;
                end
            end else if (w_cond) begin
                if (w_met)
                    done = 1'b1;
                else if (instr_c[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                    done = 1'b1;
                end
            end else if (is_fifo & instr_c[5]) begin              // PULL
                if (~tx_empty_c) begin
                    osr_d = tx_data_c;
                    osr_cnt_d = 5'd0;
                    done = 1'b1;
                end
            end else if (is_irq) begin
                done = ~irq_sel;
            end else if (is_feed) begin
                cnt_d = cnt - 5'd1;
                done = cnt == 5'd1;
            end else if (~rx_full_c) begin                        // PUSH, IN autopush
                isr_d = 16'd0;
                isr_cnt_d = 5'd0;
                done = 1'b1;
            end

        end else if (ph_exec) begin
            stalled_d = 1'b0;
            done = 1'b1;
            case (op)
            OP_JMP: if (v_jmp) case (instr_c[12:10])
                3'd0: done_pc = target;
                3'd2: begin
                    if (x != 16'd0) done_pc = target;
                    x_d = x - 16'd1;
                end
                3'd3: begin
                    if (y != 16'd0) done_pc = target;
                    y_d = y - 16'd1;
                end
                default: if (cond_seen[instr_c[11:10]]) done_pc = target;
            endcase

            OP_TIME: if (v_time) case (instr_c[12:10])
                3'd5: half_d = {1'b0, delta};
                3'd6: if (instr_c[3]) y_d = meas; else x_d = meas;
                3'd7: s_d = sh_in;
                default: ;
            endcase

            OP_IN: if (v_in) begin
                if (in_pau & rx_short) begin
                    retry_d = 1'b1;
                end else if (~in_pau & at_t & (smp_wait
                             | (f_auto & isr_will_push & rx_full_c))) begin
                    retry_d = 1'b1;                             // the sample is not through yet
                end else begin
                    if (~in_pau & at_t)
                        late_d = late_d | smp_late;
                    isr_d = isr_in;
                    isr_cnt_d = isr_cnt_in;
                    if (f_auto & isr_will_push) begin
                        if (~rx_full_c) begin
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
                    if (~tx_empty_c) begin
                        osr_d = tx_data_c;
                        osr_cnt_d = 5'd0;
                    end
                    retry_d = 1'b1;
                end else if (out_stall_any) begin
                    retry_d = 1'b1;
                end else begin
                    osr_d = osr_out;
                    osr_cnt_d = osr_cnt_out;
                    if (f_auto & osr_will_pull & ~tx_empty_c) begin
                        osr_d = tx_data_c;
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
                if (instr_c[12]) tmo_flag_d = 1'b0;
                if (take_a | take_b) begin
                    e_d = sel_b ? cb_t : ca_t;
                    ev_level_d = sel_b ? cb_l : ca_l;
                    ev_chan_d = sel_b;
                end else if (instr_c[12] & passed_e) begin
                    tmo_flag_d = 1'b1;
                end else begin
                    stalled_d = 1'b1;
                    done = 1'b0;
                end
            end else if (w_cond) begin
                if (instr_c[12]) tmo_flag_d = 1'b0;
                if (w_met) ;
                else if (instr_c[12] & passed_e) tmo_flag_d = 1'b1;
                else begin
                    stalled_d = 1'b1;
                    done = 1'b0;
                end
            end

            default: begin                                      // OP_CTRL, OP_SET
                if (is_irq) begin
                    if (instr_c[3])
                        peer_we = 1'b1;
                    else
                        irq_d[instr_c[2:0]] = ~instr_c[5];
                    if (instr_c[4] & ~instr_c[5]) begin
                        stalled_d = 1'b1;
                        done = 1'b0;
                    end
                end else if (is_fifo) begin
                    if (instr_c[5]) begin                         // PULL
                        if (instr_c[3] & ~osr_ge_pull) begin
                        end else if (~tx_empty_c) begin
                            osr_d = tx_data_c;
                            osr_cnt_d = 5'd0;
                        end else if (~instr_c[4]) begin
                            osr_d = x;
                            osr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;
                            done = 1'b0;
                        end
                    end else begin                              // PUSH
                        if (instr_c[3] & ~isr_ge_push) begin
                        end else if (~rx_full_c | ~instr_c[4]) begin
                            isr_d = 16'd0;
                            isr_cnt_d = 5'd0;
                        end else begin
                            stalled_d = 1'b1;
                            done = 1'b0;
                        end
                    end
                end else if (is_pau) begin
                    case (instr_c[5:4])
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
                    case (instr_c[10:8])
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

    // ================================================================== the PAU (one, for its owner)
    // It runs every clock its owner runs; the instruction's commands reach it in the owner's
    // slots (own_pau gates them). Its pins, timed pins and configuration are its owner's.
    wire [1:0]  pd_on;
    wire [15:0] pm_o     = pin_mask_v[16*o_pau +: 16];
    wire [3:0]  ob_o     = out_base_v[4*o_pau +: 4];
    wire [1:0]  pau_pin_en = {pm_o[ob_o + 4'd1], pm_o[ob_o]};
    assign pau_on  = pd_on & pau_pin_en;
    assign pau_pin = ob_o;

    // the PAU's channels A and B are its owner's lines: their deliveries of this clock
    wire        pa_h  = (h_l0 & o_l0 == o_pau) | (h_l1 & o_l1 == o_pau);     // A has a line
    wire        pa_l  = ~(h_l0 & o_l0 == o_pau);                             // A's line
    wire        pb_h  = h_l0 & o_l0 == o_pau & h_l1 & o_l1 == o_pau;
    wire [31:0] ev_t0 = ev_t[31:0],   ev_t1 = ev_t[63:32];
    wire [31:0] ev_t2 = ev_t[95:64],  ev_t3 = ev_t[127:96];
    reg  [3:0]  pev_v, pev_l;           // this clock's deliveries, for the PAU: A0, A1, B0, B1
    reg         pev_a_lvl;              // channel A level before this clock's deliveries
    reg  [31:0] pev_t [0:3];
    wire        pau_go = h_pau & run[o_pau_i];

    pau u_pau (
        .clk        (clk),
        .rst_n      (rst_n),
        .reset      (reset[o_pau_i]),
        .run        (pau_go),
        .now        (now),
        .code       (p_code_v[16*o_pau +: 16]),
        .mode       (p_mode_v[12*o_pau +: 12]),
        .run_len    (p_run_v[2*o_pau +: 2]),
        .crc_cfg    (crc_cfg_v[7*o_pau +: 7]),
        .crc_poly   (crc_poly_v[32*o_pau +: 32]),
        .crc_res    (crc_res_v[32*o_pau +: 32]),
        .half       (half_v[32*o_pau +: 32]),
        .in_base    (in_base_v[4*o_pau +: 4]),
        .out_base   (ob_o),
        .gpio_in    (gpio_in),
        .timed      (tpm[16*o_pau +: 16]),
        .pin_en     (pau_pin_en),
        .t_cur      (t_cur),
        .on_time    (on_time),
        .ctl_we     (p_ctl_we),
        .ctl_val    (imm),
        .ctl_at_t   (at_t),
        .pin_now    (latch_out[ob_o]),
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
        .tx_on      (u_tx_on),
        .rx_on      (u_rx_on),
        .uses_a     (uses_a),
        .uses_b     (uses_b),
        .late       (pau_late),
        .status     (u_status),
        .tx_len     (u_tx_len),
        .rx_len     (u_rx_len),
        .crc_busy   (u_crc_busy),
        .rx_bits    (u_rx_bits),
        .pin_on     (pd_on),
        .pin_val    (pau_val),
        .pin_d      (pau_d),
        .pin_hit    (pau_hit),
        .crc        (crc)
    );

    // ================================================================== the lines' event queues
    // Line l's queue is its owner's channel (line 0: A; line 1: B when the owner has line 0,
    // else A). The owner's WAIT pops it, its FLUSH clears it, its RESET empties it before the
    // events due next clock enter; a line the PAU uses passes its events to the PAU instead.
    wire        a_pop  = ~reset[cur_i] & run_c & w_event & (drop_a | take_a);
    wire        b_pop  = ~reset[cur_i] & run_c & w_event & (drop_b | take_b);
    wire        a_clr  = ~reset[cur_i] & ph_exec & is_fl & instr_c[1];
    wire        b_clr  = ~reset[cur_i] & ph_exec & is_fl & instr_c[2];
    wire [1:0]  l_pop  = {(a_pop & ha_c & la_c) | (b_pop & hb_c), a_pop & ha_c & ~la_c};
    wire [1:0]  l_clr  = {(a_clr & ha_c & la_c) | (b_clr & hb_c), a_clr & ha_c & ~la_c};
    wire [1:0]  l_rst  = {h_l1 & reset[o_l1_i], h_l0 & reset[o_l0_i]};
    wire [1:0]  l_pau  = {h_pau & h_l1 & o_l1 == o_pau & (j_l1 ? uses_b : uses_a),
                          h_pau & h_l0 & o_l0 == o_pau & uses_a};
    wire [1:0]  l_en   = {h_l1 & rcv[o_l1_i] & ~l_pau[1], h_l0 & rcv[o_l0_i] & ~l_pau[0]};
    wire [1:0]  l_ovr;
    wire [5:0]  l_n2;
    wire [7:0]  l_w0, l_w1;               // [4 l + j]: entry j takes the line's first / second event
    genvar l;
    generate
        for (l = 0; l < 2; l = l + 1) begin : g_ln
            wire [2:0]  ln   = l ? en_n1 : en_n0;
            wire        e0   = ev_v[2*l], e1 = ev_v[2*l + 1];
            // ln decoded once to one-hot (bp == j is en[j+1], bn+1 == j is en[j-1])
            wire [2:0]  bn   = l_rst[l] ? 3'd0 : ln;
            wire [4:0]  enx  = {bn == 3'd4, bn == 3'd3, bn == 3'd2, bn == 3'd1, bn == 3'd0};
            wire [3:0]  em1  = {enx[2:0], 1'b0};
            wire [3:0]  ep0  = {enx[3:1], 1'b0};
            genvar j;
            for (j = 0; j < 4; j = j + 1) begin : g_w
                wire w0_n = e0 & enx[j];
                wire w0_p = e0 & enx[j + 1];
                wire w0_c = e0 & (j == 0);
                wire w1_n = e1 & (e0 ? em1[j] : enx[j]);
                wire w1_p = e1 & (e0 ? ep0[j] : enx[j + 1]);
                wire w1_c = e1 & (e0 ? (j == 1) : (j == 0));
                assign l_w0[4*l + j] = l_en[l] & (l_pop[l] ? w0_p : l_clr[l] ? w0_c : w0_n);
                assign l_w1[4*l + j] = l_en[l] & (l_pop[l] ? w1_p : l_clr[l] ? w1_c : w1_n);
            end
            wire [2:0]  base = l_clr[l] ? 3'd0 : l_pop[l] ? (ln - 3'd1) : bn;
            wire        i0   = l_en[l] & e0, i1 = l_en[l] & e1;
            wire [2:0]  n1   = base + {2'd0, i0 & base != 3'd4};
            assign l_n2[3*l +: 3] = n1 + {2'd0, i1 & n1 != 3'd4};
            assign l_ovr[l] = (i0 & base == 3'd4) | (i1 & n1 == 3'd4);
        end
    endgenerate

    // ================================================================== the SMs' banks
    wire [15:0] lead_x = d_tn[31] ? 16'd0 : d_tn[30:24] != 7'd0 ? 16'hFFFF : d_tn[23:8];
    wire [7:0]  peer_tg = {30'd0, peer} < NCTX && run_c && peer_we ? 8'd1 << peer : 8'd0;   // cur's peer write
    wire [16*NCTX-1:0] hr_v;
    genvar c;
    generate
        for (c = 0; c < NCTX; c = c + 1) begin : g_c
            wire        wr   = run_c & cur == c;            // c issues: its registers take the exec's
            wire        hw   = h_we & h_sm == c;
            wire        stp  = ~en[c];
            reg  [7:0]  wrap_bot_r, wrap_top_r;
            reg  [3:0]  in_base_r, out_base_r, set_base_r, push_thr_r, pull_thr_r, unit_r;
            reg  [2:0]  set_count_r;
            reg  [15:0] pin_mask_r, p_code_r;
            reg         in_shr_r, out_shr_r, strict_r;
            reg  [31:0] cond_cfg_r, crc_poly_r, crc_res_r, half_r;
            reg  [11:0] p_mode_r;
            reg  [1:0]  p_run_r;
            reg  [6:0]  crc_cfg_r;
            reg  [9:0]  irq_mask_q;
            reg  [4:0]  fifo_split_q;
            reg  [12:0] tpins_r, otimed_r;
            reg  [8:0]  share_r;

            reg  [7:0]  pc_q, irq_q;
            reg  [15:0] x_r, y_r, isr_r, osr_r, prev_gpio_r, step_s_r, lead_r;
            reg  [4:0]  isr_cnt_r, osr_cnt_r, cnt_r;
            reg         stalled_q, retry_r, tmo_flag_r, ev_level_r, ev_chan_r, passed_r, late_q, overrun_q;
            reg  [31:0] cond_r, t_cur_r, e_cur_r;
            reg  [8:0]  qmax_r;

            assign {wrap_bot_v[8*c +: 8], wrap_top_v[8*c +: 8], in_base_v[4*c +: 4], out_base_v[4*c +: 4]}
                 = {wrap_bot_r, wrap_top_r, in_base_r, out_base_r};
            assign {set_base_v[4*c +: 4], set_count_v[3*c +: 3], pin_mask_v[16*c +: 16], in_shr_v[c]}
                 = {set_base_r, set_count_r, pin_mask_r, in_shr_r};
            assign {out_shr_v[c], strict_v[c], push_thr_v[4*c +: 4], pull_thr_v[4*c +: 4]}
                 = {out_shr_r, strict_r, push_thr_r, pull_thr_r};
            assign {cond_cfg_v[32*c +: 32], p_mode_v[12*c +: 12], p_code_v[16*c +: 16], p_run_v[2*c +: 2]}
                 = {cond_cfg_r, p_mode_r, p_code_r, p_run_r};
            assign {crc_cfg_v[7*c +: 7], crc_poly_v[32*c +: 32], crc_res_v[32*c +: 32]}
                 = {crc_cfg_r, crc_poly_r, crc_res_r};
            assign {irq_mask_r_v[10*c +: 10], fifo_split_r_v[5*c +: 5], unit_v[4*c +: 4]}
                 = {irq_mask_q, fifo_split_q, unit_r};
            assign {tpins_v[13*c +: 13], otimed_v[13*c +: 13], half_v[32*c +: 32], share_v[9*c +: 9]}
                 = {tpins_r, otimed_r, half_r, share_r};
            assign {pc_r_v[8*c +: 8], x_v[16*c +: 16], y_v[16*c +: 16], isr_v[16*c +: 16], osr_v[16*c +: 16]}
                 = {pc_q, x_r, y_r, isr_r, osr_r};
            assign {isr_cnt_v[5*c +: 5], osr_cnt_v[5*c +: 5], cnt_v[5*c +: 5], stalled_r_v[c], retry_v[c]}
                 = {isr_cnt_r, osr_cnt_r, cnt_r, stalled_q, retry_r};
            assign {tmo_flag_v[c], ev_level_v[c], ev_chan_v[c], cond_v[32*c +: 32], prev_gpio_v[16*c +: 16]}
                 = {tmo_flag_r, ev_level_r, ev_chan_r, cond_r, prev_gpio_r};
            assign {t_cur_v[32*c +: 32], e_cur_v[32*c +: 32], step_s_v[16*c +: 16], passed_v[c]}
                 = {t_cur_r, e_cur_r, step_s_r, passed_r};
            assign {late_r_v[c], overrun_r_v[c], irq_r_v[8*c +: 8], lead_v[16*c +: 16], qmax_v[9*c +: 9]}
                 = {late_q, overrun_q, irq_q, lead_r, qmax_r};
            assign irq_mask[10*c +: 10]  = irq_mask_q;
            assign fifo_split[5*c +: 5]  = fifo_split_q;
            assign pc[8*c +: 8]          = pc_q;
            assign stalled[c]            = stalled_q;
            assign late[c]               = late_q;
            assign overrun[c]            = overrun_q;
            assign irq[8*c +: 8]         = irq_q;
            assign imem_addr[8*c +: 8]   = (!rst_n | reset[c]) ? 8'd0
                                         : (hw & stp & h_addr == 6'h11) ? h_wdata[7:0] : wr ? pc_d : pc_q;
            assign turn[c]               = wr;
            assign tx_pop[c]             = wr & tx_pop_c;
            assign rx_push[c]            = wr & rx_push_c;
            assign rx_data[16*c +: 16]   = rx_data_c;

            // the timed-write queue, its pops every clock the SM runs
            wire [2:0] qn;
            ts_twq u_q (
                .clk     (clk),
                .rst_n   (rst_n),
                .reset   (reset[c]),
                .run     (run[c]),
                .now_n   (now_n),
                .strict  (strict_r),
                .ot      (otimed_r),
                .to      (to[2*c +: 2]),
                .tpm     (tpm[16*c +: 16]),
                .flush   (wr & flush_q),
                .qw      (wr & qw),
                .qw_t    (t_cur),
                .qw_on   (on_time),
                .qw_l    (qw_l),
                .qw_f    (qw_f),
                .qw_m    (qw_m),
                .qw_v    (qw_v),
                .busy    (qb_v[c]),
                .full    (qf_v[c]),
                .n       (qn),
                .pl_late (pll_v[c]),
                .om      (om1_v[16*c +: 16]),
                .ov      (ov1_v[16*c +: 16]),
                .dm      (dm1_v[16*c +: 16]),
                .dv      (dv1_v[16*c +: 16]),
                .ar_v    (ar_v_v[2*c +: 2]),
                .ar_val  (ar_val_v[2*c +: 2]),
                .ar_d    (ar_d_v[16*c +: 16])
            );

            // the SM's writes at the next edge: deferred and its queue's, then the instruction's
            wire [15:0] wo = wr ? wo_m : 16'd0;
            wire [15:0] wd = wr ? wd_m : 16'd0;
            assign out_we[16*c +: 16]  = run[c] ? om1_v[16*c +: 16] | wo : 16'd0;
            assign out_val[16*c +: 16] = (ov1_v[16*c +: 16] & ~wo) | (imm_v & wo);
            assign dir_we[16*c +: 16]  = run[c] ? dm1_v[16*c +: 16] | wd : 16'd0;
            assign dir_val[16*c +: 16] = (dv1_v[16*c +: 16] & ~wd) | (imm_v & wd);

            // its channels' queue lengths (QMAX), its lines' overruns
            wire        oa   = (h_l0 & o_l0 == c) | (h_l1 & o_l1 == c);
            wire        a1   = ~(h_l0 & o_l0 == c);
            wire        ob   = h_l0 & o_l0 == c & h_l1 & o_l1 == c;
            wire [2:0]  na   = ~oa ? 3'd0 : a1 ? en_n1 : en_n0;
            wire [2:0]  nb   = ob ? en_n1 : 3'd0;
            wire        ovr  = (h_l0 & o_l0 == c & l_ovr[0]) | (h_l1 & o_l1 == c & l_ovr[1]);

            // SM status [7:0] and the host's view of its registers (status_w for cur alone)
            wire [4:0]  pu_at = {push_thr_r == 4'd0, push_thr_r};
            wire [4:0]  pl_at = {pull_thr_r == 4'd0, pull_thr_r};
            wire        own   = h_pau & o_pau == c;
            wire [7:0]  st8   = {rx_fifo_full[c], tx_fifo_empty[c], isr_cnt_r >= pu_at, osr_cnt_r >= pl_at,
                                 tmo_flag_r, x_r == y_r, y_r == 16'd0, x_r == 16'd0};
            wire [3:0]  ib1   = in_base_r + 4'd1;
            wire [1:0]  pr    = {gpio_in[ib1], gpio_in[in_base_r]};
            wire [12:0] pst   = own ? u_status
                              : {1'b0, pr == 2'd3, pr == 2'd2, pr == 2'd1, pr == 2'd0, 8'd0};
            wire        _unused_pst = &{1'b0, pst[12:8]};
            reg  [15:0] hr;
            always @(*) begin
                case (h_addr)
                    6'h01: hr = {wrap_top_r, wrap_bot_r};
                    6'h03: hr = {1'b0, set_count_r, set_base_r, out_base_r, in_base_r};
                    6'h04: hr = pin_mask_r;
                    6'h05: hr = {pull_thr_r, push_thr_r, 5'd0, strict_r, out_shr_r, in_shr_r};
                    6'h08: hr = cond_cfg_r[15:0];
                    6'h09: hr = cond_cfg_r[31:16];
                    6'h0A: hr = {4'd0, p_mode_r};
                    6'h0B: hr = {9'd0, crc_cfg_r};
                    6'h0C: hr = crc_poly_r[15:0];
                    6'h0D: hr = crc_poly_r[31:16];
                    6'h0E: hr = crc_res_r[15:0];
                    6'h0F: hr = crc_res_r[31:16];
                    6'h10: hr = {8'd0, irq_q};
                    6'h11: hr = {8'd0, pc_q};
                    6'h12: hr = x_r;
                    6'h13: hr = y_r;
                    6'h14: hr = isr_r;
                    6'h15: hr = osr_r;
                    6'h16: hr = {3'd0, osr_cnt_r, 3'd0, isr_cnt_r};
                    6'h17: hr = cond_r[15:0];
                    6'h18: hr = cond_r[31:16];
                    6'h19: hr = own ? crc[15:0] : 16'd0;
                    6'h1A: hr = own ? crc[31:16] : 16'd0;
                    6'h1B: hr = {pst[7:0], st8};
                    6'h1D: hr = {6'd0, irq_mask_q};
                    6'h30: hr = p_code_r;
                    6'h31: hr = {14'd0, p_run_r};
                    6'h32: hr = {11'd0, fifo_split_q};
                    6'h33: hr = {12'd0, unit_r};
                    6'h34: hr = {3'd0, tpins_r};
                    6'h35: hr = {3'd0, otimed_r};
                    6'h36: hr = half_r[15:0];
                    6'h37: hr = half_r[31:16];
                    6'h38: hr = t_cur_r[15:0];
                    6'h39: hr = t_cur_r[31:16];
                    6'h3A: hr = e_cur_r[15:0];
                    6'h3B: hr = e_cur_r[31:16];
                    6'h3C: hr = {7'd0, share_r};
                    6'h3D: hr = lead_r;
                    6'h3E: hr = {5'd0, qmax_r[8:6], 1'b0, qmax_r[5:3], 1'b0, qmax_r[2:0]};
                    default: hr = 16'd0;
                endcase
            end
            assign hr_v[16*c +: 16] = hr;

            // IRQ flags at the clock end: the SM's write, its peer's, then the host's (clear, set)
            wire [7:0] irq_run  = wr ? irq_d : irq_q;
            wire       in_we    = peer_tg[c] & (cur ^ 2'd1) == c;
            wire [7:0] irq_peer = in_we ? (irq_run & ~(8'd1 << peer_idx)) | ({7'd0, peer_val} << peer_idx) : irq_run;
            wire [7:0] irq_host = (hw & h_addr == 6'h10) ? (irq_peer & ~h_wdata[7:0]) | h_wdata[15:8] : irq_peer;
            wire [4:0] hcnt_i   = h_wdata[4:0] > 5'd16 ? 5'd16 : h_wdata[4:0];
            wire [4:0] hcnt_o   = h_wdata[12:8] > 5'd16 ? 5'd16 : h_wdata[12:8];
            wire [2:0] qm_t     = qmax_r[2:0] > qn ? qmax_r[2:0] : qn;
            wire [2:0] qm_a     = qmax_r[5:3] > na ? qmax_r[5:3] : na;
            wire [2:0] qm_b     = qmax_r[8:6] > nb ? qmax_r[8:6] : nb;

            always @(posedge clk) begin
                if (!rst_n) begin
                    wrap_bot_r <= 8'd0;   wrap_top_r <= 8'd255;
                    in_base_r <= 4'd0;    out_base_r <= 4'd0;  set_base_r <= 4'd0;  set_count_r <= 3'd5;
                    pin_mask_r <= 16'hFFFF;
                    in_shr_r <= 1'b1;     out_shr_r <= 1'b1;   strict_r <= 1'b0;
                    push_thr_r <= 4'd0;   pull_thr_r <= 4'd0;
                    cond_cfg_r <= 32'hE400_6160;
                    p_mode_r <= 12'd0;    p_code_r <= 16'h00FA;    p_run_r <= 2'd0;
                    fifo_split_q <= 5'd0;
                    crc_cfg_r <= 7'd0;  crc_poly_r <= 32'd0;  crc_res_r <= 32'd0;
                    irq_mask_q <= 10'h0FF;
                    unit_r <= 4'd0;  tpins_r <= 13'd0;  otimed_r <= 13'd0;  half_r <= 32'd256;
                    share_r <= c == 0 ? 9'h1FF : 9'h000;
                end else begin
                    if (wr) half_r <= half_d;
                    if (hw) begin
                        case (h_addr)
                            6'h01: {wrap_top_r, wrap_bot_r} <= h_wdata;
                            6'h03: {set_count_r, set_base_r, out_base_r, in_base_r} <= h_wdata[14:0];
                            6'h04: pin_mask_r <= h_wdata;
                            6'h05: {pull_thr_r, push_thr_r, strict_r, out_shr_r, in_shr_r}
                                   <= {h_wdata[15:8], h_wdata[2:0]};
                            6'h07: cond_cfg_r[8*h_wdata[9:8] +: 8] <= h_wdata[7:0];
                            6'h0A: p_mode_r <= h_wdata[11:0];
                            6'h0B: crc_cfg_r <= h_wdata[6:0];
                            6'h0C: crc_poly_r[15:0] <= h_wdata;
                            6'h0D: crc_poly_r[31:16] <= h_wdata;
                            6'h0E: crc_res_r[15:0] <= h_wdata;
                            6'h0F: crc_res_r[31:16] <= h_wdata;
                            6'h1D: irq_mask_q <= h_wdata[9:0];
                            6'h30: p_code_r <= h_wdata;
                            6'h31: p_run_r <= h_wdata[1:0];
                            6'h32: fifo_split_q <= h_wdata[4:0];
                            6'h33: unit_r <= h_wdata[3:0];
                            6'h34: tpins_r <= {h_wdata[12:8], 3'd0, h_wdata[4:0]};
                            6'h35: otimed_r <= {h_wdata[12:8], 3'd0, h_wdata[4:0]};
                            6'h36: half_r[15:0] <= h_wdata;
                            6'h37: half_r[31:16] <= h_wdata;
                            6'h3C: share_r <= h_wdata[8:0];
                            default: ;
                        endcase
                    end
                end

                if (!rst_n || reset[c]) begin
                    pc_q <= 8'd0;
                    x_r <= 16'd0;        y_r <= 16'd0;        isr_r <= 16'd0;      osr_r <= 16'd0;
                    isr_cnt_r <= 5'd0;   osr_cnt_r <= 5'd16;
                    cnt_r <= 5'd0;       stalled_q <= 1'b0;   retry_r <= 1'b0;
                    tmo_flag_r <= 1'b0;  ev_level_r <= 1'b0;  ev_chan_r <= 1'b0;
                    irq_q <= 8'd0;
                    t_cur_r <= 32'd0;    e_cur_r <= 32'd0;    step_s_r <= 16'd0;   passed_r <= 1'b1;
                    late_q <= 1'b0;      overrun_q <= 1'b0;
                    lead_r <= 16'hFFFF;  qmax_r <= 9'd0;
                    if (!rst_n) begin
                        cond_r <= 32'hE400_6160;
                        prev_gpio_r <= 16'd0;
                    end else begin
                        cond_r <= cond_cfg_r;
                        prev_gpio_r <= gpio_in;
                    end
                end else begin
                    if (wr) begin
                        {pc_q, x_r, y_r, isr_r, osr_r} <= {pc_d, x_d, y_d, isr_d, osr_d};
                        {isr_cnt_r, osr_cnt_r, cnt_r} <= {isr_cnt_d, osr_cnt_d, cnt_d};
                        {stalled_q, retry_r, tmo_flag_r} <= {stalled_d, retry_d, tmo_flag_d};
                        cond_r <= cond_d;
                        prev_gpio_r <= gpio_in;
                        t_cur_r <= t_d2;   e_cur_r <= e_d;   step_s_r <= s_d;
                        passed_r <= t_we ? 1'b0 : passed_e;
                        ev_level_r <= ev_level_d;   ev_chan_r <= ev_chan_d;
                        if (tw_ok && lead_x < lead_r) lead_r <= lead_x;
                    end
                    late_q <= late_q | (run[c] & pll_v[c]) | (wr & late_d);
                    if (run[c]) qmax_r <= {qm_b, qm_a, qm_t};
                    overrun_q <= overrun_q | ovr;
                    irq_q <= irq_host;
                    if (hw & stp) begin
                        case (h_addr)
                            6'h11: pc_q <= h_wdata[7:0];
                            6'h12: x_r <= h_wdata;
                            6'h13: y_r <= h_wdata;
                            6'h14: isr_r <= h_wdata;
                            6'h15: osr_r <= h_wdata;
                            6'h16: {osr_cnt_r, isr_cnt_r} <= {hcnt_o, hcnt_i};
                            6'h38: begin t_cur_r[15:0] <= h_wdata;  passed_r <= 1'b0; end
                            6'h39: begin t_cur_r[31:16] <= h_wdata; passed_r <= 1'b0; end
                            default: ;
                        endcase
                    end
                end
            end
        end
    endgenerate
    assign h_rdata = hr_v[16*h_sm +: 16];


    // ================================================================== placers and lines
    // placer 0 is its owner's output 0; placer 1 its owner's output j_p1. A line watches its
    // owner's channel: line 0 channel A, line 1 channel j_l1.
    wire [12:0] ot_p0 = otimed_v[13*o_p0 +: 13];
    wire [12:0] ot_p1 = otimed_v[13*o_p1 +: 13];
    assign te_we   = {h_p1 & run[o_p1_i] & ar_v_v[2*o_p1 + j_p1], h_p0 & run[o_p0_i] & ar_v_v[2*o_p0]};
    assign te_val  = {ar_val_v[2*o_p1 + j_p1], ar_val_v[2*o_p0]};
    assign te_d    = {ar_d_v[16*o_p1 + 8*j_p1 +: 8], ar_d_v[16*o_p0 +: 8]};
    assign pl_on   = {h_p1 & to[2*o_p1 + j_p1], h_p0 & to[2*o_p0]};
    assign pl_pin  = {j_p1 ? ot_p1[11:8] : ot_p1[3:0], ot_p0[3:0]};
    wire [12:0] tp_l0 = tpins_v[13*o_l0 +: 13];
    wire [12:0] tp_l1 = tpins_v[13*o_l1 +: 13];
    assign tk_pin  = {h_l1 & (j_l1 ? tp_l1[12] : tp_l1[4]), j_l1 ? tp_l1[11:8] : tp_l1[3:0],
                      h_l0 & tp_l0[4], tp_l0[3:0]};

    // ================================================================== the lines and the PAU's deliveries
    integer i2;
    always @(posedge clk) begin
        if (!rst_n) begin
            en_n0 <= 3'd0;  en_n1 <= 3'd0;
        end else begin
            for (i2 = 0; i2 < 3; i2 = i2 + 1) begin
                if (l_w1[i2])         begin el_t0[i2] <= ev_t1;        el_l0[i2] <= ev_l[1];      end
                else if (l_w0[i2])    begin el_t0[i2] <= ev_t0;        el_l0[i2] <= ev_l[0];      end
                else if (l_pop[0])    begin el_t0[i2] <= el_t0[i2+1];  el_l0[i2] <= el_l0[i2+1];  end
                if (l_w1[4 + i2])     begin el_t1[i2] <= ev_t3;        el_l1[i2] <= ev_l[3];      end
                else if (l_w0[4 + i2]) begin el_t1[i2] <= ev_t2;       el_l1[i2] <= ev_l[2];      end
                else if (l_pop[1])    begin el_t1[i2] <= el_t1[i2+1];  el_l1[i2] <= el_l1[i2+1];  end
            end
            if (l_w1[3])      begin el_t0[3] <= ev_t1; el_l0[3] <= ev_l[1]; end
            else if (l_w0[3]) begin el_t0[3] <= ev_t0; el_l0[3] <= ev_l[0]; end
            if (l_w1[7])      begin el_t1[3] <= ev_t3; el_l1[3] <= ev_l[3]; end
            else if (l_w0[7]) begin el_t1[3] <= ev_t2; el_l1[3] <= ev_l[2]; end
            en_n0 <= l_n2[2:0];  en_n1 <= l_n2[5:3];
        end

        // the deliveries of next clock on the PAU's channels (all of them: it tracks A's level)
        pev_v     <= rcv[o_pau_i] ? {pb_h ? ev_v[3:2] : 2'd0, ~pa_h ? 2'd0 : pa_l ? ev_v[3:2] : ev_v[1:0]} : 4'd0;
        pev_l     <= {ev_l[3:2], pa_l ? ev_l[3:2] : ev_l[1:0]};
        pev_a_lvl <= !rst_n ? 1'b0 : pa_h & (pa_l ? ev_lvl[1] : ev_lvl[0]);
        pev_t[0]  <= pa_l ? ev_t2 : ev_t0;
        pev_t[1]  <= pa_l ? ev_t3 : ev_t1;
        pev_t[2]  <= ev_t2;
        pev_t[3]  <= ev_t3;
    end

    // bits the decode or the arithmetic drops by design
    wire _unused = &{1'b0, qmax, lead, cond_cfg_v, irq_mask_r_v, fifo_split_r_v, peer_tg, ot_p0[12:4],
                     ot_p1[12], ot_p1[7:4], tp_l0[12:5], tp_l1[7:5]};

`ifdef FORMAL
    // the properties of the proof being run: test/formal/<proof>.vh, read as ts_sm_props.vh
    `include "ts_sm_props.vh"
`endif

endmodule


// ts_twq: one SM's timed-write queue (ISA.md, Timed writes and their queue): 4 entries of
// {instant, latch (0 out, 1 dir), mask, value, forced late}. Every clock the SM runs (run) it pops
// the consecutive entries due in the next clock [now + 256, now + 512), as emu.py
// _pop_tw_queue: a late one (forced, or its instant past) alone, at the next edge, or dropped
// (strict). In the SM's slots it is flushed (FLUSH) and takes the instruction's entry (qw).
module ts_twq (
    input  wire        clk,
    input  wire        rst_n,
    input  wire        reset,         // CTRL.RESET, at the end of this clock
    input  wire        run,
    input  wire [23:0] now_n,         // now + 1
    input  wire        strict,        // MISC[2]
    input  wire [12:0] ot,            // OUT_TIMED
    input  wire [1:0]  to,            // the SM's timed outputs in use
    input  wire [15:0] tpm,           // their pins
    input  wire        flush,
    input  wire        qw,            // an entry from the instruction
    input  wire [31:0] qw_t,          // its instant, T
    input  wire        qw_on,         // T is on time
    input  wire        qw_l,
    input  wire        qw_f,
    input  wire [15:0] qw_m,
    input  wire [15:0] qw_v,
    output wire        busy,          // entries left: untimed writes wait
    output wire        full,
    output wire [2:0]  n,             // entries at the clock start
    output reg         pl_late,       // a late head, or a second edge on an output: waits / dropped
    output wire [15:0] om,            // the latch writes at the next edge: deferred, then the pops'
    output wire [15:0] ov,
    output wire [15:0] dm,
    output wire [15:0] dv,
    output reg  [1:0]  ar_v,          // the timed outputs' edges in the next clock
    output reg  [1:0]  ar_val,
    output wire [15:0] ar_d           // their delays, [8 j +: 8]
);
    reg  [31:0] q_t   [0:3];
    reg  [3:0]  q_l, q_f;
    reg  [3:0]  q_c;                  // the entry's T[31:8] is its predecessor's, and it is not forced
    wire        _unused = &{1'b0, ot[12], ot[7:4]};
    reg  [15:0] q_m   [0:3];
    reg  [15:0] q_v   [0:3];
    reg  [2:0]  q_n;
    reg  [15:0] nx_om, nx_ov, nx_dm, nx_dv;   // writes deferred to the next rising edge
    reg         h_late;

    // Only the head compares its instant with now: an entry after a due one is due exactly when
    // it shares its clock (q_c, found when it was queued), else it is late or later and the pops
    // stop. The head is late (forced, or its clock T[31:8] before now + 1) only from the clock it
    // becomes the head (a due head pops): h_late is found a clock ahead, for the next head. The
    // rest is parallel, every term from registers: which entries are due, which touch a timed
    // output, and which pairs would place two edges on one output this clock.
    wire [3:0]  q_vld  = {q_n > 3'd3, q_n > 3'd2, q_n > 3'd1, q_n > 3'd0};
    wire [3:0]  q_due  = {q_c[3:1], q_t[0][31:8] == now_n & ~h_late} & q_vld;
    wire        lp     = q_vld[0] & h_late;                     // the late head pops alone
    reg  [3:0]  raw_tch0, raw_tch1, cfl0, cfl1;
    reg  [3:0]  tch0, tch1, cfl, pr;                            // touches output 0 / 1, conflict, pops
    reg         cdrop;                                          // strict: the conflicting one, dropped
    reg  [2:0]  npop;
    reg  [15:0] pp_om, pp_ov, pp_dm, pp_dv;        // the pops' writes at the next edge
    reg  [15:0] pn_om, pn_ov, pn_dm, pn_dv;        // and those rounded up to the edge after
    reg  [7:0]  ar_d0, ar_d1;
    reg  [15:0] q_pm;
    integer i, k2;
    always @(*) begin
        for (i = 0; i < 4; i = i + 1) begin
            raw_tch0[i] = ~q_l[i] & q_m[i][ot[3:0]];
            raw_tch1[i] = ~q_l[i] & q_m[i][ot[11:8]];
            tch0[i] = raw_tch0[i] & to[0];
            tch1[i] = raw_tch1[i] & to[1];
        end
        cfl0 = 4'd0;
        cfl1 = 4'd0;
        for (i = 1; i < 4; i = i + 1)
            for (k2 = 0; k2 < i; k2 = k2 + 1)
                if (q_t[k2][7:0] != q_t[i][7:0]) begin
                    if (raw_tch0[k2] & raw_tch0[i]) cfl0[i] = 1'b1;
                    if (raw_tch1[k2] & raw_tch1[i]) cfl1[i] = 1'b1;
                end
        cfl = (cfl0 & {4{to[0]}}) | (cfl1 & {4{to[1]}});
        pr[0] = q_due[0];
        for (i = 1; i < 4; i = i + 1)
            pr[i] = pr[i - 1] & q_due[i] & ~cfl[i];
        cdrop   = (pr[0] & q_due[1] & cfl[1]) | (pr[1] & q_due[2] & cfl[2]) | (pr[2] & q_due[3] & cfl[3]);
        npop    = lp ? 3'd1 : {2'd0, pr[0]} + {2'd0, pr[1]} + {2'd0, pr[2]} + {2'd0, pr[3]}
                            + {2'd0, strict & cdrop};
        pl_late = lp | cdrop;                                   // a second edge on an output

        // the timed outputs' edges: all pops touching one share its delay; the last sets the level
        ar_v = 2'd0;  ar_val = 2'd0;  ar_d0 = 8'd0;  ar_d1 = 8'd0;
        for (i = 0; i < 4; i = i + 1) begin
            if (pr[i] & tch0[i]) begin ar_v[0] = 1'b1; ar_d0 = ar_d0 | q_t[i][7:0]; ar_val[0] = q_v[i][ot[3:0]]; end
            if (pr[i] & tch1[i]) begin ar_v[1] = 1'b1; ar_d1 = ar_d1 | q_t[i][7:0]; ar_val[1] = q_v[i][ot[11:8]]; end
        end

        // the latch writes, in program order: at the next edge, or the edge after (T[7:0] != 0)
        {pp_om, pp_ov, pp_dm, pp_dv, pn_om, pn_ov, pn_dm, pn_dv} = 128'd0;
        q_pm = 16'd0;
        if (lp & ~strict) begin
            if (q_l[0]) begin pp_dm = q_m[0]; pp_dv = q_v[0]; end
            else        begin pp_om = q_m[0]; pp_ov = q_v[0]; end
        end
        for (i = 0; i < 4; i = i + 1) begin
            q_pm = q_m[i] & ~(q_l[i] ? 16'd0 : tpm);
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
    assign busy = q_n != 3'd0;
    assign full = q_n == 3'd4 & ~h_late & ~q_due[0];
    assign n    = q_n;
    assign ar_d = {ar_d1, ar_d0};
    assign om   = nx_om | pp_om;
    assign ov   = (nx_ov & ~pp_om) | pp_ov;
    assign dm   = nx_dm | pp_dm;
    assign dv   = (nx_dv & ~pp_dm) | pp_dv;

    // the queue after this clock: pops, FLUSH, then the instruction's entry
    wire [2:0]  q_keep = flush ? 3'd0 : q_left;
    wire [1:0]  q_nh   = run ? npop[1:0] : 2'd0;                // the next head, if it is kept
    /* verilator lint_off UNUSEDSIGNAL */
    wire [23:0] q_nd   = now_n - q_t[q_nh][31:8];               // its clock at or before now + 1
    /* verilator lint_on UNUSEDSIGNAL */
    wire        h_late_n = (q_keep != 3'd0 | ~run) ? q_f[q_nh] | ~q_nd[23] : qw & qw_f;   // an empty queue: 0
    wire [1:0]  q_last = q_n[1:0] - 2'd1;
    wire [23:0] q_tail = q_t[q_last][31:8];        // the last entry's clock (kept when q_keep != 0)

    integer j;
    always @(posedge clk) begin
        if (!rst_n || reset) begin
            q_n <= 3'd0;
            h_late <= 1'b0;
            {nx_om, nx_ov, nx_dm, nx_dv} <= 64'd0;
        end else begin
            if (run) begin
                {nx_om, nx_ov, nx_dm, nx_dv} <= {pn_om, pn_ov, pn_dm, pn_dv};
                // shift out the pops, keep or flush the rest, append the instruction's
                for (j = 0; j < 4; j = j + 1)
                    if (j + {29'd0, npop} < 4) begin
                        q_t[j] <= q_t[j + {29'd0, npop}];  q_m[j] <= q_m[j + {29'd0, npop}];  q_v[j] <= q_v[j + {29'd0, npop}];
                        q_l[j] <= q_l[j + {29'd0, npop}];  q_f[j] <= q_f[j + {29'd0, npop}];
                        q_c[j] <= q_c[j + {29'd0, npop}];
                    end
                if (qw) begin
                    q_t[q_left[1:0]] <= qw_t;  q_m[q_left[1:0]] <= qw_m;  q_v[q_left[1:0]] <= qw_v;
                    q_l[q_left[1:0]] <= qw_l;  q_f[q_left[1:0]] <= qw_f;
                    q_c[q_left[1:0]] <= q_left != 3'd0 & qw_on & qw_t[31:8] == q_tail;
                end
                q_n <= qw ? q_left + 3'd1 : q_keep;
            end
            h_late <= h_late_n;
        end
    end

`ifdef FORMAL
    `include "ts_twq_props.vh"
`endif

endmodule

`default_nettype wire
