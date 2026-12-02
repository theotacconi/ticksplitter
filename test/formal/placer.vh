// test/formal/placer.sby, in ticksplitter's scope (ticksplitter.v includes it as
// ticksplitter_props.vh): a timed output's edge from the core (te_*) leaves at the next rising
// edge with the select place(delay, G) of the G in use, its level on the pin's flip-flop unless a
// PAU drives that pin. The core and FIFOs are cut (any outputs), so this holds whatever they do;
// placement.sby proves what the SM gives. Two products serve the 2 shared placers and the PAU;
// no solver shows place(a, G) = place(b, G) from a = b under a condition, so the claim is split:
// the operand of the product that reaches each placer is that placer's delay (op), and that
// product is what the select register takes. place() itself is the RTL's definition of a select
// (its taps are measured in ps by test/test.py and the gate-level runs).
reg f_init = 1'b1;
always @(posedge clk) f_init <= 1'b0;
always @(*) if (f_init) assume (!rst_n);

// the core's contract, proved in sm_pins.vh: edges only on the placers in use, on two pins
always @(*) begin
    assume ((te_we & ~pl_en) == 2'b00);
    assume (!(pl_en == 2'b11 && pl_pin[3:0] == pl_pin[7:4]));
end

// the operands of the two products: x, a timed write (placer 1's when both have one);
// p, placer 0's when both have one, else the PAU's delay
wire [7:0] op_x = te_we[1] ? te_d[15:8] : te_d[7:0];
wire [7:0] op_p = &te_we ? te_d[7:0] : pau_d;

genvar f_b;
generate
    for (f_b = 0; f_b < 2; f_b = f_b + 1) begin : g_f_out
        wire       both = f_b == 0 && te_we[1];
        wire [7:0] op   = both ? op_p : op_x;          // the operand placer f_b's select takes
        wire [3:0] pin  = pl_pin[4*f_b +: 4];
        reg        we, lvl, own;
        reg  [8:0] n;
        reg  [3:0] at;
        always @(posedge clk) begin
            we  <= rst_n & te_we[f_b];
            n   <= both ? place(op_p, pl_g) : place(op_x, pl_g);
            at  <= pin;
            lvl <= te_val[f_b] ^ inv_d[pin];
            own <= ~pm_d[pin];
        end
        always @(*) if (!f_init && rst_n) begin
            if (te_we[f_b])
                assert (op == te_d[8*f_b +: 8]);
            if (we) begin
                assert (pl_n[9*f_b +: 9] == n);
                if (own)
                    assert (pad_q[at] == lvl);
            end
        end
    end
endgenerate

// not vacuous: both placers place an edge in one clock, off the clock edge
always @(*) if (!f_init && rst_n)
    cover (g_f_out[0].we && g_f_out[1].we && pl_n[8:0] != 9'd0 && pl_n[17:9] != 9'd0);
