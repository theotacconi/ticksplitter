# The SM against the independent ISA checker: discrepancies

`isa.sby` runs `isa_check.v` (written apart, from `ISA.md` and `HOST.md` alone, by Gemini:
`isa_check_brief.md`) against the RTL. Each counterexample is resolved here: whose reading was
wrong, and what changed. The checker's edits carry `RESOLVED` comments pointing at this list.

| # | Instruction | Checker | RTL and model | Resolution |
|---|---|---|---|---|
| 1 | `set pau_ctl, v @t+`, TX not turning on | `T` advances only when TX turns on (marked `AMBIGUOUS`) | `T` advances on every `SET PAU_CTL @t+` | ISA.md ambiguous: its SET section now says so; checker follows. |
| 2 | `in`/`out` auto, `push`, `pull` | one input per FIFO: full / empty as SM status 6, 7 | PUSH and PULL see the 4-word fronts; status bits count the whole FIFO (ISA.md, FIFOs) | The brief's error (one input for both): the checker gets the fronts too, and its PULL / autopull rules, loosened for want of them, are exact again. |
| 3 | every "has `T` come" test (`passed`), `time at least now + d` | `now` at or after `T` when `(now - T)[31] = 0` (ISA.md, Time) | RTL: `(T - now)[31] \| T = now`, true also at `now - T = 2^31` exactly; `time at least` then took any `d > 0`. The model followed ISA.md. | RTL bug at one point of the window (`docs/bugs.md`): `ge_t` and the `time at least` comparator follow ISA.md. |
| 4 | conditions on IRQ / peer IRQ flags, `Index` 8..15 | read 0 (marked `AMBIGUOUS`) | read flag `Index - 8` | ISA.md listed 0..7 only: its table now says so; checker follows. |
| 5 | `wait cond until t` on a slot reading the timeout flag | the condition reads the flag as it was | the flag is cleared first: the condition reads 0 | ISA.md gave the order only implicitly: its text now says so; checker follows. |
| 6 | `in pins @t+` with PAU RX on, `out pins @t+` with PAU TX on | `+` ignored with `@t`, `T` kept (marked `AMBIGUOUS`) | the same | No counterexample: the proof confirmed the checker's reading. ISA.md now says it. |

The checker's two other `AMBIGUOUS` readings (`wait event after t` at `e - T = 2^31`, and `irq`
with `Wait = 1`) follow ISA.md's literal text and the proof confirmed them: the text was left as is.
