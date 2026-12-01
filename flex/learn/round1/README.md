# The learner's blind round 1: results

Pre-registered in `../PREREG.md` (committed in 8dfa956, before the draw). The draw:
`draw.txt` (drand quicknet round 34451812, 2026-12-01 21:00 UTC). The key: `KEY.md`, written
by a fresh Claude subagent that saw only the drawn recordings, their READMEs, sigrok and
`FAMILIES.md` (its prompt: `key_prompt.md`), committed with its sha256 (`KEY.sha256`) in
f658058, before learn.py ran. The run: `python3 flex/learn/run_round.py <sigrok-dumps>`, once,
learn.py unchanged (sha256 `c1a4ece0...`), its output in `results.md`.

**1 of 9 learned.** The prediction was 5 of 10 (3 to 7 at 80 %): the result is below it. One
recording (Wiegand) is outside the four families by the key and is reported, not scored.

| Recording | Result | Cause |
|---|---|---|
| am230x, am2302 (delay 2000 us, 1 ms low) | **learned**: pulse distance, idle high, spaces 26.0 / 73.8 us, a long one is a 1 | |
| am230x, am2322 | failed: fewer than two frames | The recording holds one transaction; learn.py needs two frames to tell the pauses between frames from the spaces within. A limit of the learner on a one-frame recording. |
| caliper, 100 mm and -123.45 mm | failed: no pin changes while the clock is at one level | The caliper's DATA falls about 27 us before CLK's sampling (rising) edge. learn.py counts a data edge within a quarter of the clock's typical half of a clock edge as after it (meant for recordings rounded to a clock), so these edges count as after the rising edge and the data seems to change at both clock levels. A heuristic of the learner. |
| DCC, decoder 140 and 45 light | failed: no pauses between frames | DCC toggles without rest: the line has no idle level and no pause between packets, which the pulse-width family assumes (frames apart by pauses). Outside what the family covers. |
| DCF77 | failed: fewer than two frames | The minute marker (about 1.8 s low) is about twice the longest space (0.9 s), and the recording is noisy: spikes, marks of 20 to 80 ms, power losses (the key's caveat). learn.py found no pause that splits it into frames. The learner's frame split, on a noisy line. |
| FlexRay | failed: no asynchronous format explains the recording | The key calls it async serial with a caveat: each frame's TSS / FSS header and its end break the character framing (framing errors there, the key says). learn.py requires every character to frame. The format is only nearly async serial. |
| USB Power Delivery | failed: no line code explains every burst | The recording samples a half-bit 4.1 times (2.4 MHz), so a half-bit reads as 4 or 5 samples and a bit as 8 or 9. The cause was not isolated further; the learner's frames family passes USB PD recorded by the chip (its own tests), not this one. |
| Wiegand | not scored | Outside the four families (key): a bit is which of two wires pulses. |

What it says: the learner's families hold on the chip's own recordings and the formats it was
written with, but its heuristics are tuned to them. Four of the eight failures are the learner's
own rules (one-frame recordings, the near-edge rule, the frame split on a noisy line, every burst
explained); two are formats the families do not cover as stated (DCC's continuous toggling,
FlexRay's header). These are the next learner's work, in a new pre-registered round; this one
stands as run.
