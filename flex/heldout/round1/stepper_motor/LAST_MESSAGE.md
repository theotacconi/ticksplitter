(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

The program (80 instructions) passes everything I tested, with one exception: at the largest periods sigrok's stepper_motor decoder rounds the speed to whole steps per second; at P = 2^31 - 1 it prints "6" for 5.96 Hz (0.67 % off), although the edges are exactly P apart.

How it works: STEP on timed output 0, DIR an ordinary pin, `.unit 0`, one condition slot (`passed`). P is added as 65536 x HI + LO: each 65536 from a dummy write (`set pindirs, 1 @t+`, step register 0xFFFF) plus `time + 1`. STEP high 2.0 us, low P - 2.0 us. X = LO, ISR = HI, OSR = steps left; direction in bit 15 of HI. Between moves: pulls the next move, deadline ~92 clocks after the last rising edge: before it, DIR changes 2 us after the last rising edge and the first step comes exactly P later; after it, DIR ~8 clocks after the move is in and the first step 2 us later.

Tests: no late/overrun/hazard; intervals within 2 ticks (all exact); high/low >= 1.9 us; DIR timing and level; decoder positions equal to the running sum and speed within 0.5 % of 1/P; P = 51200, 65535/65536/65537, random chained moves, 400 steps, slow host, arrival sweep around the last step, P = 2^31 - 1.

Open points: the decoder's speed across the wait before a move sent after the previous move's last step cannot match 1/P (assumed excluded); decoder rounding below ~200 Hz affects any program; N = 0 read as 65536. One late-action bug found and fixed during testing.
