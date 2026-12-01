# The learner's blind round: pre-registration

Written and committed before the draw. Nothing here changes after it; a change is a new round.

## Question

Given a recording of a wire in a format `sim/learn/learn.py` was neither written nor tested on,
and told only which of its four families to try, does it learn the format's parameters?

## The learner

`sim/learn/learn.py` as committed with this file (sha256
`c1a4ece0bbe49e65ed8ae7ab1f5abebd1a1e9fe7d790cbeb4d066634eea519ef`). It is not changed until
the round's results are committed.

## Pool

Recordings made by others: every `.sr` file of 19 directories of sigrok-dumps
(https://github.com/sigrokproject/sigrok-dumps) at commit `0ad13477abc9...c71c9c76`, formats
that appear neither in learn.py's documentation nor in its tests: am230x, avr_pdi, caliper, cec,
dcc, dcf77, flexray, mdio, microwire, miller, onewire, pjon, sae-j1850, sdq, sent, spdif, swim,
usb_power_delivery, wiegand. `python3 flex/learn/pool.py <sigrok-dumps>` lists 122 recordings
with their sha256 (`pool.txt`, sha256
`f0a409a9a40241458090c8cd3bac0f6be02ce8ac812b3f12edea486c40a3cfb4`). Some are outside the
four families (the key says so); they are reported, not scored.

## Draw

`flex/learn/draw.py`: drand's quicknet beacon, round 34451812, published at 2026-12-01
21:00:00 UTC, after this file is committed. Each recording's rank is sha256(randomness + its
path); the ten lowest are drawn.

## Key

For each drawn recording, a fresh agent that sees the recording, its directory's README, sigrok
and its decoders, and learn.py's documentation of the four families (its module docstring), but
not learn.py's code or any result, writes the key: the channels that carry the format, its
family (async serial, self-clocked frames, clocked lines, pulse-width code, or none of these),
and its parameters in that family's terms:

- async serial: bit time, idle level, data bits, parity, stop bits;
- self-clocked frames: line code, half-bit time, idle level, bit stuffing;
- clocked lines: the clock and data channels, CPOL and CPHA, the select channel if any;
- pulse-width code: whether the width of a mark or of a space carries the bit, the two widths,
  which one is a 1.

The key, its prompt and its sha256 are committed before learn.py runs on any drawn recording.

## Run

Once per drawn recording, in the key's family and on the key's channels, at a 50 MHz clock
(`Capture.from_sigrok(path, 50e6)`), with `infer_async` (breaks allowed), `infer_frames`,
`infer_clocked` or `infer_pulses`. No retries and no changes to learn.py.

## Score

A recording is learned when every parameter of its family matches the key: times within 3 %
(pulse widths within 10 %), every other parameter equal. Anything else, an exception included,
is a failure; its cause is published. The result is learned / scored, with the recordings
outside the four families listed apart.

## Prediction

5 of the scored recordings learned out of 10 (50 %), 3 to 7 with 80 % confidence. The likely
failures: formats with both directions on one wire (one-wire, am230x, sdq), and pulse codes
whose bits use both levels (sae-j1850, sent).

## Published

Everything under `flex/learn/round1/`: the draw's output, the key and its prompt, the learner's
output for each recording, the score, and each failure's cause.
