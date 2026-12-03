# ir_rc5: notes

## How `solution.asm` works

Everything runs in software on one SM, no PAU. Both pins are timed outputs (`.timed_out 0, 1`),
and every pin change is one `set pins, v @t` on the 2-pin group `.set_pins 0 2` (bit 0 = pin 0,
the receiver-module line; bit 1 = pin 1, the LED drive). So pin 0 and pin 1 are written
together, and each edge lands on its tick.

Time base (50 MHz, the assembler's default clock; `.unit 3`, a unit is 8 ticks):

| Quantity | Units | Value |
|---|---|---|
| carrier period P | 44444 | 27.7775 us (36.0004 kHz, -10 ppm) |
| high time D (`.x`, moved to `S` by `time step x`) | 13000 | 8.125 us, 29.25 % duty |
| low time P - D (`.y`) | 31444 | |
| half bit | 32 P | 888.88 us |
| frame slot | 4096 P | 113.777 ms |

- Start: `set pins, 1` (pin 0 high, pin 1 low), then `set pindirs, 3` a clock later, so a level
  and its enable never change together. `S = D`.
- Per word: `pull block`, then `time at least now + 511` (511 units = 4088 ticks): after idle the
  frame starts 82 ns from now, while a word that was waiting keeps `T` on the slot the previous
  frame left (4096 P after its start).
- The 14 frame bits are built in the ISR (shift left): `in x, 2` with X = 3 (the two start bits)
  then `in osr, 12` (toggle, address, command), so bits 15..12 of the host word are ignored. That
  goes back to the OSR (shift left, pull threshold 16), and after `out null, 2` the bit loop runs
  until `osr_empty`.
- Each bit is two half bits of 32 periods each. `out x, 1`, `jmp x--` picks the order: a 1 is
  "no carrier, carrier", a 0 the reverse (Manchester as RC-5 defines it).
  - Carrier half: `set pins, 0 @t` at the half's start (pin 0 falls, or stays low), `time + 128`
    (80 ns), then 32 times `set pins, 2 @t+` (pin 1 rises, `T += D`), `set pins, 0 @t` (falls),
    `time + y`; then `time - 128` back on the half-bit grid. Two carrier halves in a row make one
    64-pulse burst with the carrier phase unbroken.
  - No-carrier half: 32 times `set pins, 1 @t+` and `time + y`: the first write is pin 0's rise
    at the half's start, the others rewrite the same levels (no edge) and only pace `T`.
- After the frame (28 half bits = 896 P), the gap loop does the same as a no-carrier half for
  16 x 200 = 3200 periods (outer counter: the ISR's count, `in null, 1` until `isr_full`), so the
  next slot is exactly 4096 P after this frame's start. Its first write also raises pin 0 when the
  frame ended on a carrier half.
- The program never runs more than the 4-entry timed-write queue ahead; every timed write is issued
  hundreds of clocks before its instant (the shortest lead is the frame start after idle,
  about 7 clocks).

## What I tested (`test_rc5.py`, on `test/shared/bench.py`, 1 SM, pull-up on pin 0)

The script runs the program on the bench, then checks on the pin ticks: every pin 0 interval
within 1 % of 888.9 / 1777.8 us; frames start low and end high; inside every low stretch of
pin 0 the carrier has 32 or 64 pulses, a period within 1 % of 27.778 us, a high time of 25 to
33 %, a first rise 0 to 1 us after pin 0 falls (it is 80 ns), a last fall before pin 0 rises;
no carrier pulse outside a burst. It feeds pin 0 as a 1 us VCD to
`sigrok-cli -P ir_rc5` (active low, standard) and compares Address / Command / Togglebit with
the words; it also requires no `late`, no `overrun`, no `Chip.hazards`, and no bench errors.

Scenarios (each also prints the spacing of the frames' first edges):

- `quick`: one frame.
- `b2b`: three words pushed at once (0x0FFF, 0x0000, random): spacing must be 113.777 ms.
- `late`: a second word pushed 15 ms after the first frame's slot ended: starts at once.
- `mid`: a second word pushed during the first frame's gap: starts on the slot.

Also `quick1`..`quick3`: one frame each, other random words.

Results, all with no errors (timing, decode, `late`, `overrun`, hazards):

| Scenario | Words | Decoded (address, command, toggle) | Frame spacing |
|---|---|---|---|
| quick | 0x79b | (30, 27, 0) | - |
| quick1..3 | 0xe78, 0xe75, 0x575 | (25, 56, 1), (25, 53, 1), (21, 53, 0) | - |
| b2b | 0xfff, 0x000, 0x75c | (31, 63, 1), (0, 0, 0), (29, 28, 0) | 113.77664 ms, 113.77664 ms |
| late | 0xf81, 0x46b | (30, 1, 1), (17, 43, 0) | 129.31 ms (second pushed late, started at once) |
| mid | 0x555, 0xaaa | (21, 21, 0), (10, 42, 1) | 113.77664 ms |

On the first b2b run the decode came out in the wrong order. That was a bug in the test script:
`sorted()` on (clock, word) pairs reordered words pushed in the same clock. After fixing the
script, the run above passes.

## Unsure

- The frame start after an idle line is `now + 4088 ticks` (82 ns) after the `pull`: "no fixed
  delay" read as "starts as soon as the program has the word".
- The carrier's first rise is 80 ns after pin 0 falls rather than on the same tick, so that it is
  "after" whether the check is strict or not.
- The 1 % checks assume the 50 MHz clock the program's constants are computed for.
- The bench runs about 21000 clocks a second, so each scenario takes minutes; I ran the four above,
  not a wide random sweep (the bit order and decode are the same code for every word).
