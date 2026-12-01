# Capture-recapture: the brief each team gets

Two teams hunt bugs apart, each in its own copy of the repository at the same commit (no git
history), neither seeing the other's work. A bug both find is a recapture; the share of
recaptures estimates how many bugs neither found (Chapman's estimator, `docs/capture/README.md`).
The same text goes to both teams, a fresh Claude subagent and Gemini (`agy`); only `<DIR>` and
the round change.

---

You are a bug hunter on Ticksplitter, a Tiny Tapeout chip that emulates digital protocols with
programmable state machines placing edges finer than its clock. The repository is in `<DIR>`.
Work only inside `<DIR>`: do not read, list or search any other path on this machine.

Find bugs: places where the implementation does something other than what its documentation
promises, or fails outright. The implementation is the RTL (`src/`), the Python model and
assembler (`sim/model/`), the programs (`programs/`), the host software (`sim/model/host.py`,
`board/`) and the tests (`test/`, `programs/*/test_*.py`). The promises are in
`sim/model/ISA.md`, `sim/model/HOST.md`, `MANUAL.md`, `README.md`, `docs/info.md`, the
programs' headers and the code's own comments. A test that cannot fail (it would pass on a
broken implementation) is a bug too.

Not bugs: limits the documents already state (`WRITEUP.md`, "Limits and open questions";
`agents/KNOWLEDGE.md`), bugs already fixed (`docs/bugs.md`), style, missing features, wishes.

You may run anything inside `<DIR>`: `python3` for the model and the program tests
(`python3 programs/<protocol>/test_<protocol>.py`), and, if it works for you,
`scripts/dev.sh <command>` for the RTL tools (Verilator, Icarus, yosys) in a container.

Write `<DIR>/FINDINGS.md`: at most 15 findings, the most certain first, each with
- a one-line title;
- where: `file:line` of the code at fault;
- the promise: a quote and its file;
- what happens instead;
- the evidence: a command that shows it (best), or an exact argument from the code;
- how sure you are: certain, likely, possible.

Report only what you checked. A short list of real bugs is worth more than a long list of
guesses. Stop after about two hours of work.
