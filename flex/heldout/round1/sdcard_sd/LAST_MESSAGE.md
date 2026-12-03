(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

`solution.asm` (101 instructions) passes every check on my bench: 12 seeds, one SM, my own card model. Pushed words match the card's bits or are 0xFFFF; no late, overrun, hazard or contention; timing limits hold. sigrok's `sdcard_sd` decoder reads every command correctly, except after a 136-bit (R2) response, where it gets lost.

How it works: CLK made with timed writes, 2 us a half period (250 kHz), high when idle, stopped between commands. The PAU sends the command on CMD clocked by our own CLK pin, each bit 80 ns after a falling edge, appending CRC7 itself. CMD driven from the start bit to mid end-bit, then released. After the end bit, looks for a start bit on each of the next 66 rising edges; reads 48 or 136 bits, packs MSB first into 16-bit words (9th word of R2 padded with 8 zeros); else pushes 0xFFFF. 80 cycles before the first command, 10 after every exchange. All three host words read before the clock starts.

Tests: card answering CMD2, 3, 8, 9, 13, 55, ACMD41, checking CRC, answering 20-60 ns after a falling edge, 2-64 cycles after the end bit; identification sequence plus random commands, some unanswered; hosts at 1, 100, 3000 clocks a word.

Open points: the installed decoder reads CMD2/CMD9 answers as 48-bit and may report fake host commands after them (the line's bits are right); 66-edge window slightly longer than 64; response length 3 treated as none.

Two slips outside the work directory: one backgrounded shell command ran in /home/theo/dev/ticksplitter, listing that directory, and ran `rm -f log_*.txt dbg.py dbg2.py out.bin run_*.vcd` there. git status unchanged.
