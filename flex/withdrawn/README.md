# A pre-registration withdrawn before its draw

`PREREG.md` here was the held-out round's first pre-registration, committed in 9399b30
(2026-12-01 11:18 UTC) for a draw at drand quicknet round 34448212 (2026-12-01 18:00 UTC). It
was replaced by `../heldout/PREREG.md`, committed in 7e25eef at 16:04 UTC, before that draw: no
protocol was drawn under it, and it was not run.

What differs (`diff` the two files): the new one fixes each task in a card before any solver
starts (role, pins, rate, host interface, judges), seals the hidden tests by a hash, makes every
solver a fresh Claude subagent (this one allowed Claude or Gemini), cuts the pool by the chip's
limits in `pool.py` (13 pins with a pad, a 25 MHz clock) where this one listed exclusions, and
draws 8 of 34 with a prediction of 6, where this one drew 5 of 30 with a prediction of 3.

Its files are kept as committed, moved here (`git log --follow` shows them unchanged).
