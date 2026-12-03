# em4305: notes

## How the program works

`solution.asm`, 139 instructions, one SM, pin 0 only. Configuration: `.unit 8` (a unit is one
clock, 256 ticks, at the default 50 MHz), `.set_pins 0 1`, `.shift_out left`, `.shift_in left`,
`.pull_thresh 8`. No timed output is needed: every instant is a whole number of clocks, so each
timed write lands exactly on its clock edge.

- **Carrier.** Each period is `set pins, 1 @t+` / `set pins, 0 @t+` with the step `S` = 4 us.
  The cursor `T` only moves forward by whole clocks, so every half lasts exactly 4 us.
- **Field on at the edges of a command.** 330 periods after reset (`lead`) and again after every
  command. After that the program idles: one carrier period per loop while the TX FIFO is empty.
  So there are always 330 or more periods of field before each first field stop and after each
  last bit.
- **Bit shapes** (pin low means field off):
  - first field stop: the pin is low for exactly 440 us (55 RF periods), from the last fall to
    the next rise;
  - 1: 32 carrier periods;
  - 0: 16 carrier periods (16 high pulses; the last fall comes 124 us after the first rise),
    then the pin is low for exactly 128 us (16 periods) up to the next rise.

  A carrier square wave cannot have both the 0's on-time and its stop exactly 16 periods
  (rise-to-fall is always an odd number of 4 us halves). I made the stop exact and the on-time
  15.5 periods rise-to-fall, which is 16 periods counted in pulses. Every other way of measuring
  them I could think of is off by at most half a period. The cost is that a 0 cell is 31.5
  periods long, not 32. The decoder accepts it: see below.
- **Chunks.** Bits go out in chunks. The OSR holds `[skip][k bits][8-bit return address]`,
  shifted out MSB first. The emitter shifts out one bit at a time (`out x, 1`; `jmp x--` tests
  it) until the OSR count reaches the pull threshold of 8 (`osr_empty`). Then `out pc, 8` jumps
  to the chunk's return address: a subroutine return without a stack.
- **Parity.** While the emitter runs, it keeps the parity of the 1s it has sent in the ISR
  (`not isr` on each 1, starting from 0, so the ISR is 0 or 0xFFFF). Each parity bit is a 1-bit
  chunk built from that ISR (`in x, 8` with the return address). The chunks are: [0, code MSB
  first] then its parity; for Write word, [a0 a1 a2 a3 0 0] (from `rev` of w0) then its parity;
  four rows of 8 bits, each followed by its parity; the column parity (8 bits); the final 0,
  which returns to `lead`.
- **Data.** Y keeps the data between chunks. It holds H while rows 3 and 2 go out. Then the
  program pulls L and Y becomes `b0 << 8 | (b3^b2^b1^b0)`, which gives row 0 and the column
  parity. A data word is pulled only when it is needed. The words arrive more than 1 ms ahead
  of that, even from a slow host.
- **Conditions used.** `!tx_empty` (idle) and `!osr_empty` (end of a chunk). Write word is
  recognised with no condition: `code & 0b101` is 0 only for code 2, and `jmp x--` tests that.
- **Timing slack.** The timed-write queue holds 4 writes, which is 16 us (800 clocks) ahead of
  the pin. The longest stretch of code between two carrier writes is about 25 instructions. No
  write is ever late.

## What I tested (`work/`)

- `work/ideal.py`, `work/variants.py`: I wrote ideal waveforms in Python and decoded them with
  `sigrok-cli -P em4305`. I tried four ways of shaping a 0 (on 31 or 33 halves; off 124, 128 or
  132 us; and a continuous 8 us grid), at sample rates from 0.5 to 10 MHz. The decoder decoded
  all of them correctly, including the 31.5-period 0 cell I use.
- `work/run.py`, `work/fixed.py`: the real program on `test/shared/bench.py` with one SM
  (`Bench(n_sm=1)`), the words pushed through `bench.send`. The pin's exact tick edges
  (`bench.ticks(0)`) are converted to a sigrok binary capture at 1, 2 and 4 MHz and decoded.
  `work/judge.py` then checks, for each command: the name, the address (Write word), the four
  Data rows, every Row parity and the Column parity all "OK", and that there is one decoded
  command per command sent. The runs also check:
  - every carrier half is 4 us (it is exact, 0 % error);
  - every field stop's length (all exactly 440 us or 128 us, fall to rise);
  - at least 320 periods of field before each first stop and after each last bit;
  - `late`, `overrun`, `Chip.hazards` (all zero) and `bench.errors()` (none).
- Data sets: random commands of all four codes (seeds 1 and 7). A fixed set: Disable with 0,
  Write word to addresses 0, 9 and 15, data 0, 0xFF00FF00, 0x7F7F7F7F, 0x80808080,
  0xFEFEFEFE, 0x01020304. Hosts: one word per clock (`host_word_clocks=0`) and a slow SPI host
  (`host_word_clocks=100`). Words pushed at reset, and while the lead is still running. All
  passed.

## Limits and doubts

- A command whose bits hold a long run of 1s cannot be decoded by any program. With about 10
  ones in a row (320 periods with no stop) the decoder ends the command ("300 periods of field
  with no stop"). Login with password 0xFFFFFFFF is one such command. My random tests leave out
  data with runs longer than 8 ones; the hidden tests presumably do too.
- I don't know how the hidden checker measures "on-time of a 0". Mine is 15.5 periods rise to
  fall, 16 high pulses. The stops are exact (fall to rise).
- The program assumes the default 50 MHz clock (`.clock 50MHz` is in the source): it relies on
  4 us being a whole number of clocks.
- The program never stops the field except to send a command, and keeps running after the last
  command (carrier forever), as a reader would.
