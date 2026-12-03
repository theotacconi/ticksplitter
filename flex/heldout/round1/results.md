# Held-out round 1: results

**7 of 8 pass** (predicted 6 of 8, 4 to 8 with 80 % confidence; `../PREREG.md`). Each hidden test
ran once, on 2026-12-03, on the solution as handed in (`<id>/result.txt`: the test's whole
output). Before that run, the hidden tests and the solutions were committed together (4b39526),
and the hidden tests' tar matched the hash sealed with the cards (`HIDDEN.sha256`, 72b5d584).

| Protocol | Hidden test | Size | Lockstep with the RTL (not scored) |
|---|---|---|---|
| am230x (AM2302 sensor, one open-drain wire) | PASS | 30 | PASS |
| ac97 (codec register access, BIT_CLK from the codec) | PASS | 174 | PASS |
| aud (SuperH debug port, 10 MHz) | PASS | 173 | PASS |
| dmx512 | PASS | 42 | PASS |
| em4305 (RFID reader, 125 kHz field) | **FAIL** | 139 | not run |
| ir_rc5 (envelope and 36 kHz carrier) | PASS | 46 | PASS |
| sdcard_sd (SD bus commands and responses) | PASS | 101 | PASS |
| stepper_motor (STEP/DIR, periods to 2^31 ticks) | PASS | 78 | PASS |

Size: instructions, of the 256 the instruction memory holds. Lockstep: the same hidden test with
the RTL chip core clocked beside the model (`../lockstep.py`), every clock compared
(`<id>/lockstep.txt`).

## The failure: em4305

The card: "a 0 is 16 RF on then 16 RF off", every bit 32 RF periods. The program sends a 0 as
16 carrier periods and then holds the field off for 16 periods counted from the carrier's last
falling edge, half a period before the 16th period ends. So each 0 lasts 31.5 periods, not
32, and the frame drifts half a period earlier with every 0. The hidden test checks each bit on
the 32-period grid from the end of the first field stop, within one period: the first command's
third 0 (bit 3) sits 1.5 periods early, and the test stops there. Its other lines follow from the
same drift (the field after the last bit 313 to 315.5 periods where 320 were asked; the
remaining stops not matched to a bit).

Whose mistake: the solver's. Its notes name the doubt ("a square wave can't make both the
on-time and the stop of a 0 exactly 16 periods; I made the stop exact"), but not the drift it
causes. Its own checks ran sigrok's em4305 decoder, which resynchronizes on every gap and read
every command, so they did not catch it. Not a limit of the chip: the stop could have started at
the end of the 16th period, and nothing in the documentation was in the way.

## How it ran

- Each solver: a fresh Claude subagent (Claude Opus 5.5) whose prompt is `../solver_prompt.md`
  with `<DIR>` replaced by its own directory, a scratch directory outside the repository holding
  only what PREREG.md lists. Its program, its notes and its last message are in `<id>/`.
- All eight started at about 23:35 UTC+1 on 2026-12-02. All eight were stopped by the API's rate
  limit at about 00:40 and resumed at 02:10, in the same session, with one message: "Your
  session was cut by an API rate limit; it is the same session, continue exactly where you
  stopped and finish the task." Nothing else was said to any solver.
- Isolation was by instruction, not by a sandbox. One slip is reported by the solver itself:
  sdcard_sd ran one shell command from the repository's root by mistake, which listed that
  directory's names and ran `rm -f log_*.txt dbg.py dbg2.py out.bin run_*.vcd` there. No such
  files existed and `git status` was unchanged. It reports nothing else read outside its
  directory; that cannot be checked from here.
- The solvers' own notes name decoder behaviours that any program meets. dmx512's decoder loses a
  Break after a short packet in one long capture: the hidden test decodes each packet on its own.
  stepper_motor's decoder rounds the speed to whole steps per second: the hidden test's periods
  give 4267 steps/s or more, where that is under 0.02 %. sdcard_sd's decoder can lose its place
  after a 136-bit response: the hidden test decodes the whole exchange, two 136-bit responses
  included, and on this run (as with the reference card when the test was validated) it read
  every command.
- The solvers report one limit of their programs that the hidden tests do not reach: aud fails
  with a host that pushes one word every 8 to 50 clocks (the tests' host pushes as fast as the
  FIFO allows, as the cards say).
