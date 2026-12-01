# Findings

(Team A, round 2, on b7da61e. The subagent could not write files and returned this text; it is
saved here as returned. Its evidence scripts are in `hunt_a/`, run from the copy's root.)

## 1. skew.asm loses edges and words at the 8-clock spacing its header promises

- **Where:** `programs/skew/skew.asm:7` (the promise), `programs/skew/skew.asm:20-30` (the loop); `programs/skew/test_skew.py:36` (the test only goes down to 12 clocks).
- **Promise:** "Edges at least 8 clocks apart" (`programs/skew/skew.asm`, header).
- **What happens:** one pass of the loop (`wait event a`, `time event + 0`, `time - 255`, `wait event b`, `set y`, `jmp !event_level`, `set y`, `time x`, `in y, 1`, `in x, 15 auto`) takes 9 to 10 clocks per edge. At 8 or 9 clocks between edges, the 4-deep event queues fill up and the channels overrun. Words go missing, and many of the words that do come out pair an A edge with the wrong B edge, so the level or the skew is wrong. The test spaces edges 12 to 60 clocks apart, so it never reaches the promise.
- **Evidence:** `python3 hunt/skew_rate.py 8,9,10 300` (300 edges, delays 0, 300 and -255 ticks):
  ```
  8.0 0 overrun True got 254 want 300 bad 161
  9.0 0 overrun True got 287 want 300 bad 145
  10.0 0 overrun False got 300 want 300 bad 0
  ```
  The result is the same for every delay. A spacing of 8.5 clocks also fails (273 of 300 words), and 9.5 passes. The real limit is about 9.5 to 10 clocks.
- **Certainty:** certain.

## 2. edges2.asm overruns at the 12-clock average spacing its header promises

- **Where:** `programs/logic/edges2.asm:7-8` (the promise), `programs/logic/edges2.asm:22-46` (the loop). The "A rose" and "B fell" paths take 13 clocks from `wait event any` through `in y, 2 auto` and `jmp next`.
- **Promise:** "Edges >= 12 clocks apart on average (each channel's 4-deep queue absorbs bursts)" (`programs/logic/edges2.asm`, header).
- **What happens:** with edges exactly 12 clocks apart (an average of 12), the event queues overrun and edges are lost, on one pin, on alternating pins or on random pins: 300 edges give only 289 words, and the pin/level sequence no longer matches. At 13 clocks every edge comes out. The test (`programs/logic/test_logic.py:155`) spaces most edges 8 to 40 clocks apart, so it never runs a sustained 12.
- **Evidence:** `python3 hunt/edges2_rate.py`:
  ```
  edges2 12.0 same overrun True 289 False
  edges2 12.0 alt overrun True 289 False
  edges2 12.0 rand overrun True 289 False
  edges2 13.0 same overrun False 300 True
  ```
- **Certainty:** certain.

## 3. The Echo test of test_skew.py cannot catch missing words

- **Where:** `programs/skew/test_skew.py:79-81`.
- **Promise:** "echo.asm on the model: ... every edge gives its delay, within a tick" (the test file's docstring; the same in `programs/README.md`, skew row).
- **What happens:** the test does `got = bench.received[0][:20]`, then checks `max(abs(g - w) for g, w in zip(got, want)) <= 1`. `zip` stops at the shorter list, and there is no length check (`Skew.test_delays` has one at line 46). So a program that stops after its first word passes: one word is compared and the other 19 are never checked. `bench.run(3000, until=...)` just runs out of clocks without failing.
- **Evidence:** `python3 hunt/echo_mutant.py` runs `Echo.test_delays` on a copy of `echo.asm` with `hang: jmp hang` inserted right after its first `in x, 16 auto`. The test passes (`OK`).
- **Certainty:** certain.

## 4. swd.asm goes late when `.unit` is overridden below 4, though its header says the rate scales

- **Where:** `programs/swd/swd.asm:5-6` (the promise), `programs/swd/swd.asm:31-34` (the cause).
- **Promise:** "overriding .unit scales the rate by 2^(4 - U) (e.g. unit=5 -> 800 kHz)" (`programs/swd/swd.asm`, header). No lower bound on U is given.
- **What happens:** duration literals become units at assembly time, with `.unit 4`, so `time at least now + 80ns` ("; >= 4 clocks ahead after idle") becomes 64 units. With U = 3, those 64 units are 512 ticks, 2 clocks. `set x, 7` takes one of those clocks, so `out pins, 1 @t` is issued only 1 clock ahead and is late (a timed write needs 2 or more). The SM's `late` flag is set, and the first SWCLK half-periods are 512, 1024, 1440 and 1504 ticks instead of 2000. At U = 3 the half-period is 7.8 clocks, which the loops (6 to 7 instructions a cycle) can keep up with, so the 3.2 MHz rate the formula gives would otherwise work; the fixed lead is what breaks it. U = 4 and U = 5 are clean.
- **Evidence:** `python3 hunt/swd_unit.py` (the test's own target and transactions, with `unit=5, 4, 3`):
  ```
  unit 5 late False errors [] log ok True halves [8000]
  unit 4 late False errors [] log ok True halves [4000]
  unit 3 late True errors ['SM 0: a timed action issued too late'] log ok True halves [512, 1024, 1440, 1504]
  ```
  The target still decodes the transactions, because it samples on SWCLK edges. But the program breaks its own promises of no late writes and every SWCLK half-period exact to a tick.
- **Certainty:** likely. The failure itself is certain; whether it is a bug depends on whether the header's scaling promise covers U below 4.

## Checked and found consistent (not findings)

- `modbus_slave.asm` with `unit` overridden: at U = 4, 2, 1 and 0, with 16 and 32 clocks a bit, no late writes or overruns; requests read and replies sent correctly.
- `uart_rx.asm` at `unit=0`: all of `UartRxTest` passes with x and y scaled to match.
- Programs at their stated limits: `edges.asm` at 4, 4.3 and 5 clocks an edge; `can_rx` at 18 clocks a bit with the sender 0.75 % off; `mil1553_bc` with 1, 31 and 32 words, a terminal 1 % off, 4 and 12 us response times; `fourb5b_tx` with H from 256 to 512.
- The README's Python example prints the edges it shows; `board/bringup.py --model` runs; every `test/model` test passes.
- RTL against the model: `test/lockstep/sm_fuzz.py --pau --seed 424242 --programs 40` in the dev container: 40 of 40 programs agree.
- Read with no difference found: `sim/model/ISA.md`, `HOST.md`, `host.py`, `asm.py`, `emu.py`, `chip.py`, `MANUAL.md`, `docs/info.md`, `src/spi.v`, `board/board.py`, `board/pico/main.py`.
