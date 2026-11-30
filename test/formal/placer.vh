// test/formal/placer.sby, in ticksplitter's scope (ticksplitter.v includes it as
// ticksplitter_props.vh): a timed output's edge that an SM gives (te_*) leaves at the next rising
// edge with the select place(delay, G) of the G in use, its level on the pin's flip-flop unless a
// PAU drives that pin. The SMs and FIFOs are cut (any outputs), so this holds whatever they do;
// placement.sby proves what the SM gives. Two products serve an SM's two outputs and its PAU;
// no solver shows place(a, G) = place(b, G) from a = b under a condition, so the claim is split:
// the operand of the product that reaches each output is that output's delay (f_op), and that
// product is what the select register takes. place() itself is the RTL's definition of a select
// (its taps are measured in ps by test/test.py and the gate-level runs).
reg f_init = 1'b1;
always @(posedge clk) f_init <= 1'b0;
always @(*) if (f_init) assume (!rst_n);

genvar f_s, f_b;
generate
    for (f_s = 0; f_s < N_SM; f_s = f_s + 1) begin : g_f_sm
        // the SM's contract, proved in sm_pins.vh: edges only on its timed outputs in use, each
        // claimed (tout), on two pins, none a higher SM has
        always @(*) begin
            assume ((tout_on[2*f_s +: 2] & ~tout[10*f_s + 8 +: 2]) == 2'b00);
            assume ((te_we[2*f_s +: 2] & ~tout_on[2*f_s +: 2]) == 2'b00);
            assume (!(tout_on[2*f_s +: 2] == 2'b11 && tout[10*f_s +: 4] == tout[10*f_s + 4 +: 4]));
            assume ((tout_on[2*f_s +: 2] & lost[2*f_s +: 2]) == 2'b00);
        end
        // the operands of its two products: x, its timed write (output 1's when both have one);
        // p, output 0's when both have one, else the PAU's delay
        wire [7:0] op_x = te_we[2*f_s + 1] ? te_d[16*f_s + 8 +: 8] : te_d[16*f_s +: 8];
        wire [7:0] op_p = &te_we[2*f_s +: 2] ? te_d[16*f_s +: 8] : pau_d[8*f_s +: 8];

        for (f_b = 0; f_b < 2; f_b = f_b + 1) begin : g_f_out
            localparam C = 2 * f_s + f_b;
            wire       both = f_b == 0 && te_we[2*f_s + 1];
            wire [7:0] op   = both ? op_p : op_x;          // the operand output C's select takes
            wire [3:0] pin  = tout[10*f_s + 4*f_b +: 4];
            reg        we, lvl, own;
            reg  [8:0] n;
            reg  [3:0] at;
            always @(posedge clk) begin
                we  <= rst_n & te_we[C];
                n   <= both ? place(op_p, pl_g) : place(op_x, pl_g);
                at  <= pin;
                lvl <= te_val[C] ^ inv_d[pin];
                own <= ~pm_d[pin];
            end
            always @(*) if (!f_init && rst_n) begin
                if (te_we[C])
                    assert (op == te_d[8*C +: 8]);
                if (we) begin
                    assert (pl_n[9*C +: 9] == n);
                    if (own)
                        assert (pad_q[at] == lvl);
                end
            end
        end
    end
endgenerate

// not vacuous: both outputs of SM 0 place an edge in one clock, off the clock edge
always @(*) if (!f_init && rst_n)
    cover (g_f_sm[0].g_f_out[0].we && g_f_sm[0].g_f_out[1].we && pl_n[8:0] != 9'd0 && pl_n[17:9] != 9'd0);
