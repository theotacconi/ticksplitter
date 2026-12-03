# am230x: notes

## How solution.asm works

- Pin 0 (SDA) is open drain (`.open_drain 0`). The program sets the level to 1 (released) and
  only then sets the direction, so the direction and the level never change in the same clock (no
  `enable` hazard). After that it only writes the level: 0 pulls low, 1 releases.
- `.unit 15`: one unit is 2^15 ticks = 128 clocks = 2.56 us at 50 MHz.
- A request: `pull block` (the word's value is ignored), `mov isr, null`, SDA low, then
  `time now + 400` and `time + 400` give a start signal of 800 units = 2.048 ms (allowed:
  1 to 20 ms). Then SDA is released.
- Channel A (`.tick_a 0`) records every SDA edge with its exact instant. `flush a` runs just
  before the release, which drops our own falling edge and the last release of the reading
  before. It runs again 10.24 us after the release, which drops our own rising edge. The sensor
  can answer 20 us after the release at the earliest, so none of its edges are lost.
- The program skips three events: the response low, the response high and the first bit's low.
  Then for each of the 40 bits it takes the rising edge (`time event + 0`, so T is that edge)
  and the falling edge, and `time x` gives X = (E - T) >> 15, the length of the high phase in
  units. A 0 (22 to 30 us) gives 8 to 11, a 1 (68 to 75 us) gives 26 to 29, so bit 4 of X is
  the data bit (the threshold is 40.96 us). `jmp x 4` selects which bit to shift in.
- `.shift_in left` with autopush at 16 sends humidity, then temperature, as 16-bit words, MSB
  first. After 40 bits a plain `push` sends the checksum in bits 7..0. The checksum is not
  checked.
- After that push, the program waits for one more event: the sensor's final release, after its
  45 to 55 us end low. Only then does it go back to `pull`. A request that is already queued
  (for example when the host does not leave the 2 s gap) can therefore never pull SDA while the
  sensor still owns it.
- No timed output is used, because nothing on the output needs sub-clock placement. So the placer
  hazards "back to back" and "held" cannot happen. Nothing is timed with `@t`, so `late` is never
  set either. At most 3 events are queued at any moment (overrun happens at 5).

## What I tested (test_am230x.py, in this directory)

- The bench uses the model with one SM and a pull-up on pin 0. The sensor device answers the
  start signal with sub-clock edges at random instants. Each duration is drawn edge by edge
  within the datasheet ranges, including T_go from 20 to 200 us. MODE selects how: `uniform`,
  `min`, `max`, or `ends` (each edge at a random end of its range).
- Frames are random. Half of them are arbitrary 16-bit values, and some have bad checksums.
- The sensor flags any pull by the chip during its answer, and any start signal outside 0.8 to
  20 ms (measured: 2048.1 us).
- The test writes the pin's exact changes (`bench.ticks(0)`) to a VCD file at 10 ns resolution
  and runs `sigrok-cli -P am230x`. It checks that the Byte annotations equal the bytes sent, and
  that the three words per reading equal them. It also checks `bench.errors()`, `late`,
  `overrun` and `Chip.hazards` (all zero), and in one run that the chip never drives pin 0 high.
- Variants tried: random seeds, `TICKSPLITTER_SEED=9`, every MODE, an SPI-paced host
  (`HWC=100`), no gap between readings (`GAP=0`), and all requests pushed at once (`GAP=-1`).
  All pass.

## Unsure / not done

- I assume a 50 MHz clock (`.clock 50MHz`, the default). At another clock the start signal and
  the bit threshold scale with it. At 50 MHz the start signal is 2.05 ms, and the threshold sits
  midway in the gap between the 0 and 1 ranges.
- There are no timeouts. If the sensor never answers or loses an edge, the program waits forever
  for the next edge (the hidden sensor always answers).
- I could not read the decoder's source, so how the decoder behaves outside these tests is
  inferred only from runs.
