# The held-out round 1

Pre-registered in `../PREREG.md` (7e25eef, before the draw). The draw: `draw.txt`, drand quicknet
round 34469812. Each drawn protocol has a task card, `<id>/TASK.md`, written after the draw and
before any solver started. The hidden tests were sealed by `HIDDEN.sha256` (committed with the
cards) and committed only after every solver had finished.

Every card shares these rules:

- The chip is the Tiny Tapeout configuration: one SM, a 50 MHz clock (20 ns), ticks of 1/256 of
  a clock, the pins of `sim/model/HOST.md`, Pins. The hidden test loads `solution.asm` with its
  own directives, on the model (`flex/heldout/judge.py`), at 50 MHz.
- Host words are 16 bits, the FIFOs' width. The host pushes as soon as the TX FIFO has room and
  pops every word the program pushes.
- The model must not flag a late timed action, an event overrun or a placer hazard, nor show
  contention on a pin; a pin with no output pad must not change.
- "Within x %" of a nominal time means every instance, not an average.
