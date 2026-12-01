# The held-out round: pre-registration

Written and committed before the draw. Nothing here changes after it; a change is a new round.

## Question

Given a protocol no Ticksplitter program speaks, drawn at random from a list we did not write, can
someone who knows only the programmer's documentation and the simulator write a program the chip
runs it with, judged by tests they never see?

## Pool

sigrok's protocol decoders (libsigrokdecode), as the dev container installs them (Ubuntu 24.04,
`libsigrokdecode4` 0.5.3-4build3), with these cuts, in `flex/heldout/pool.py`:

- the decoder reads logic channels itself (`inputs = ['logic']`), not another decoder's output;
- it needs at most 13 channels, the chip's pin positions with a pad (`sim/model/HOST.md`, Pins);
- it is a protocol: not a measurement tool (counter, guess_bitrate, jitter, timing, pwm,
  signature), not a processor's own bus or static levels (z80, mcs48, parallel, seven_segment);
- its standard's clock is at most 25 MHz, the fastest square wave a 50 MHz chip drives (cuts lpc);
- no Ticksplitter program speaks it yet (can, dali, i2c, i2s, ir_nec, jtag, onewire_link, ps2,
  spi, swd, uart, usb_signalling, rgb_led_ws281x, graycode).

`scripts/dev.sh python3 flex/heldout/pool.py` lists 34 decoders with the sha256 of each
`pd.py` (`pool.txt`, sha256 `6c29b4b251fb7c2738e7ca2f07aeb8847481f3c1ee839789408c020623ab2db4`).

## Draw

`flex/heldout/draw.py`: drand's quicknet beacon, round 34469812, published at 2026-12-02
12:00:00 UTC, after this file is committed. Each decoder's rank is sha256(randomness + its id);
the eight lowest are drawn.

## Task cards

After the draw, for each drawn protocol, a task card (`round1/<id>/TASK.md`) fixes what the
program must do, by these rules, before any solver starts:

- the role: the side that starts the exchanges (controller, master, transmitter, the card's
  reader...); where the other side answers on the same wires, its answers go to the host;
- the pins, within the chip's (HOST.md, Pins: one SM, timed outputs on two pins, timed inputs on
  two channels);
- the rate: the standard's nominal one; where it allows a range, the highest every device must
  support;
- the host interface: which words the host pushes and pops, in what format;
- the judges: sigrok's decoder for the protocol, which must annotate exactly the host's data,
  and the standard's timing limits the hidden tests check, each with its source.

## Hidden tests

For each drawn protocol, `round1/<id>/hidden_test.py`, written from the card and the standard
before any solver starts: the solver's program on the chip model in the Tiny Tapeout
configuration (one SM), random data, the pins read by sigrok's decoder and against the timing
limits, the model's `late`, `overrun` and hazard flags all clear, and, where the other side
answers, a device written from the standard. The hidden tests are sealed: a tar of
`round1/*/hidden_test.py` is hashed (sha256) and the hash committed with the task cards; the
tests themselves are committed only after every solver has finished.

## Solvers

For each drawn protocol, a fresh Claude subagent with only: its task card, `MANUAL.md`,
`sim/model/` (ISA.md, HOST.md, the assembler, the model, the host driver), `test/shared/bench.py`
and `seeds.py` (the pin-level bench), and sigrok-cli with its decoders; in a directory of its
own, told to read nothing outside it. No programs, no reference devices, no hidden tests, no
other solver's work. One session each; its prompt, its program and its last message are
published. The hidden test runs once on what it hands in; no retries, no fixes.

## Score

A protocol passes when its hidden test passes. Anything else, a failure to hand in included, is
a failure, published with its cause (the solver's mistake, a gap in the documentation, or a
limit of the chip). The result is passed / 8. Each passing program is then also run in lockstep
with the RTL (`test/lockstep/programs.py`'s harness), reported apart, not scored.

## Prediction

6 of 8 pass (75 %), 4 to 8 with 80 % confidence. The likely failures: the fastest standards
(ac97, flexray, tdm_audio at its common rates), and protocols where both sides share one wire
with a tight turnaround (avr_pdi, swim, maple_bus).

## Published

Everything under `flex/heldout/round1/`: the draw's output, the task cards, the hidden tests and
their hash, each solver's prompt, program and last message, the hidden tests' output, the score,
and each failure's cause.
