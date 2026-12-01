# Held-out round 1: pre-registration

Written and committed before the draw. Nothing here changes after it; a change is a new round.

## Question

Can someone who has only the chip's manual, its instruction set and the simulator make the chip
speak a protocol nobody here chose, judged by tests its author never saw?

## Pool

The decoders of sigrok's libsigrokdecode 0.5.3 (the release Fedora 44 and Ubuntu 24.04 ship,
installed on the laptop and in the dev container) that read logic channels (`inputs =
['logic']`), less three exclusions fixed in `pool.py` before the pool was listed:

- (a) a program in `programs/` already does it: can, dali, graycode (quadrature), i2c, i2s,
  ir_nec, jtag, onewire_link, ps2, rgb_led_ws281x, sdcard_sd, spi, swd, uart, usb_signalling;
- (b) it measures a signal and decodes no message between devices: counter, guess_bitrate,
  jitter, ook, parallel, pwm, seven_segment, signature, stepper_motor, timing;
- (c) it needs more than 8 pins or a processor's bus: gpib, ieee488, lpc, mcs48, z80.

`python3 flex/pool.py > flex/pool.txt` gives 30 protocols; the pool's sha256 is
`177cc687fa585a9d071f95e6ecaf7c72932835acf4375e80d92b74ec2940b14e`.

## Draw

`flex/draw.py`: drand's quicknet beacon (chain `52db9ba7...e971`, a round every 3 s), round
34448212, published at 2026-12-01 18:00:00 UTC, after this file is committed. Each protocol's
rank is sha256(randomness + its name); the five lowest are drawn. Anyone can redo the draw from
the beacon's public value.

## Execution (ROADMAP 4.2)

- Each drawn protocol goes to its own fresh agent (Claude or Gemini), in a directory holding only
  `MANUAL.md`, `sim/model/ISA.md`, `sim/model/HOST.md`, the simulator, and its brief, never the
  RTL, the repository's programs and tests, other agents' work or the hidden tests. The briefs
  are committed with the results.
- The role: the chip drives the protocol from words the host pushes, as a transmitter or
  controller, at a clock of its author's choice up to 50 MHz. Bits the standard gives to a peer
  (an acknowledge, a turnaround) are the peer's: the hidden test plays that peer.
- The hidden tests are written after the draw by another fresh agent from the protocol's
  standard and sigrok's decoder, without seeing any program; their hash is committed before any
  program is run against them.
- A protocol passes when its program, run once on the simulator by its hidden test, gives
  sigrok's decoder exactly the messages the host pushed, with no decoder warning, and every
  edge within the standard's timing limits as the hidden test checks them. No retries after the
  hidden tests run; an author may test against the simulator as much as they like before.

## Prediction

3 of the 5 pass (60 %); 2 to 4 with 80 % confidence. The likely failures: protocols whose
timing the documents give loosely (the tests then hold them to the standard), and those needing
more state than 256 instructions of one state machine hold comfortably.

## Published

Everything under `flex/round1/`: the draw's output, the briefs, the programs, the hidden tests,
each result and, for every failure, its cause.
