// iso.sby's miter: two copies of the core with 2 SMs, `a` and `b`. SM 0 gets the same inputs in
// both (its instructions, its FIFO fronts, its CTRL bits, host traffic to it, the pins, the
// lines' events, time); SM 1 gets its own in each (another program, other host traffic, other
// FIFOs, run / RESET / STEP at other times). The resources are dealt once (SHARE constant,
// iso.vh) and the PIN_MASKs never overlap. SM 1's IRQ flags, which SM 0 reads as its peer's
// (ISA.md, Peer: the one channel between SMs), are assumed alike in both copies, and so are SM 1's
// writes to SM 0's flags.
// iso.sby connects f_a / f_b to every flip-flop of SM 0's state and of the resources it owns in
// each copy (iso_gen.py lists them): equal at the start, they stay equal, and so do SM 0's outputs
// and those of its resources. Whatever SM 1 runs, SM 0 cannot tell.
module iso (
    input  wire         clk,
    input  wire         rst_n,
    input  wire [23:0]  now,
    input  wire [23:0]  now_n,
    // SM 0, alike
    input  wire         en0, run0, reset0, rcv0,
    input  wire [15:0]  instr0,
    input  wire         h0,           // the host addresses SM 0 this clock (both copies)
    input  wire         h_we0,
    input  wire [5:0]   h_addr0,
    input  wire [15:0]  h_wdata0,
    input  wire         tx_empty0, rx_full0, tx_fifo_empty0, rx_fifo_full0,
    input  wire [15:0]  tx_data0,
    input  wire [15:0]  gpio_in, latch_out, latch_dir,
    input  wire [3:0]   ev_v,
    input  wire [127:0] ev_t,
    input  wire [3:0]   ev_l,
    input  wire [1:0]   ev_lvl,
    // SM 1, each copy its own
    input  wire         a_en1, a_run1, a_reset1, a_rcv1, b_en1, b_run1, b_reset1, b_rcv1,
    input  wire [15:0]  a_instr1, b_instr1,
    input  wire         a_we1, b_we1,
    input  wire [5:0]   a_addr1, b_addr1,
    input  wire [15:0]  a_wdata1, b_wdata1,
    input  wire         a_txe1, a_rxf1, a_txfe1, a_rxff1, b_txe1, b_rxf1, b_txfe1, b_rxff1,
    input  wire [15:0]  a_txd1, b_txd1
);
    wire [1:0]   a_turn, b_turn, a_tx_pop, b_tx_pop, a_rx_push, b_rx_push, a_stalled, b_stalled;
    wire [1:0]   a_late, b_late, a_overrun, b_overrun;
    wire [15:0]  a_imem, b_imem, a_irq, b_irq, a_pc, b_pc, a_rdata, b_rdata;
    wire [31:0]  a_owe, b_owe, a_oval, b_oval, a_dwe, b_dwe, a_dval, b_dval, a_rxd, b_rxd;
    wire [19:0]  a_irqm, b_irqm;
    wire [9:0]   a_fs, b_fs, a_tk, b_tk;
    wire [1:0]   a_tew, b_tew, a_tev, b_tev, a_plon, b_plon;
    wire [15:0]  a_ted, b_ted;
    wire [7:0]   a_plp, b_plp, a_paud, b_paud;
    wire [3:0]   a_paup, b_paup;
    wire [1:0]   a_pon, b_pon, a_pval, b_pval, a_phit, b_phit;

    ts_sm #(.NCTX(2)) a (
        .clk(clk), .rst_n(rst_n), .en({a_en1, en0}), .run({a_run1, run0}), .reset({a_reset1, reset0}),
        .rcv({a_rcv1, rcv0}), .now(now), .now_n(now_n), .turn(a_turn), .imem_addr(a_imem),
        .instr({a_instr1, instr0}), .h_we(h0 ? h_we0 : a_we1), .h_sm(h0 ? 2'd0 : 2'd1),
        .h_addr(h0 ? h_addr0 : a_addr1), .h_wdata(h0 ? h_wdata0 : a_wdata1), .h_rdata(a_rdata),
        .gpio_in(gpio_in), .latch_out(latch_out), .latch_dir(latch_dir), .out_we(a_owe),
        .out_val(a_oval), .dir_we(a_dwe), .dir_val(a_dval), .te_we(a_tew), .te_val(a_tev),
        .te_d(a_ted), .pl_on(a_plon), .pl_pin(a_plp), .tk_pin(a_tk), .pau_pin(a_paup),
        .pau_on(a_pon), .pau_val(a_pval), .pau_hit(a_phit), .pau_d(a_paud), .ev_v(ev_v),
        .ev_t(ev_t), .ev_l(ev_l), .ev_lvl(ev_lvl), .tx_empty({a_txe1, tx_empty0}),
        .tx_data({a_txd1, tx_data0}), .tx_pop(a_tx_pop), .rx_full({a_rxf1, rx_full0}),
        .rx_push(a_rx_push), .rx_data(a_rxd), .tx_fifo_empty({a_txfe1, tx_fifo_empty0}),
        .rx_fifo_full({a_rxff1, rx_fifo_full0}), .irq(a_irq), .irq_mask(a_irqm),
        .fifo_split(a_fs), .pc(a_pc), .stalled(a_stalled), .late(a_late), .overrun(a_overrun));

    ts_sm #(.NCTX(2)) b (
        .clk(clk), .rst_n(rst_n), .en({b_en1, en0}), .run({b_run1, run0}), .reset({b_reset1, reset0}),
        .rcv({b_rcv1, rcv0}), .now(now), .now_n(now_n), .turn(b_turn), .imem_addr(b_imem),
        .instr({b_instr1, instr0}), .h_we(h0 ? h_we0 : b_we1), .h_sm(h0 ? 2'd0 : 2'd1),
        .h_addr(h0 ? h_addr0 : b_addr1), .h_wdata(h0 ? h_wdata0 : b_wdata1), .h_rdata(b_rdata),
        .gpio_in(gpio_in), .latch_out(latch_out), .latch_dir(latch_dir), .out_we(b_owe),
        .out_val(b_oval), .dir_we(b_dwe), .dir_val(b_dval), .te_we(b_tew), .te_val(b_tev),
        .te_d(b_ted), .pl_on(b_plon), .pl_pin(b_plp), .tk_pin(b_tk), .pau_pin(b_paup),
        .pau_on(b_pon), .pau_val(b_pval), .pau_hit(b_phit), .pau_d(b_paud), .ev_v(ev_v),
        .ev_t(ev_t), .ev_l(ev_l), .ev_lvl(ev_lvl), .tx_empty({b_txe1, tx_empty0}),
        .tx_data({b_txd1, tx_data0}), .tx_pop(b_tx_pop), .rx_full({b_rxf1, rx_full0}),
        .rx_push(b_rx_push), .rx_data(b_rxd), .tx_fifo_empty({b_txfe1, tx_fifo_empty0}),
        .rx_fifo_full({b_rxff1, rx_fifo_full0}), .irq(b_irq), .irq_mask(b_irqm),
        .fifo_split(b_fs), .pc(b_pc), .stalled(b_stalled), .late(b_late), .overrun(b_overrun));

    // iso.sby: f_a / f_b = SM 0's and its resources' flip-flops, f_pa / f_pb = SM 1's IRQ flags,
    // f_pau = SM 0 owns the PAU, f_l = the lines it owns (tk_pin's halves)
    wire [`ISO_W-1:0] f_a, f_b;
    wire [7:0]        f_pa, f_pb;
    wire [4:0]        f_wa, f_wb;       // a write of SM 1's to SM 0's IRQ flags: {it, flag, value}
    localparam        F_PAU = `ISO_PAU;
    localparam [1:0]  F_L = `ISO_L;     // lines and placers SM 0 owns
    localparam [1:0]  OWN = `ISO_P;

    reg f_init = 1'b1;
    always @(posedge clk) f_init <= 1'b0;

    always @(*) begin
        assume (f_pa == f_pb);
        assume (f_wa[4] == f_wb[4] && (!f_wa[4] || f_wa == f_wb));
        if (f_init)
            assume (f_a == f_b);
        else begin
            assert (f_a == f_b);
        end
        // SM 0's outputs, every clock, and those of the resources it owns
        assert (a_turn[0] == b_turn[0] && a_imem[7:0] == b_imem[7:0] && a_pc[7:0] == b_pc[7:0]);
        // values where they are written
        assert (a_owe[15:0] == b_owe[15:0] && (a_oval[15:0] & a_owe[15:0]) == (b_oval[15:0] & b_owe[15:0]));
        assert (a_dwe[15:0] == b_dwe[15:0] && (a_dval[15:0] & a_dwe[15:0]) == (b_dval[15:0] & b_dwe[15:0]));
        assert (a_tx_pop[0] == b_tx_pop[0] && a_rx_push[0] == b_rx_push[0]);
        if (a_rx_push[0])
            assert (a_rxd[15:0] == b_rxd[15:0]);
        assert (a_irq[7:0] == b_irq[7:0] && a_irqm[9:0] == b_irqm[9:0] && a_fs[4:0] == b_fs[4:0]);
        assert (a_stalled[0] == b_stalled[0] && a_late[0] == b_late[0] && a_overrun[0] == b_overrun[0]);
        if (h0)
            assert (a_rdata == b_rdata);
        if (OWN[0])
            assert (a_tew[0] == b_tew[0] && (!a_tew[0] || a_tev[0] == b_tev[0] && a_ted[7:0] == b_ted[7:0])
                    && a_plon[0] == b_plon[0] && a_plp[3:0] == b_plp[3:0]);
        if (OWN[1])
            assert (a_tew[1] == b_tew[1] && (!a_tew[1] || a_tev[1] == b_tev[1] && a_ted[15:8] == b_ted[15:8])
                    && a_plon[1] == b_plon[1] && a_plp[7:4] == b_plp[7:4]);
        if (F_L[0])
            assert (a_tk[4:0] == b_tk[4:0]);
        if (F_L[1])
            assert (a_tk[9:5] == b_tk[9:5]);
        if (F_PAU)
            assert (a_paup == b_paup && a_pon == b_pon && a_pval == b_pval && a_phit == b_phit
                    && a_paud == b_paud);
    end
endmodule
