(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

`solution.asm` is finished and passes every test I ran on the model with one SM. The em4305 decoder read every command correctly with all parities OK; no late, overrun or hazard; every timing limit met.

How it works: one unit = one clock at 50 MHz; each 4 us carrier half is one timed write (`set pins @t+`). 330 periods of field after reset and after every command; carrier kept going one period at a time while idle. First stop 440 us low; a 0 is 16 periods then 128 us low; a 1 is 32 periods. Bits go out in chunks with an 8-bit return address and `out pc, 8` as a subroutine return. Row parity counted in the ISR, column parity in Y. Write word told apart by `code & 5 == 0`.

Tests: random commands of all four codes plus edge cases (Disable with data 0, addresses 0/9/15, 0xFF00FF00, 0x7F7F7F7F), decoded at 1, 2, 4 MHz sampling; hosts at one word per clock and 100 clocks per word; words at reset or during the opening field.

Doubts: a 0's on-time is 15.5 periods first rise to last fall (16 counted in pulses), the stop exact; about 10+ consecutive 1s (e.g. Login 0xFFFFFFFF) cannot be decoded by any program because the decoder ends the command after 300 periods without a stop; random tests left such data out. Assumes 50 MHz.
