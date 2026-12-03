(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

Handed in `solution.asm` (173 words) and `NOTES.md`. Passes every test I wrote, except when the host sends words at a middling rate (about 8 to 50 clocks per word): there it can split a message and break the output.

How it works: set drives AUDCK and nAUDSYNC, out drives AUDATA0..3, timed output 0 places AUDCK edges. Each AUD cycle is 5 clocks (100 ns); AUDCK rises on a clock edge, falls 640 ticks earlier. Up to three timed writes per cycle; data lands 40 ns before the rising edge. `out pc, 16 auto` on the count word jumps to one unrolled path per count; `.pull_thresh 4` fetches the next host word for free. The 1-nibble message is exactly 10 instructions in 10 clocks; each path takes the next count word and jumps into its path: no idle cycle between queued messages. Idle cycles keep AUDCK running; on a new word the program waits for all three words.

Tests: sigrok aud on fixed, back-to-back 1/2/8-nibble runs, repeating patterns, 10 random streams of 80 messages plus 100 random; addresses matched; every period 1280 ticks, 640/640; no change within 10 ns of a rising edge; no late, overrun or hazard; tightest timed write 2.5 clocks ahead; seeds 1-3.

Limits: passes with a host at 0-6 clocks a word and at 96-100 (SPI host); fails between about 8 and 50 clocks a word (dispatch before the address words arrive). Assumes 50 MHz. AUDCK low ~18 clocks after start. Did not read the decoder's source.
