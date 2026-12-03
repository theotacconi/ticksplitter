(Solver's final reply, 2026-12-03; session paused by an API rate limit at ~00:40, resumed at 02:10 with "continue exactly where you stopped".)

The program (46 instructions) passes every scenario I tested on the model with one SM: sigrok's ir_rc5 decoder reads the right Address, Command and Toggle for every frame, all timing limits hold, no late, overrun or hazard.

How it works: both pins timed outputs, each change one `set pins, v @t` writing both. Unit 8 ticks at 50 MHz: carrier 27.7775 us (10 ppm off 36 kHz), high 29.25 %, half bit 32 periods (888.88 us), frame slot 4096 periods (113.777 ms). 14 frame bits built in the ISR; host bits 15..12 ignored. A burst's first rise 80 ns after pin 0 falls; two carrier halves in a row make one 64-pulse burst. After the frame, 3200 carrier-free periods so the next slot is exactly 4096 periods after the frame started; a later word starts ~82 ns after it is pulled.

Tests: 4 single frames, back to back (3 words at once: 0xfff, 0x000, random) spaced 113.77664 ms, a word pushed mid-gap, a late word; every pin 0 interval, pulses per burst, carrier period and duty, first rise within 1 us, no carrier outside a burst. A test-script bug (reordering words pushed in the same clock) was fixed.

Unsure: assumes 50 MHz; "no fixed delay" read as ~82 ns; no wide random sweep (bench slow).
