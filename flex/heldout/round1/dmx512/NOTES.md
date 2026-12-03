# dmx512 transmitter: notes

## How it works

`solution.asm`, 42 instructions, one SM, pin 0 only (`.set_pins 0 1`, `.out_pins 0`,
`.pin_mask 0`), no timed output, no PAU, no timed input.

- `.unit 8`: a unit is one clock (256 ticks, 20 ns at 50 MHz). A DMX bit is 200 units =
  4.000 us exactly. Every edge falls on a clock edge, so plain timed writes are exact; there is
  no placer, so the placer hazards can't happen.
- Start: the line is driven high, `S = 200` (one bit), and `T = now + 10 us`, which gives a short
  mark before the first BREAK.
- Per packet:
  1. `pull` N, `X = N`. `time at least now + 4`, then `set pins, 0 @t`: the BREAK starts as soon as
     N arrives, or right after the last frame of the previous packet when the host is ahead.
  2. BREAK = 120 us (a 12 x 500-unit loop), plus `(22 - N) x 48 us` when N < 22
     (`Y = 22 - N`; bit 15 of Y skips the padding when N > 22). So every packet, from its BREAK
     to the next BREAK, lasts at least 120 + 16 + 23 x 48 = 1240 us (rule: >= 1204 us). The
     padding goes into the BREAK and not into the mark before the next one, so the line never
     sits high for long between packets (see the decoder notes below).
  3. `pull` the start code (during the BREAK), `time at least now + 4` (a late host lengthens the
     BREAK and nothing is late), `set pins, 1 @t`: MARK AFTER BREAK, 16 us.
  4. N + 1 frames (`jmp x--`): `set pins, 0 @t+` start bit, 8 x `out pins, 1 @t+` (OSR shifts
     right: LSB first), `set pins, 1 @t+` then `time + 400`: 2 stop bits and a 4 us mark after
     every frame, i.e. one frame every 48 us. Each next value is pulled with a blocking `pull` and
     `time at least now + 4`: when the host keeps up, T stays on the 48 us cadence; when it is
     late, the line stays in mark and the next frame starts 4 clocks after the word arrives.
- The program runs ahead of the line: the 4-entry timed-write queue holds the next edges, and
  `out`/`set` stall when it is full. Every timed write issues well over 2 clocks ahead of its
  instant.

Timing produced (50 MHz): bit 4.000 us (0 % error), BREAK 120 us to ~1.18 ms, MAB 16 us,
inter-slot mark 4 us (longer only if the host is late), BREAK to BREAK 1240 us for N <= 22,
136 + 48 (N + 1) us above (24.76 ms for N = 512).

## Why the 4 us mark between slots

Found by testing sigrok's `dmx512` decoder (sigrok-cli 0.7.2) on synthetic waveforms and on the
bench's captures: with frames back to back (no mark between them, legal per E1.11) the decoder
samples the next start bit's falling edge as the end of the previous frame and decodes every
channel after the start code wrong ("Invalid start bit", values shifted by a bit). A mark of
0.5 us decoded correctly at 2 to 50 MHz sampling and 1 us at 1 MHz too; 4 us (one bit) leaves
margin at every sample rate tried (1, 2, 4, 5, 8, 10, 12.5, 16, 20, 25, 50 MHz, VCD at 10 ns).

## What I tested (`test_dmx.py`, `exp/`)

`test_dmx.py` loads `solution.asm` into a 1-SM bench, pushes random packets (N from 1 to 512,
including 1, 2, 3, values around 22/23 and 512; start codes 0 and random) through `bench.send`
with the host at 1 word per clock, 1 per 100 and 1 per 300 clocks, pull-up on pin 0 or not, and
checks:

- no `late`, no event `overrun`, `Chip.hazards` empty, no contention, every word taken, the line
  high at the end;
- my own decoder of `bench.ticks(0)`: BREAK 92 us to 1 s, MAB 12 us to 1 s, every edge of a frame
  on the 4 us grid of its start bit, start/stop bits right, data equals the host's packet,
  BREAK to BREAK >= 1204 us;
- sigrok `dmx512` on a VCD of the whole capture, and on each packet cut alone (from the BREAK,
  5 us and 60 us before it, up to the next BREAK): Break, Start code and Channel 1..N equal the
  host's packet, no error annotation.

All configurations passed (see Results below).

## Unsure / could not make work

- **sigrok's decoder only finds a Break again after 513 frames.** After a frame it waits for the
  next edge and reads a frame; it goes back to searching for a BREAK only once the channel count
  passes 512 (and an invalid stop bit does not reset it). So in one continuous capture, the
  packet after a packet with N < 512 is read as more channels of the first packet (its BREAK as a
  channel of value 0) and gets no "Break" annotation. No legal waveform avoids this (between
  slots and before a BREAK the line must be in mark, so there is nothing to give the decoder
  extra frames). In my tests every packet decodes when the capture is cut per packet, and in a
  whole capture every packet up to and including the first one with N < 512 decodes.
- **Idle before the first BREAK.** The decoder takes any steady level of 88 us to 1 s as a BREAK,
  high or low. The program keeps its own lead short (10 us) and the gap between packets short
  (4 us when the host is ahead), but if the host pushes the first packet (or a later one, after
  the line has idled) 88 us to 1 s after the line went high, the decoder may take that idle mark
  as an inverted BREAK. The line must stay high while no packet is pending, so the program can't
  prevent it.
- Durations assume the 50 MHz clock (`.clock 50MHz`); at another clock every duration scales.
- A host that stalls more than 1 s in the middle of a packet would stretch a BREAK, MAB or mark
  past the 1 s limit; the program cannot invent data, so it waits in a legal level.

## Results

`python3 test_dmx.py 0 1`: 12 runs (2 seeds x host at 1 / 100 / 300 clocks a word x pull-up or
not), packets of N = 1, 1, 2, 512, 1, 71 and 3, 2, 20, 1, 256, 287: all pass, 0 failures. BREAK
to BREAK measured 1240.0 us for every N <= 22, 12472 us for N = 256, 24760 us for N = 512.
Extra runs: a host slower than the line (one word per 3000 and per 7000 clocks: marks between
slots stretch, nothing late) and N = 22, 23, 24 at the padding boundary (1240 / 1288 us): pass.
Sample-rate sweep of the decoder on the same timing (`exp/rates.py`): decodes at 1, 2, 4, 5, 6,
7, 8, 10, 12, 12.5, 16, 20, 24, 25, 48, 50, 100 MHz; fails at 0.5 MHz (2 samples a bit) and at
3 MHz, where the decoder's float rounding makes its bit 11 samples instead of 12 (8 % short),
whatever the transmitter does within the 2 % bit tolerance.
