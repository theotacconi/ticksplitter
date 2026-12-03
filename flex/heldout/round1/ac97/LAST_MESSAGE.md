(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

`solution.asm` is done (174 of 256 instructions) and passes every test I ran on the model and the bench.

How it works: the PAU runs on BIT_CLK as an external clock on channel B (`.pau code=nrz ext cpol=0 cpha=1`), shifting SDATA_OUT on rising edges and sampling SDATA_IN on falling edges. 8-bit `out pins` stall until the PAU's queue has room, which ties the program to BIT_CLK. SYNC: each frame anchored on the PAU taking bit -9, then two timed writes (unit 64 ticks: `time now + 131`, `time + 260`), re-anchored every frame so +-50 ppm never builds up. RX turned on 3 clocks after an anchored out; after dropping 5 bits each `in pins, 8` takes frame bits 8i+4..8i+11. One straight-line body per frame kind; a decision after bits 240..247 picks the next from the TX FIFO. RESET# low 2 us.

Tests: own codec model (BIT_CLK 2-20 us after RESET#, +-50 ppm, random phase, SDATA_IN 0-400 ticks late); every SYNC/SDATA_OUT edge >= 10 ns from BIT_CLK falling edges (closest 28 ns); requests and answers exact; no late, contention, overrun, hazard; sigrok ac97 at 100 MHz-1 GHz equal to the requests; 24+ seeds, hosts at 1/100/300/1000 clocks a word, 250-frame runs of 120 requests.

Unsure: assumes 50 MHz; SYNC falls at the edge starting slot 0's last bit (16 cycles high, per Intel); idle frames send tag 0x0000; the answer is pushed without checking tag/address; a read takes two frames; ready checked only at the start; push noblock drops an answer if the RX FIFO is full.
