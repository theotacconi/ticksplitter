(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

`solution.asm` (42 instructions, pin 0 only, no timed output, PAU or timed input) and `NOTES.md` written; every test on the 1-SM model passes. One risk outside my control: in one continuous capture, sigrok's dmx512 decoder does not find the Break of a packet that follows one with fewer than 512 slots.

How it works: `.unit 8` (one clock), a bit 200 units = 4.000 us. Pull N; BREAK starts at once: 120 us plus (22 - N) x 48 us when N < 22 (>= 1240 us break to break). Start code pulled during the BREAK; MAB 16 us. N + 1 frames: start, 8 data LSB first, 2 stop, then a 4 us mark, `@t+` with a 4 us step; each value from a blocking pull then `time at least now + 4`. The 4 us mark between slots: with frames back to back the decoder takes the next start bit's falling edge as the end of the previous frame and shifts every channel by a bit.

Tests: 12 runs (2 seeds, hosts at 1, 100, 300 clocks a word, with and without pull-up), N = 1, 2, 3, 20, 71, 256, 287, 512; no late/overrun/hazard/contention; own pin decoder for BREAK, MAB, 4 us grid, data, break to break; sigrok on the whole capture and each packet cut out; hosts at 3000 and 7000 clocks a word; N = 22, 23, 24.

Risks: breaks after a short packet missed by the decoder in a continuous capture (any standard waveform); an idle 88 us - 1 s before a BREAK may be read as an inverted BREAK; decoder fails at 3 MHz and 0.5 MHz sampling whatever the transmitter; assumes 50 MHz.
