# aud: notes

## How the program works

- **Pins and config.** `set` writes pins 0..1 (AUDCK, nAUDSYNC). `out` writes pins 2..5
  (AUDATA0..3). Timed output 0 places the AUDCK edges. `.unit 7` makes a unit 128 ticks, and
  `time step 5` makes S = 640 ticks, half an AUD cycle. The OSR shifts right, so the low nibble
  goes out first. `.pull_thresh 4` is explained below. `PIN_MASK` covers pins 0..5.
- **One AUD cycle is 5 clocks (1280 ticks, 100 ns), with AUDCK at 50/50.** AUDCK rises on a
  clock edge R and falls 640 ticks before it, at F (128 ticks into a clock; the placer puts it
  there). A cycle is up to three timed writes, all with T = F at the start:
  1. `set pins, sync|0 @t`: AUDCK falls; nAUDSYNC lands on the next clock edge.
  2. `out pins, 4 @t+`: AUDATA, also landing on that edge, 512 ticks (40 ns) before R. The
     hold after the previous rise is 768 ticks.
  3. `set pins, sync|1 @t+`: AUDCK rises at R.

  Idle cycles after the first one skip write 2, because the data pins already hold 3.
- **Dispatch.** `out pc, 16 auto` on the count word jumps to address 1, 2, 4 or 8, and autoloads
  the high word. Each count has its own unrolled path, with no loop counter:
  - The cmd nibble comes from a constant moved into the OSR: Y = 8, ISR = 9, or `set` plus `mov`
    for 0xA and 0xB.
  - Moving it into the OSR drops the high word. P8 keeps the high word in Y first.
  - The cmd's `out pins, 4 auto` brings the OSR count to the threshold of 4, so the low word
    autoloads for free.
  - The nibble outs after that are non-auto, except the single nibble of P1.
- **Back to back, with no idle cycle.**
  - P1 runs 10 instructions in 10 clocks: its nibble out autoloads the next count, then
    `jmp osr_empty, idle_entry` and the dispatch follow.
  - P2, P4 and P8 end with `jmp tx_empty, idle_rise; pull; out pc, 16 auto`. That overhead sits
    between the last nibble's data write and its rise write, so the queue does not run dry.
  - Every path does its cmd fall write before its other overhead instructions.
- **Idle.**
  - `idle_entry` writes one cycle with data 3 and nAUDSYNC high.
  - `idle_loop` then keeps AUDCK running (2 writes and 1 check per cycle) until the TX FIFO is
    not empty.
  - `wake` then pulls the count and the high word one at a time, emitting idle cycles while each
    one is missing, and waits until the low word is present.
  - It then dispatches through a second table at count + 64 (65, 66, 68, 72). That table puts the
    high word in the OSR, as the fast path's autoload would, restores the constants, and jumps
    into the same paths.
- **Init.** It sets the levels (AUDCK 0, nAUDSYNC 1, AUDATA 3) and the directions, loads the
  constants, and sets T = now + 15.5 clocks. AUDCK then runs continuously from the program's
  start.

The program is 173 words, and uses 3 condition slots: `tx_empty`, `osr_empty` and `!tx_empty`.

## What I tested

All tests ran on the bench (`test/shared/bench.py`) with one SM, decoded by `sigrok-cli -P aud`.
The pins were sampled every 128 ticks (100 MHz) into a binary input file. The scripts are
`run_test.py` and `stress.py`, plus `findlate.py` for tracing a late write.

- **Decoder:** the destination addresses match the expected sequence (the previous address with
  its low nibbles replaced), in order, for:
  - fixed messages;
  - 40 back-to-back messages of 1 nibble, 40 of 2, and 20 of 8;
  - repeating patterns (8/1, 8/2, 4/1, 1/8, 2/1, 8 8 1 1 1 1, 1 2 4 8, 8 4 2 1);
  - 10 random streams of 80 messages, and 100 random messages (the FIFO refilling as it drains);
  - extreme values;
  - batches separated by idle time, and single messages with gaps.
- **Cycle stream:** at every AUDCK rise it is exactly cmd, nibbles, the next cmd, and so on, with
  no idle cycle between queued messages, and idle (sync 1, data 3) after.
- **Timing:** every period is 1280 ticks, high and low 640 each. No AUDCK gap. No nAUDSYNC or
  AUDATA change within ±128 ticks (10 ns) of a rise.
- **Model flags:** `late` never set, `overrun` never set, and `Chip.hazards` all zero.
- **Margin:** the smallest lead of any timed write is 2.5 clocks, against the 2 required. It
  occurs in 8/1 alternations and random mixes; a pure 1-nibble stream has 4.5.
- **Seeds:** the same results with `TICKSPLITTER_SEED` = 1, 2 and 3.

## Limits and doubts

- **Host speed.** The host must deliver a message's three words either quickly or with idle time
  around them:
  - Passes with `host_word_clocks` from 0 (the bench default) to 6, and at 96 and 100 (an SPI
    host).
  - Fails at intermediate rates (about 8 to 50 clocks per word). There, a message can end just
    after the next count word arrived but before its address words did. The fast path then
    dispatches early, the word stream gets out of step, and AUDCK can stop.
  - Making that path robust would cost P1 at least one instruction, and P1 has no spare clock
    for back-to-back 1-nibble messages.
- **Clock.** I assumed a 50 MHz system clock (`.clock` default), so AUDCK is 10 MHz only at
  that clock.
- **Start of trace.** The first AUDCK rise comes about 18 clocks after the start, with AUDCK low
  until then, and the trace starts with idle cycles. The low phase before the first rise is
  longer than 40 ns, which "at least" allows.
- **Decoder source.** I did not read the decoder's source, since it is outside this directory.
  It was only run through `sigrok-cli`.
