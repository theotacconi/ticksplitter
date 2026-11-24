// tb_tick.v - tick_in with the tick line's model: random edges at least MIN_GAP ns apart, both
// polarities. Logs every edge ("E time") and every event ("V close k": the falling or rising
// edge that froze the bank, the code). test_tick.py compares them.
`timescale 1ns / 1fs
module tb_tick;
    reg clk = 0, rst_n = 0, din = 0;
    wire [1:0] ev;
    wire [7:0] k0, k1;
    wire       lvl;
    tick_in dut (.clk(clk), .rst_n(rst_n), .din(din), .ev(ev), .k0(k0), .k1(k1), .lvl(lvl));
    defparam dut.u_line.TAP = `TAP;

    always #10 clk = ~clk;

    integer f, n, seed = `SEED;
    real gap;
    initial begin
        f = $fopen(`OUT, "w");
        #95 rst_n = 1;
        #100;
        for (n = 0; n < `NEDGES; n = n + 1) begin
            gap = `MIN_GAP + ({$random(seed)} % 100000) * `SPAN / 100000.0;
            #(gap) din = ~din;
            $fwrite(f, "E %.6f %0d\n", $realtime, din);
        end
        #100 $fclose(f);
        $finish;
    end

    // read before this edge's update: registered at the rising edge r 20 ns ago, of the halves
    // ended at r - 20 and r - 10
    always @(posedge clk) if (rst_n) begin
        if (ev[0]) $fwrite(f, "V %.6f %0d\n", $realtime - 40.0, k0);
        if (ev[1]) $fwrite(f, "V %.6f %0d\n", $realtime - 30.0, k1);
    end
endmodule
