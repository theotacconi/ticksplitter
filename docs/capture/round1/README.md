# Round 1, on 2dd04e8 (2026-12-01)

Each team got a copy of the repository at 2dd04e8 (`git archive`, no history) and the text of
`../brief.md` from "You are a bug hunter" on, with `<DIR>` its copy's path.

- Team A: a fresh Claude subagent. Its findings: `findings_a.md` (10).
- Team B: Gemini, `agy --model gemini-4-neon-high --sandbox -p "<the brief>"`, run in its copy.
  Its findings: `findings_b.md` (15). The first attempt hit agy's quota before writing anything;
  the second ran on the same copy.

Every finding was reproduced on the copy before it was counted. B's finding 8 is two bugs (a
shared flag; the rate at 6 clocks), so B counts 16.

| Bug | A | B | Fix |
|---|---|---|---|
| uart_duplex starves TX at H = 256..512 | 1 | 6 | ece21c4 / 1a23657 (docs/bugs.md) |
| i2s_duplex late at its minimum | 2 | 10 | idem |
| record.asm loses a change 4 clocks after another | 4 | 4 | idem |
| usb_rx at its 6-clock minimum | 5 | 7 | idem |
| hdlc_rx near its 6-clock minimum, +-4 % | 6 | 8 (second part) | idem |
| uart_autobaud at 512 clocks a bit | 9 | 5 | idem |
| jtag late at H >= 4 clocks | 3 | | idem |
| mfm_controller inside 12.5 Mbit/s, +-3 % | 7 | | idem |
| fourb5b_rx at H >= 512 | 8 | | idem |
| dali_master at -25 % | 10 | | idem |
| latch_tau.py's 1 fs PWL times: tau low, MTBF high | | 1 | eb73292 |
| Board.ask takes a MISO word `e..` for an error | | 2 | ab330a1 |
| Pads: input-only pins ignore their recording | | 3 | ab330a1 |
| hdlc_rx: frames sharing a flag, under 11 clocks | | 8 (first part) | ff90415 |
| uart_rx: +-3 % and 1/16 jitter at 8 clocks | | 9 | b7b4440 |
| modbus_slave: the reply's echo overruns channel A; the test had no echo | | 11 | 2034ccf |
| top_lockstep: accesses not checked against MOSI, MISO words dropped | | 12 | f21735c |
| test.py: IMEM_RD read as one word of 0 | | 13 | 6ce9da9 |
| bench_check: a pin a clock early passes the skew check | | 14 | 5904a34 |
| asm: `.open_drain 1 2` sets pin 12 | | 15 | 7605195 |

A 10, B 16, both 6: 20 found; Chapman's estimate 25.7, 95 % 21.5 to 41.6 (`python3
../estimate.py`). 13 are in the programs, 11 of them a promise at the edge of a range the
tests' sweeps stopped short of; 7 are in the tools and tests around the chip. None is in the
RTL.
