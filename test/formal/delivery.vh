// test/formal/delivery.sby, in ticksplitter's scope (ticksplitter.v includes it as
// ticksplitter_props.vh): each event a timed input's front end gives (tk_*: tick_in.sby proves
// them) reaches its SM in the next clock, with the level after it and an instant inside the half
// clock it came from: the low half ends at the rising edge 256 (now - 1), the high half at
// 256 (now - 1) + 128. Converted instants only (TICK_CFG raw off); the SMs and FIFOs cut.
reg f_init = 1'b1;
always @(posedge clk) f_init <= 1'b0;
always @(*) if (f_init) assume (!rst_n);

wire [31:0] f_mid = {now - 24'd1, 8'd0};     // the rising edge that ended the low half
genvar f_c;
generate
    for (f_c = 0; f_c < NC; f_c = f_c + 1) begin : g_f_ch
        wire [31:0] t0 = ev_t[64*f_c +: 32], t1 = ev_t[64*f_c + 32 +: 32];
        wire [31:0] before = f_mid - t0, after = t1 - f_mid;
        always @(*) if (!f_init && rst_n && !raw_d) begin
            if (tk_ev[2*f_c])
                assert (before <= 32'd128);
            if (tk_ev[2*f_c + 1])
                assert (after <= 32'd128);
            // the level after each: the high half's is the line's; the low half's, the one
            // before the high half's edge
            assert (ev_l[2*f_c + 1] == tk_lvl[f_c]);
            assert (ev_l[2*f_c] == (tk_lvl[f_c] ^ tk_ev[2*f_c + 1]));
        end
    end
endgenerate
// what the SM receives is what the front end gave, every clock (ts_sm's ev_v, ev_t, ev_l)
always @(*) if (!f_init && rst_n)
    cover (tk_ev[1:0] == 2'b11 && !raw_d && ev_t[31:0] != f_mid && ev_t[63:32] != f_mid);
