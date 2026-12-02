// test/formal/isa.sby, in ts_sm's scope (ts_sm.v includes it as ts_sm_props.vh): the SM against
// an ISA checker written apart from it, from ISA.md and HOST.md alone (isa_check_brief.md). This
// file only shows the checker each instruction that issues and completes in one clock, with the
// state before it and, a clock later, after it. Every input is free (any program, any data, any
// configuration the host writes between instructions); there is no peer SM (NCTX = 1),
// and SM 0 keeps ownership of the core and its resources (SHARE).
reg f_init = 1'b1;
always @(posedge clk) f_init <= 1'b0;
always @(*) begin
    if (f_init)
        assume (!rst_n);
    assume (!(h_we && h_addr == 6'h3C));
end

wire f_valid = rst_n & ~reset & ~h_we & ph_exec & ~stalled & done;

reg         d_valid;
reg  [15:0] d_insn, d_x, d_y, d_isr, d_osr, d_s, d_gpio, d_prev_gpio, d_tx_data;
reg  [7:0]  d_pc, d_wrap_bot, d_wrap_top, d_irq, d_peer_irq, d_pau_status;
reg  [3:0]  d_in_base, d_push_thr, d_pull_thr, d_unit;
reg  [4:0]  d_isr_cnt, d_osr_cnt;
reg  [31:0] d_t, d_e, d_h, d_cond;
reg  [23:0] d_now;
reg         d_isr_right, d_osr_right, d_passed, d_timeout, d_ev_level, d_ev_chan, d_late, d_overrun;
reg         d_pau_tx, d_pau_rx, d_tx_empty, d_rx_full, d_peer_we, d_peer_val, d_txf_empty, d_rxf_full;
reg  [2:0]  d_peer_idx;
always @(posedge clk) begin
    d_valid <= f_valid;
    {d_insn, d_pc, d_wrap_bot, d_wrap_top, d_in_base} <= {instr, pc, wrap_bot, wrap_top, in_base};
    {d_isr_right, d_osr_right, d_push_thr, d_pull_thr, d_unit} <= {in_shr, out_shr, push_thr, pull_thr, unit};
    {d_x, d_y, d_isr, d_osr, d_isr_cnt, d_osr_cnt} <= {x, y, isr, osr, isr_cnt, osr_cnt};
    {d_t, d_e, d_s, d_h, d_passed, d_cond} <= {t_cur, e_cur, step_s, half, passed, cond};
    {d_irq, d_peer_irq, d_peer_we, d_peer_idx, d_peer_val} <= {irq, peer_irq, peer_we, peer_idx, peer_val};
    {d_timeout, d_ev_level, d_ev_chan, d_late, d_overrun} <= {tmo_flag, ev_level, ev_chan, late, overrun};
    {d_now, d_gpio, d_prev_gpio, d_pau_status, d_pau_tx, d_pau_rx} <= {now, gpio_in, prev_gpio, pau_status[7:0], pau_tx, pau_rx};
    {d_tx_empty, d_tx_data, d_rx_full} <= {tx_empty, tx_data, rx_full};          // the fronts
    {d_txf_empty, d_rxf_full} <= {tx_fifo_empty, rx_fifo_full};                  // the FIFOs
end

isa_check u_isa (
    .clk(clk), .valid(d_valid && !f_init), .insn(d_insn), .pc(d_pc), .pc_n(pc),
    .wrap_bot(d_wrap_bot), .wrap_top(d_wrap_top), .in_base(d_in_base),
    .isr_right(d_isr_right), .osr_right(d_osr_right), .push_thr(d_push_thr), .pull_thr(d_pull_thr),
    .unit(d_unit),
    .x(d_x), .y(d_y), .isr(d_isr), .osr(d_osr), .x_n(x), .y_n(y), .isr_n(isr), .osr_n(osr),
    .isr_cnt(d_isr_cnt), .osr_cnt(d_osr_cnt), .isr_cnt_n(isr_cnt), .osr_cnt_n(osr_cnt),
    .t(d_t), .t_n(t_cur), .e(d_e), .e_n(e_cur), .s(d_s), .s_n(step_s), .h(d_h), .h_n(half),
    .passed_r(d_passed), .passed_r_n(passed), .cond(d_cond), .cond_n(cond),
    .irq(d_irq), .irq_n(irq), .peer_irq(d_peer_irq),
    .peer_we(d_peer_we), .peer_idx(d_peer_idx), .peer_val(d_peer_val),
    .timeout(d_timeout), .timeout_n(tmo_flag), .ev_level(d_ev_level), .ev_level_n(ev_level),
    .ev_chan(d_ev_chan), .ev_chan_n(ev_chan), .late(d_late), .overrun(d_overrun),
    .now(d_now), .gpio_in(d_gpio), .prev_gpio(d_prev_gpio), .pau_status(d_pau_status),
    .pau_tx_on(d_pau_tx), .pau_rx_on(d_pau_rx),
    .tx_empty(d_txf_empty), .tx_data(d_tx_data), .rx_full(d_rxf_full),
    .tx_front_empty(d_tx_empty), .rx_front_full(d_rx_full)
);

// invariants that k-induction needs, proved with the rest: the queues and shift counts in range
always @(*) if (!f_init && rst_n) begin
    assert (share_v == 9'h1FF);
    assert (tx_len <= 5'd16 && rx_len <= 5'd16);
    assert (isr_cnt <= 5'd16 && osr_cnt <= 5'd16);
end

// not vacuous: the checker sees instructions of every opcode
always @(*) if (!f_init) begin
    cover (d_valid && d_insn[15:13] == 3'd0 && pc != d_pc + 8'd1);
    cover (d_valid && d_insn[15:13] == 3'd1);
    cover (d_valid && d_insn[15:13] == 3'd2);
    cover (d_valid && d_insn[15:13] == 3'd3);
    cover (d_valid && d_insn[15:13] == 3'd4);
    cover (d_valid && d_insn[15:13] == 3'd5);
    cover (d_valid && d_insn[15:13] == 3'd6);
    cover (d_valid && d_insn[15:13] == 3'd7);
end
