# Bugs

Every bug found since the RTL freeze was prepared (2026-11-30): what it was, what found it, the
fix. Earlier bugs are in the history and in KNOWLEDGE.md, Verification.

| Date | Where | Bug | Found by | Fix |
|---|---|---|---|---|
| 2026-11-30 | program `lin_master.asm` | The master's response ran 4 bits ahead of the line and flushed channel A before the echoes of its last bits: up to 5 queued in the 4-deep event queue, `overrun` set after the frame. | The nightly `fresh` run on a new seed (run 46434674247, test_sweep trial 2, 68.12 clocks a bit). | `09a802e`: write one bit ahead, as the header does; flush after the last stop bit. |
| 2026-11-30 | model `tick_line.v` (simulation only) | A timed output's model took the new level with the old tap select in the same simulation step: zero-width pulses at clock edges, 22 edges for 8 on stock Icarus 12. Not on Tiny Tapeout's Icarus 13, and not in the silicon, where the level comes through the pin's mux after the select. | Running the cocotb suite on a second simulator build. | `abc3248`: a 1 fs inertial delay at the model's output. |
| 2026-11-30 | RTL `ts_sm.v` | `passed` ("now at or after `T`") was computed as `(T - now)[31] \| T = now`: true also at `now - T = 2^31` exactly, where ISA.md says not yet; there `time at least now + d` also took `T = now + d` for any `d > 0`. One instant in 2^24 clocks; the model followed ISA.md, and no test reached it. | The independent ISA checker (`test/formal/isa.sby`, discrepancy 3). | `3d1e1a3`: `ge_t` and the `time at least` comparator follow ISA.md's rule; the checker's proof and a mutant restoring the old rule; full regression, and the gds run 46502057922 (gds, precheck, gl_test, signoff) green. |
