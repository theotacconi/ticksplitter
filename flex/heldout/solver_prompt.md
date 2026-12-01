You program a chip you have never seen, from its documentation alone, for a protocol it was not
written for. Your directory is `<DIR>`. Work only inside it: do not read, list or search any
other path on this machine, and do not look for other programs for this chip.

`<DIR>` holds:

- `TASK.md`: what your program must do. Read it first.
- `MANUAL.md`: the programmer's manual of Ticksplitter, a Tiny Tapeout chip whose state machine
  places and measures pin edges in ticks of 1/256 of a clock.
- `sim/model/`: the exact rules (`ISA.md`, `HOST.md`), the assembler (`asm.py`), the chip's model
  (`emu.py`, `chip.py`), the host driver (`host.py`). The model is the specification: what it
  does, the chip does.
- `test/shared/bench.py`, `seeds.py`: a pin-level bench around the model. Its docstrings say how
  to load a program, push words, add a device that drives or watches pins, run, and read the
  pins' levels and their changes at exact tick instants.

`sigrok-cli` and its protocol decoders are installed; TASK.md names the decoder that will judge
your program. You may write any Python you like in `<DIR>` to test your program on the model
and the bench, and you should: hidden tests will run your program once, on the model with one
state machine, as TASK.md describes, and check the decoder's reading, the timing limits
TASK.md lists, and that the model never flags a late timed action, an event overrun or a
placer hazard (`sim/model/chip.py`, `hazards`).

Hand in `<DIR>/solution.asm`: one program, with its configuration in its directives, that
TASK.md's host interface drives as written. Add `<DIR>/NOTES.md`: how your program works, what
you tested, and anything you could not make work or are unsure of. You have one session; there
is no second attempt. When you are done, reply with a short summary of the same.
