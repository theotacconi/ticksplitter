// Independent formal ISA checker for Ticksplitter (ISA v1 / HOST v1).
// Plain Verilog-2005, with formal assertions under `ifdef FORMAL.

module isa_check (
    input wire        clk,
    input wire        valid,
    input wire [15:0] insn,              // the instruction
    input wire [7:0]  pc, pc_n,          // its address; the PC after it
    // configuration (HOST.md)
    input wire [7:0]  wrap_bot, wrap_top,          // WRAP
    input wire [3:0]  in_base,                     // PINBASE
    input wire        isr_right, osr_right,        // MISC[0], MISC[1]: shift right when 1
    input wire [3:0]  push_thr, pull_thr,          // MISC thresholds, 0 means 16
    input wire [3:0]  unit,                        // UNIT: U
    // state
    input wire [15:0] x, y, isr, osr, x_n, y_n, isr_n, osr_n,
    input wire [4:0]  isr_cnt, osr_cnt, isr_cnt_n, osr_cnt_n,
    input wire [31:0] t, t_n,                      // the cursor T, in ticks
    input wire [31:0] e, e_n,                      // E, the last popped event's instant
    input wire [15:0] s, s_n,                      // S, the @t+ cadence
    input wire [31:0] h, h_n,                      // H, the PAU half-bit (PAU_HALF_LO/HI)
    input wire        passed_r, passed_r_n,        // passed's sticky register (below)
    input wire [31:0] cond, cond_n,                // COND: slot i in [8 i +: 8]
    input wire [7:0]  irq, irq_n,                  // this SM's IRQ flags
    input wire [7:0]  peer_irq,                    // the peer SM's IRQ flags
    input wire        peer_we,                     // this instruction writes a peer flag...
    input wire [2:0]  peer_idx,                    // ...this one...
    input wire        peer_val,                    // ...to this value
    input wire        timeout, timeout_n,          // the timeout flag (SM status 3)
    input wire        ev_level, ev_level_n,        // SM status 9
    input wire        ev_chan, ev_chan_n,          // SM status 10
    input wire        late, overrun,               // SM status 11, 12
    // around the SM, at the start of this clock
    input wire [23:0] now,                         // chip time in clocks: now in ticks is now * 256
    input wire [15:0] gpio_in, prev_gpio,          // the pins, this clock and the clock before
    input wire [7:0]  pau_status,                  // PAU status [7:0] (Conditions table)
    input wire        pau_tx_on, pau_rx_on,        // PAU transmitter, receiver on
    input wire        tx_empty,                    // TX FIFO empty (SM status 6)
    input wire [15:0] tx_data,                     // the word a PULL would take
    input wire        rx_full                      // RX FIFO full (SM status 7)
);

    // -------------------------------------------------------------------------
    // Common helpers (ISA.md Section 1: Time, Section 2: Formats / Conditions)
    // -------------------------------------------------------------------------

    wire [2:0]  op          = insn[15:13];
    wire [7:0]  pc_step     = (pc == wrap_top) ? wrap_bot : (pc + 8'd1);

    // Section 1: Time and `passed` flag
    wire [31:0] now_ticks   = {now, 8'd0};
    wire [31:0] now_minus_t = now_ticks - t;
    wire        passed      = passed_r | (~now_minus_t[31]);
    wire [31:0] s_scaled    = {16'd0, s} << unit;
    wire [31:0] t_plus_s    = t + s_scaled;
    wire [31:0] t_round_up  = (t + 32'd255) & 32'hFFFF_FF00;
    wire [31:0] t_round_p1  = t_round_up + 32'd256;

    // HOST.md MISC: thresholds 0 mean 16
    wire [4:0]  push_limit  = (push_thr == 4'd0) ? 5'd16 : {1'b0, push_thr};
    wire [4:0]  pull_limit  = (pull_thr == 4'd0) ? 5'd16 : {1'b0, pull_thr};

    // Section 2: Operand codes (`STATUS` word) and PAU line state
    wire [7:0]  sm_status_lo = {
        rx_full,                    // [7] RX FIFO full
        tx_empty,                   // [6] TX FIFO empty
        (isr_cnt >= push_limit),    // [5] ISR full
        (osr_cnt >= pull_limit),    // [4] OSR empty
        timeout,                    // [3] timeout flag
        (x == y),                   // [2] X == Y
        (y == 16'd0),               // [1] Y == 0
        (x == 16'd0)                // [0] X == 0
    };
    wire [15:0] status_word = {pau_status, sm_status_lo};
    wire [3:0]  in_base_p1  = in_base + 4'd1;
    wire [1:0]  line_state  = {gpio_in[in_base_p1], gpio_in[in_base]};

    function [15:0] bitrev16;
        input [15:0] v;
        begin
            bitrev16 = {
                v[0],  v[1],  v[2],  v[3],  v[4],  v[5],  v[6],  v[7],
                v[8],  v[9],  v[10], v[11], v[12], v[13], v[14], v[15]
            };
        end
    endfunction

    // Section 2: Conditions (COND0..COND3)
    wire [3:0] cond_val;
    wire [3:0] cond_known;
    genvar g;
    generate
        for (g = 0; g < 4; g = g + 1) begin : gen_cond
            wire [7:0] c_cfg  = cond[8*g +: 8];
            wire       c_inv  = c_cfg[7];
            wire [2:0] c_src  = c_cfg[6:4];
            wire [3:0] c_idx  = c_cfg[3:0];
            wire [3:0] c_rpin = in_base + c_idx;
            reg        c_raw;
            always @(*) begin
                c_raw = 1'b0;
                case (c_src)
                    3'b000: c_raw = gpio_in[c_idx];
                    3'b001: c_raw = gpio_in[c_rpin];
                    // AMBIGUOUS: ISA.md Conditions table lists Index 0..7 for IRQ and peer IRQ
                    // flags without specifying Index 8..15; assumed out-of-range indices read 0
                    // (matching reserved status indices) rather than wrapping modulo 8.
                    3'b010: c_raw = c_idx[3] ? 1'b0 : irq[c_idx[2:0]];
                    3'b011: c_raw = c_idx[3] ? 1'b0 : peer_irq[c_idx[2:0]];
                    3'b100: c_raw = x[c_idx];
                    3'b101: c_raw = y[c_idx];
                    3'b110: begin
                        case (c_idx)
                            4'd0:    c_raw = (x == 16'd0);
                            4'd1:    c_raw = (y == 16'd0);
                            4'd2:    c_raw = (x == y);
                            4'd3:    c_raw = timeout;
                            4'd4:    c_raw = (osr_cnt >= pull_limit);
                            4'd5:    c_raw = (isr_cnt >= push_limit);
                            4'd6:    c_raw = tx_empty;
                            4'd7:    c_raw = rx_full;
                            4'd8:    c_raw = (gpio_in != prev_gpio);
                            4'd9:    c_raw = ev_level;
                            4'd10:   c_raw = ev_chan;
                            4'd11:   c_raw = late;
                            4'd12:   c_raw = overrun;
                            4'd13:   c_raw = passed;
                            default: c_raw = 1'b0;
                        endcase
                    end
                    3'b111: begin
                        case (c_idx)
                            4'd0, 4'd1, 4'd2, 4'd3,
                            4'd4, 4'd5, 4'd6, 4'd7: c_raw = pau_status[c_idx[2:0]];
                            4'd8:    c_raw = (line_state == 2'b00);
                            4'd9:    c_raw = (line_state == 2'b01);
                            4'd10:   c_raw = (line_state == 2'b10);
                            4'd11:   c_raw = (line_state == 2'b11);
                            default: c_raw = 1'b0; // 12 is bit error (not an input); 13..15 are 0
                        endcase
                    end
                endcase
            end
            assign cond_val[g]   = c_raw ^ c_inv;
            assign cond_known[g] = !(c_src == 3'b111 && c_idx == 4'd12);
        end
    endgenerate

    // -------------------------------------------------------------------------
    // Decode helpers per opcode
    // -------------------------------------------------------------------------

    // JMP (000)
    wire [2:0]  jmp_cond   = insn[12:10];
    wire [7:0]  jmp_target = insn[7:0];
    wire        jmp_nop    = (insn[9:8] != 2'b00) || (jmp_cond == 3'b001);

    // TIME (001)
    wire [2:0]  time_op       = insn[12:10];
    wire        time_imm      = insn[9];
    wire [2:0]  time_src      = insn[2:0];
    wire        time_src_ok   = (time_src == 3'b010) || (time_src == 3'b011) ||
                                (time_src == 3'b101) || (time_src == 3'b110);
    wire        time_meas_ok  = (insn[9:8] == 2'b00) && (insn[6:4] == 3'b000) &&
                                (insn[2:0] == 3'b000);
    wire        time_nop      = (time_op == 3'b110)
                                ? !time_meas_ok
                                : (!time_imm && ((insn[8:3] != 6'd0) || !time_src_ok));
    wire [15:0] time_d        = time_imm ? {7'd0, insn[8:0]} :
                                (time_src == 3'b010) ? x :
                                (time_src == 3'b011) ? y :
                                (time_src == 3'b101) ? osr : 16'd0;
    wire [31:0] time_scaled   = {16'd0, time_d} << unit;
    wire [31:0] time_al_tgt   = now_ticks + time_scaled;
    wire [31:0] time_al_diff  = time_al_tgt - t;
    wire        time_al_take  = passed || ((!time_al_diff[31]) && (time_al_diff != 32'd0));
    wire [31:0] time_m_ref    = insn[7] ? now_ticks : e;
    wire [31:0] time_m_diff   = time_m_ref - t;
    wire [31:0] time_m_shift  = time_m_diff >> unit;
    wire [15:0] time_m_val    = time_m_diff[31] ? 16'd0 :
                                (|time_m_shift[31:16]) ? 16'hFFFF : time_m_shift[15:0];

    // IN (010)
    wire        in_at_t     = insn[12];
    wire        in_plus     = insn[11];
    wire [2:0]  in_src      = insn[7:5];
    wire        in_auto     = insn[4];
    wire [4:0]  in_cnt      = (insn[3:0] == 4'd0) ? 5'd16 : {1'b0, insn[3:0]};
    wire        in_nop      = (insn[10:8] != 3'b000) || (!in_at_t && in_plus) ||
                              (in_at_t && (in_src != 3'b000));
    wire        in_from_pau = (in_src == 3'b000) && pau_rx_on;
    wire        in_timed    = (in_src == 3'b000) && !pau_rx_on && in_at_t;
    reg  [15:0] in_src_val;
    always @(*) begin
        case (in_src)
            3'b000:  in_src_val = gpio_in >> in_base; // stops at pin 15, zeros above (ISA.md Sec. 5)
            3'b001:  in_src_val = 16'd0;              // PINDIRS: reserved (reads 0)
            3'b010:  in_src_val = x;
            3'b011:  in_src_val = y;
            3'b100:  in_src_val = isr;
            3'b101:  in_src_val = osr;
            3'b110:  in_src_val = 16'd0;              // NULL
            3'b111:  in_src_val = status_word;        // STATUS
            default: in_src_val = 16'd0;
        endcase
    end
    wire [15:0] in_mask        = (in_cnt == 5'd16) ? 16'hFFFF : ((16'd1 << in_cnt[3:0]) - 16'd1);
    wire [15:0] in_bits        = in_src_val & in_mask;
    wire [15:0] in_isr_r_val   = (in_cnt == 5'd16) ? in_src_val
                                 : ((isr >> in_cnt[3:0]) | (in_bits << (5'd16 - in_cnt)));
    wire [15:0] in_isr_l_val   = (in_cnt == 5'd16) ? in_src_val
                                 : ((isr << in_cnt[3:0]) | in_bits);
    wire [15:0] in_isr_shifted = isr_right ? in_isr_r_val : in_isr_l_val;
    wire [15:0] in_keep_mask   = (in_cnt == 5'd16) ? 16'h0000
                                 : (isr_right ? (16'hFFFF >> in_cnt[3:0])
                                              : (16'hFFFF << in_cnt[3:0]));
    wire [15:0] in_old_shifted = (in_cnt == 5'd16) ? 16'd0
                                 : (isr_right ? (isr >> in_cnt[3:0]) : (isr << in_cnt[3:0]));
    wire [5:0]  in_cnt_sum     = {1'b0, isr_cnt} + {1'b0, in_cnt};
    wire [4:0]  in_cnt_new     = (in_cnt_sum > 6'd16) ? 5'd16 : in_cnt_sum[4:0];
    wire        in_autopush    = in_auto && (in_cnt_new >= push_limit);

    // OUT (011)
    wire        out_at_t        = insn[12];
    wire        out_plus        = insn[11];
    wire [2:0]  out_dst         = insn[7:5];
    wire        out_auto        = insn[4];
    wire [4:0]  out_cnt         = (insn[3:0] == 4'd0) ? 5'd16 : {1'b0, insn[3:0]};
    wire        out_nop         = (insn[10:8] != 3'b000) || (!out_at_t && out_plus) ||
                                  (out_at_t && (out_dst != 3'b000) && (out_dst != 3'b001));
    wire        out_to_pau      = (out_dst == 3'b000) && pau_tx_on;
    wire        out_timed       = out_at_t && (((out_dst == 3'b000) && !pau_tx_on) ||
                                               (out_dst == 3'b001));
    wire [15:0] out_mask        = (out_cnt == 5'd16) ? 16'hFFFF : ((16'd1 << out_cnt[3:0]) - 16'd1);
    wire [15:0] out_val         = (out_cnt == 5'd16) ? osr
                                  : (osr_right ? (osr & out_mask) : (osr >> (5'd16 - out_cnt)));
    wire [15:0] out_osr_shifted = (out_cnt == 5'd16) ? 16'd0
                                  : (osr_right ? (osr >> out_cnt[3:0]) : (osr << out_cnt[3:0]));
    wire [5:0]  out_cnt_sum     = {1'b0, osr_cnt} + {1'b0, out_cnt};
    wire [4:0]  out_cnt_new     = (out_cnt_sum > 6'd16) ? 5'd16 : out_cnt_sum[4:0];
    wire        out_post_pull   = out_auto && (out_cnt_new >= pull_limit);

    // ALU (100)
    wire [2:0]  alu_op        = insn[12:10];
    wire [2:0]  alu_dst       = insn[7:5];
    wire [2:0]  alu_src       = insn[2:0];
    wire        alu_nop       = (insn[9:8] != 2'b00) || (insn[4:3] != 2'b00);
    wire        alu_src_known = (alu_src != 3'b001); // PINDIRS latch is not an input
    reg  [15:0] alu_sval;
    reg  [15:0] alu_dval;
    reg  [15:0] alu_res;
    always @(*) begin
        case (alu_src)
            3'b000:  alu_sval = gpio_in;
            3'b001:  alu_sval = 16'd0; // unseen pindirs
            3'b010:  alu_sval = x;
            3'b011:  alu_sval = y;
            3'b100:  alu_sval = isr;
            3'b101:  alu_sval = osr;
            3'b110:  alu_sval = 16'd0;
            3'b111:  alu_sval = status_word;
            default: alu_sval = 16'd0;
        endcase
        case (alu_dst)
            3'b010:  alu_dval = x;
            3'b011:  alu_dval = y;
            3'b100:  alu_dval = isr;
            3'b101:  alu_dval = osr;
            default: alu_dval = 16'd0; // NULL, COND (D = 0), and unseen PINS/PINDIRS
        endcase
        case (alu_op)
            3'b000:  alu_res = alu_sval;
            3'b001:  alu_res = bitrev16(alu_sval);
            3'b010:  alu_res = alu_dval & alu_sval;
            3'b011:  alu_res = alu_dval | alu_sval;
            3'b100:  alu_res = alu_dval ^ alu_sval;
            3'b101:  alu_res = ~(alu_dval ^ alu_sval);
            3'b110:  alu_res = alu_dval + alu_sval;
            3'b111:  alu_res = alu_dval - alu_sval;
            default: alu_res = 16'd0;
        endcase
    end
    wire [1:0]  alu_cslot = alu_res[9:8];
    wire [31:0] alu_cond_next = {
        (alu_cslot == 2'd3) ? alu_res[7:0] : cond[31:24],
        (alu_cslot == 2'd2) ? alu_res[7:0] : cond[23:16],
        (alu_cslot == 2'd1) ? alu_res[7:0] : cond[15:8],
        (alu_cslot == 2'd0) ? alu_res[7:0] : cond[7:0]
    };
    wire [2:0]  cond_diff_cnt =
        {2'd0, (cond_n[7:0]   != cond[7:0])}   +
        {2'd0, (cond_n[15:8]  != cond[15:8])}  +
        {2'd0, (cond_n[23:16] != cond[23:16])} +
        {2'd0, (cond_n[31:24] != cond[31:24])};

    // WAIT (101)
    wire        wait_u          = insn[12];
    wire [1:0]  wait_kind       = insn[11:10];
    wire [1:0]  wait_ch         = insn[9:8];
    wire        wait_after      = insn[7];
    wire        wait_pol        = insn[7];
    wire [1:0]  wait_slot       = insn[1:0];
    wire [31:0] wait_t_minus_en = t - e_n;
    wire        wait_nop        =
        (wait_kind == 2'b00) ? (wait_u || (insn[9:0] != 10'd0)) :
        (wait_kind == 2'b01) ? ((insn[6:0] != 7'd0) || (wait_ch == 2'b11) || (wait_u && wait_after)) :
        (wait_kind == 2'b10) ? ((insn[9:8] != 2'b00) || (insn[6:2] != 5'd0)) :
                               1'b1;

    // CTRL (110)
    wire [1:0]  ctrl_type = insn[7:6];
    wire        ctrl_nop  =
        (insn[12:8] != 5'd0) ||
        ((ctrl_type == 2'b01) && (insn[2:0] != 3'b000)) ||
        ((ctrl_type == 2'b10) && (insn[5:3] != 3'b000)) ||
        ((ctrl_type == 2'b11) && (insn[5:4] != 2'b11) && (insn[3:0] != 4'd0));
    wire        irq_clr   = insn[5];
    wire        irq_wait  = insn[4];
    wire        irq_peer  = insn[3];
    wire [2:0]  irq_idx   = insn[2:0];
    wire [7:0]  irq_bit   = 8'd1 << irq_idx;
    wire        pp_dir    = insn[5];
    wire        pp_blk    = insn[4];
    wire        pp_ifc    = insn[3];
    wire        do_push   = (!pp_ifc) || (isr_cnt >= push_limit);
    wire        do_pull   = (!pp_ifc) || (osr_cnt >= pull_limit);
    wire [1:0]  pau_act   = insn[5:4];

    // SET (111)
    wire        set_at_t        = insn[12];
    wire        set_plus        = insn[11];
    wire [2:0]  set_dst         = insn[10:8];
    wire [7:0]  set_val         = insn[7:0];
    wire        set_nop         = (!set_at_t && set_plus) ||
                                  (set_dst == 3'b101) || (set_dst == 3'b110) || (set_dst == 3'b111) ||
                                  (set_at_t && ((set_dst == 3'b010) || (set_dst == 3'b011)));
    wire        set_pau_takes_t = (set_dst == 3'b100) && set_val[0] && !pau_tx_on && pau_status[0];
    wire        set_step_t      = set_at_t && set_plus &&
                                  ((set_dst == 3'b000) || (set_dst == 3'b001) || set_pau_takes_t);

    // -------------------------------------------------------------------------
    // Formal assertions: one always @(*) block per instruction opcode
    // -------------------------------------------------------------------------

`ifdef FORMAL

    // 000: JMP (ISA.md Section 2: JMP, Conditions)
    always @(*) if (valid && op == 3'b000) begin
        if (jmp_nop) begin
            assert (pc_n == pc_step);
            assert (x_n == x && y_n == y);
        end else begin
            case (jmp_cond)
                3'b000: begin
                    assert (pc_n == jmp_target);
                    assert (x_n == x && y_n == y);
                end
                3'b010: begin
                    assert (pc_n == ((x != 16'd0) ? jmp_target : pc_step));
                    assert (x_n == (x - 16'd1));
                    assert (y_n == y);
                end
                3'b011: begin
                    assert (pc_n == ((y != 16'd0) ? jmp_target : pc_step));
                    assert (x_n == x);
                    assert (y_n == (y - 16'd1));
                end
                default: begin // 100..111: COND0..COND3
                    if (cond_known[jmp_cond[1:0]])
                        assert (pc_n == (cond_val[jmp_cond[1:0]] ? jmp_target : pc_step));
                    else
                        assert ((pc_n == jmp_target) || (pc_n == pc_step));
                    assert (x_n == x && y_n == y);
                end
            endcase
        end
        // Unchanged state
        assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
        assert (t_n == t && e_n == e && s_n == s && h_n == h && passed_r_n == passed);
        assert (cond_n == cond && irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 001: TIME (ISA.md Section 1: Time, Section 2: TIME)
    always @(*) if (valid && op == 3'b001) begin
        if (time_nop) begin
            assert (x_n == x && y_n == y && t_n == t && s_n == s && h_n == h);
            assert (passed_r_n == passed);
        end else begin
            case (time_op)
                3'b000: begin // time + d
                    assert (t_n == (t + time_scaled) && passed_r_n == 1'b0);
                    assert (x_n == x && y_n == y && s_n == s && h_n == h);
                end
                3'b001: begin // time - d
                    assert (t_n == (t - time_scaled) && passed_r_n == 1'b0);
                    assert (x_n == x && y_n == y && s_n == s && h_n == h);
                end
                3'b010: begin // time now + d
                    assert (t_n == (now_ticks + time_scaled) && passed_r_n == 1'b0);
                    assert (x_n == x && y_n == y && s_n == s && h_n == h);
                end
                3'b011: begin // time event + d
                    assert (t_n == (e + time_scaled) && passed_r_n == 1'b0);
                    assert (x_n == x && y_n == y && s_n == s && h_n == h);
                end
                3'b100: begin // time at least now + d
                    assert (t_n == (time_al_take ? time_al_tgt : t));
                    assert (passed_r_n == (time_al_take ? 1'b0 : passed));
                    assert (x_n == x && y_n == y && s_n == s && h_n == h);
                end
                3'b101: begin // time half d
                    assert (h_n == time_scaled);
                    assert (x_n == x && y_n == y && t_n == t && s_n == s && passed_r_n == passed);
                end
                3'b110: begin // measure (time x/y [, now])
                    assert (x_n == (insn[3] ? x : time_m_val));
                    assert (y_n == (insn[3] ? time_m_val : y));
                    assert (t_n == t && s_n == s && h_n == h && passed_r_n == passed);
                end
                3'b111: begin // time step d
                    assert (s_n == time_d);
                    assert (x_n == x && y_n == y && t_n == t && h_n == h && passed_r_n == passed);
                end
            endcase
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
        assert (e_n == e && cond_n == cond && irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 010: IN (ISA.md Section 2: IN / OUT, Section 3: @t+ & Sampling @t, Section 4: PAU RX)
    always @(*) if (valid && op == 3'b010) begin
        if (in_nop) begin
            assert (isr_n == isr && isr_cnt_n == isr_cnt && t_n == t && passed_r_n == passed);
        end else begin
            // Sampling @t stalls while passed == 0 or now is s(T) or s(T) + 256 (ISA.md Sec. 3)
            if (in_timed)
                assert (passed && (now_ticks != t_round_up) && (now_ticks != t_round_p1));
            // PAU RX queue must have at least 1 bit available when IN PINS completes (ISA.md Sec. 4)
            if (in_from_pau)
                assert (pau_status[3] == 1'b1);
            // Shift & autopush
            if (in_autopush) begin
                assert (!rx_full);
                assert (isr_n == 16'd0 && isr_cnt_n == 5'd0);
            end else begin
                assert (isr_cnt_n == in_cnt_new);
                if (in_from_pau)
                    assert ((isr_n & in_keep_mask) == in_old_shifted);
                else
                    assert (isr_n == in_isr_shifted);
            end
            // AMBIGUOUS: ISA.md says `@t = 1` on `IN PINS` is ignored when PAU RX is on, and `@t+`
            // advances `T` after the sample takes `T`; assumed `+` is also ignored (leaving `T`
            // and `passed` unchanged) when `pau_rx_on == 1`.
            if (in_timed && in_plus)
                assert (t_n == t_plus_s && passed_r_n == 1'b0);
            else
                assert (t_n == t && passed_r_n == passed);
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (x_n == x && y_n == y && osr_n == osr && osr_cnt_n == osr_cnt);
        assert (e_n == e && s_n == s && h_n == h && cond_n == cond && irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 011: OUT (ISA.md Section 2: IN / OUT, Section 3: @t+, Section 4: PAU TX, Section 5: FIFOs)
    always @(*) if (valid && op == 3'b011) begin
        if (out_nop) begin
            assert (pc_n == pc_step);
            assert (x_n == x && y_n == y && isr_n == isr && isr_cnt_n == isr_cnt);
            assert (osr_n == osr && osr_cnt_n == osr_cnt && t_n == t && passed_r_n == passed);
        end else begin
            // Pre-shift autopull stalls at least 1 clock when osr_cnt >= pull_limit (ISA.md Sec. 2)
            if (out_auto)
                assert (osr_cnt < pull_limit);
            // 16-bit OUT PINS to PAU TX requires empty 16-bit TX queue (ISA.md Sec. 4)
            if (out_to_pau && (out_cnt == 5'd16))
                assert (pau_status[2] == 1'b1);
            // OSR shift & post-shift autopull (tx_empty is whole FIFO; front may still be empty)
            if (out_post_pull) begin
                if (tx_empty)
                    assert (osr_n == out_osr_shifted && osr_cnt_n == out_cnt_new);
                else
                    assert ((osr_n == tx_data && osr_cnt_n == 5'd0) ||
                            (osr_n == out_osr_shifted && osr_cnt_n == out_cnt_new));
            end else begin
                assert (osr_n == out_osr_shifted && osr_cnt_n == out_cnt_new);
            end
            // Destination write
            assert (pc_n      == ((out_dst == 3'b111) ? out_val[7:0] : pc_step));
            assert (x_n       == ((out_dst == 3'b010) ? out_val : x));
            assert (y_n       == ((out_dst == 3'b011) ? out_val : y));
            assert (isr_n     == ((out_dst == 3'b100) ? out_val : isr));
            assert (isr_cnt_n == ((out_dst == 3'b100) ? out_cnt : isr_cnt));
            // AMBIGUOUS: ISA.md says `@t = 1` on `OUT PINS` is ignored when PAU TX is on, and `@t+`
            // advances `T` after the timed write takes `T`; assumed `+` is also ignored (leaving
            // `T` and `passed` unchanged) when `pau_tx_on == 1`.
            if (out_timed && out_plus)
                assert (t_n == t_plus_s && passed_r_n == 1'b0);
            else
                assert (t_n == t && passed_r_n == passed);
        end
        // Unchanged state
        assert (e_n == e && s_n == s && h_n == h && cond_n == cond && irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 100: ALU (ISA.md Section 2: Operand codes, ALU, Conditions)
    always @(*) if (valid && op == 3'b100) begin
        if (alu_nop) begin
            assert (x_n == x && y_n == y && isr_n == isr && osr_n == osr);
            assert (isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt && cond_n == cond);
        end else begin
            // X
            if (alu_dst == 3'b010) begin
                if (alu_src_known) assert (x_n == alu_res);
            end else begin
                assert (x_n == x);
            end
            // Y
            if (alu_dst == 3'b011) begin
                if (alu_src_known) assert (y_n == alu_res);
            end else begin
                assert (y_n == y);
            end
            // ISR (count cleared to 0)
            if (alu_dst == 3'b100) begin
                assert (isr_cnt_n == 5'd0);
                if (alu_src_known) assert (isr_n == alu_res);
            end else begin
                assert (isr_n == isr && isr_cnt_n == isr_cnt);
            end
            // OSR (count cleared to 0)
            if (alu_dst == 3'b101) begin
                assert (osr_cnt_n == 5'd0);
                if (alu_src_known) assert (osr_n == alu_res);
            end else begin
                assert (osr_n == osr && osr_cnt_n == osr_cnt);
            end
            // COND (one slot updated, D = 0)
            if (alu_dst == 3'b111) begin
                if (alu_src_known) assert (cond_n == alu_cond_next);
                else               assert (cond_diff_cnt <= 3'd1);
            end else begin
                assert (cond_n == cond);
            end
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (t_n == t && e_n == e && s_n == s && h_n == h && passed_r_n == passed);
        assert (irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 101: WAIT (ISA.md Section 2: WAIT, Conditions)
    always @(*) if (valid && op == 3'b101) begin
        if (wait_nop) begin
            assert (e_n == e && timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
        end else begin
            case (wait_kind)
                2'b00: begin // wait until t
                    assert (passed == 1'b1);
                    assert (e_n == e && timeout_n == timeout);
                    assert (ev_level_n == ev_level && ev_chan_n == ev_chan);
                end
                2'b01: begin // wait event
                    if (!wait_u) begin
                        assert (timeout_n == timeout);
                        if (wait_ch == 2'b00) assert (ev_chan_n == 1'b0);
                        if (wait_ch == 2'b01) assert (ev_chan_n == 1'b1);
                        // AMBIGUOUS: ISA.md says `after t` discards events whose instant is "at or
                        // before T" (i.e. T at or after e: (T - e)[31] == 0). At the half-window
                        // boundary (e - T == 32'h8000_0000), (T - e)[31] == 1 so it is not dropped
                        // under the literal predicate; asserting (T - e_n)[31] == 1 holds for both
                        // the literal predicate and a stricter "e_n strictly after T" check.
                        if (wait_after) assert (wait_t_minus_en[31] == 1'b1);
                    end else begin // U = 1 (until t; wait_after == 0)
                        if (!passed) begin
                            assert (timeout_n == 1'b0);
                            if (wait_ch == 2'b00) assert (ev_chan_n == 1'b0);
                            if (wait_ch == 2'b01) assert (ev_chan_n == 1'b1);
                        end else begin
                            if (timeout_n) begin
                                assert (e_n == e && ev_level_n == ev_level && ev_chan_n == ev_chan);
                            end else begin
                                if (wait_ch == 2'b00) assert (ev_chan_n == 1'b0);
                                if (wait_ch == 2'b01) assert (ev_chan_n == 1'b1);
                            end
                        end
                    end
                end
                2'b10: begin // wait condition
                    assert (e_n == e && ev_level_n == ev_level && ev_chan_n == ev_chan);
                    if (!wait_u) begin
                        assert (timeout_n == timeout);
                        if (cond_known[wait_slot])
                            assert (cond_val[wait_slot] == wait_pol);
                    end else begin
                        if (cond_known[wait_slot]) begin
                            if (cond_val[wait_slot] == wait_pol)
                                assert (timeout_n == 1'b0);
                            else
                                assert (passed == 1'b1 && timeout_n == 1'b1);
                        end else begin
                            if (!passed)
                                assert (timeout_n == 1'b0);
                        end
                    end
                end
                default: begin // 11 is caught by wait_nop
                    assert (e_n == e && timeout_n == timeout);
                    assert (ev_level_n == ev_level && ev_chan_n == ev_chan);
                end
            endcase
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (x_n == x && y_n == y && isr_n == isr && osr_n == osr);
        assert (isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
        assert (t_n == t && s_n == s && h_n == h && passed_r_n == passed);
        assert (cond_n == cond && irq_n == irq && !peer_we);
    end

    // 110: Control (ISA.md Section 2: Control, Section 4: PAU actions, Section 5: FIFOs)
    always @(*) if (valid && op == 3'b110) begin
        if (ctrl_nop) begin
            assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
            assert (irq_n == irq && !peer_we);
        end else begin
            case (ctrl_type)
                2'b00: begin // IRQ
                    assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
                    // AMBIGUOUS: ISA.md says "`Clear = 1` clears the flag, `0` sets it; `Wait = 1`
                    // then stalls until the flag is cleared". Assumed: (1) `Clear = 1, Wait = 1`
                    // clears the flag and completes in the same clock without stalling (since the
                    // flag is now cleared); (2) `Clear = 0, Wait = 1` always stalls on its first
                    // clock after setting the flag, so if it appears with `valid = 1` on completion
                    // the flag is already 0 and is not written again.
                    if (!irq_clr && irq_wait) begin
                        if (irq_peer)
                            assert (!peer_irq[irq_idx] && irq_n == irq && !peer_we);
                        else
                            assert (!irq[irq_idx] && irq_n == irq && !peer_we);
                    end else begin
                        if (irq_peer)
                            assert (irq_n == irq && peer_we &&
                                    (peer_idx == irq_idx) && (peer_val == ~irq_clr));
                        else
                            assert (!peer_we &&
                                    (irq_n == (irq_clr ? (irq & ~irq_bit) : (irq | irq_bit))));
                    end
                end
                2'b01: begin // PUSH / PULL
                    assert (irq_n == irq && !peer_we);
                    if (!pp_dir) begin // PUSH
                        assert (osr_n == osr && osr_cnt_n == osr_cnt);
                        if (do_push) begin
                            if (pp_blk) assert (!rx_full);
                            assert (isr_n == 16'd0 && isr_cnt_n == 5'd0);
                        end else begin
                            assert (isr_n == isr && isr_cnt_n == isr_cnt);
                        end
                    end else begin // PULL
                        assert (isr_n == isr && isr_cnt_n == isr_cnt);
                        if (do_pull) begin
                            assert (osr_cnt_n == 5'd0);
                            if (pp_blk) begin
                                assert (!tx_empty && (osr_n == tx_data));
                            end else begin
                                // Non-blocking PULL: tx_empty is whole FIFO; front may be empty
                                if (tx_empty) assert (osr_n == x);
                                else          assert ((osr_n == tx_data) || (osr_n == x));
                            end
                        end else begin
                            assert (osr_n == osr && osr_cnt_n == osr_cnt);
                        end
                    end
                end
                2'b10: begin // FLUSH
                    assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
                    assert (irq_n == irq && !peer_we);
                end
                2'b11: begin // PAU action
                    assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
                    assert (irq_n == irq && !peer_we);
                    // CRC append stalls while TX queue holds bits (ISA.md Sec. 4)
                    if (pau_act == 2'b01)
                        assert (pau_status[2] == 1'b1);
                end
            endcase
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (x_n == x && y_n == y && t_n == t && e_n == e && s_n == s && h_n == h);
        assert (passed_r_n == passed && cond_n == cond);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

    // 111: SET (ISA.md Section 2: SET, Section 3: @t+, Section 4: PAU_CTL)
    always @(*) if (valid && op == 3'b111) begin
        if (set_nop) begin
            assert (x_n == x && y_n == y && t_n == t && passed_r_n == passed);
        end else begin
            assert (x_n == ((set_dst == 3'b010) ? {8'd0, set_val} : x));
            assert (y_n == ((set_dst == 3'b011) ? {8'd0, set_val} : y));
            // AMBIGUOUS: ISA.md says `SET PAU_CTL` uses `@t` when TX turns on and ignores `@t`
            // while already transmitting or draining, and `@t+` advances `T` after the write takes
            // `T`. Assumed `SET PAU_CTL @t+` advances `T` (and clears `passed`) only when
            // `Value[0] == 1 && !pau_tx_on && pau_status[0]` (TX turning on from idle), not
            // unconditionally on all `SET PAU_CTL @t+`.
            if (set_step_t)
                assert (t_n == t_plus_s && passed_r_n == 1'b0);
            else
                assert (t_n == t && passed_r_n == passed);
        end
        // Unchanged state
        assert (pc_n == pc_step);
        assert (isr_n == isr && osr_n == osr && isr_cnt_n == isr_cnt && osr_cnt_n == osr_cnt);
        assert (e_n == e && s_n == s && h_n == h && cond_n == cond && irq_n == irq && !peer_we);
        assert (timeout_n == timeout && ev_level_n == ev_level && ev_chan_n == ev_chan);
    end

`endif

endmodule

// =============================================================================
// What could not be checked from these inputs, and why:
//
// 1. Pin output/direction latches and pin configuration (`PIN_MASK`, `out_base`,
//    `set_base`, `set_count`, `GPIO` open-drain, `PIN_INV`, pad capabilities):
//    - Not inputs to `isa_check`. Effects of `OUT PINS/PINDIRS`, `SET PINS/PINDIRS`,
//      and `ALU PINS/PINDIRS` on pin values/directions cannot be checked.
//    - `ALU` with `Src == PINDIRS` (001) reads the unseen `pindirs` latch, so the
//      ALU result written to `X`/`Y`/`ISR`/`OSR`/`COND` cannot be checked (counts
//      cleared to 0, at-most-one-slot `COND` change, and untouched registers are
//      still checked).
//
// 2. Timed-write queue, edge placers (`OUT_TIMED`), and `late_n` / `overrun_n`:
//    - The 4-entry timed-write queue, edge placers, and next-clock `late`/`overrun`
//      flags are not inputs. Cannot check timed-write enqueueing, coalescing,
//      on-time vs late detection, `late` flag updates (on timed writes, `IN PINS @t`,
//      or `SET PAU_CTL @t`), untimed-write stalls on a non-empty queue, or `FLUSH`
//      clearing the timed-write queue.
//
// 3. Timed input event queues A and B (`TICK_PINS`, `TICK_CFG`, `REF_RISE/FALL`):
//    - Event queues A/B and their head `{instant, level}` entries are not inputs.
//    - For `WAIT event`: cannot check exact `e_n` and `ev_level_n` when an event is
//      taken, A-vs-B chronological ordering and tie-breaking on `any`, stale-head
//      discarding on `after t`, or `FLUSH` clearing event queues A/B.
//
// 4. FIFO contents beyond the front and 4-word front occupancy:
//    - Words pushed to the RX FIFO (`PUSH`, `IN auto`) and SRAM ring transfers are
//      not inputs.
//    - Only whole-FIFO `tx_empty` (SM status 6) and `rx_full` (SM status 7) are
//      inputs, whereas `PULL` and autopull see the 4-word TX front only (ISA.md
//      Section 5). When `tx_empty == 0`, the TX front can still be empty while a
//      word is in the IN register or SRAM ring, so non-blocking `PULL` and
//      post-shift `OUT auto` must allow either the pulled (`tx_data`) or
//      empty-front (`x` / un-reloaded) outcome when `tx_empty == 0`.
//
// 5. PAU internals and PAU status bit 12 (`bit error`):
//    - `PAU_CTL`, TX/RX bit queues, CRC state/config, line coder/decoder, and PAU
//      status bit 12 (`bit error`) are not inputs (`pau_status` is `[7:0]` only).
//    - Cannot check `SET PAU_CTL` or `PAU action` (`CRC reset/append/feed`,
//      `TX abort`) internal effects, bits sent by `OUT PINS` with `pau_tx_on == 1`,
//      or incoming bits shifted by `IN PINS` with `pau_rx_on == 1` (existing shifted
//      `ISR` bits, `isr_cnt_n`, autopush, and `pau_status[2]`/`pau_status[3]`
//      completion preconditions are still checked).
//    - Conditions selecting `Src == 111, Index == 12` (`bit error`) cannot be
//      evaluated; `JMP` and `WAIT cond` using such a slot can only be checked for
//      valid PC targets and timeout invariants.
//
// 6. Stalled clocks, multi-clock behavior, host SPI writes, `CTRL.RESET`/`STEP`,
//    and multi-SM peer write arbitration:
//    - `isa_check` only observes clocks with `valid == 1` (instruction completed
//      without stalling, no host register writes). Stall conditions themselves
//      (holding PC/state while stalled, clearing `timeout` on the first stalled
//      clock of `WAIT ... until t`, `IRQ wait` setting the flag on clock 1 before
//      stalling, `OUT auto` pre-shift stall, `CRC feed` stalling `Count` clocks),
//      host accesses, `CTRL.RESET`, and peer-IRQ landing are not observable here.
// =============================================================================
