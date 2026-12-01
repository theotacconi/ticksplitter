# Findings

All commands run from the repository root. Reproduction scripts are in `.hunt/` and drive the
model (`sim/model`) through the repository's own Bench and reference devices
(`test/shared/bench.py`, `test/shared/devices.py`), as the program tests do. Most findings follow
one pattern: a program header promises a rate minimum or a tolerance that its test never reaches,
because the test's sweep stops short of it.

## 1. uart_duplex: with an idle RX line, TX stops after one byte at 4 clocks a bit or less

- Where: `programs/uart/uart_duplex.asm:5-6` (promise), `:20-23` and `:31-34` (poll loop).
- Promise: "Rate: PAU half-bit H ticks (... override pau_half for any rate with H >= 256 ticks)."
- What happens: the receiver reports idle-line 1 bits as `rx_ready`. `jmp pau rx_ready, rx` is
  checked first, and the idle-bit path (`in pins, 1 / mov x, isr / jmp x 15, poll` plus the
  `jmp`) takes 4 clocks, one bit at H = 512. Every pass finds another idle bit ready, so the
  TX check is never reached. TX-only traffic at H <= 512 sends the first byte and nothing more
  (the TX pin has 4 edges in total). At 4.5 clocks a bit the reference UART sees framing errors.
  The only test (`test_uart.py` `test_both_directions_at_once`) runs at 16 and 20.5 clocks.
- Evidence: `python3 .hunt/duplex2.py 4,txonly 3,txonly 2,txonly 4.5,txonly 5,txonly 4,both`
  gives `TX frames 1 False` at 4, 3 and 2 (20 sent). At 4.5 it gives framing errors, at 5 all 20
  frames arrive, and in `4,both` 11 of 20 arrive. `python3 .hunt/duplex2.py 2,rxonly` also loses
  RX bytes (17 of 20, IRQ 0 raised).
- Certainty: certain.

## 2. i2s_duplex: late timed writes at the promised 6-clock minimum, up to 9 clocks

- Where: `programs/i2s/i2s_duplex.asm:9`.
- Promise: "H >= 1536 ticks / 6 clocks: a sample waits for its pin 2.5 clocks".
- What happens: the SM's sticky `late` flag is set and the Bench reports "SM 0: a timed action
  issued too late" at H = 1536, 1600, 2048, 2100, 2176, 2200 and 2250 ticks. At 1536 and 1600
  the reference codec also reports "SDIN changed less than setup clocks before BCLK rose". The
  first clean H found is 2304 (9 clocks). The test uses only 4167 and 4535.
- Evidence: `python3 .hunt/i2s_min.py 1536 2048 2250 2304` gives `late [True]` for the first
  three and `late [False]` at 2304. i2s_out with i2s_in on two SMs is clean at their H >= 768.
- Certainty: certain.

## 3. jtag: late writes and a wrong IDCODE at the promised H >= 4 clocks

- Where: `programs/jtag/jtag.asm:7-8`.
- Promise: "H >= 4 clocks runs without late writes".
- What happens: at H = 4 and 4.5 clocks, IDCODE reads back wrong and `late` is set. At 4.75 and
  4.9 the IDCODE is right but `late` is still set. The first clean value is 5 clocks. The tests
  use only H = 12.5 clocks (`HALF_TICKS = 3200`).
- Evidence: `python3 .hunt/jtag_min.py 4 4.5 4.75 4.9 5` gives
  `4.0 idcode ok False late True`, ..., `4.9 idcode ok True late True`,
  `5.0 idcode ok True late False`.
- Certainty: certain.

## 4. record.asm: a change 4 clocks after the previous one is lost, not recorded

- Where: `programs/logic/record.asm:5-6` (promise), loop at `:14-18`.
- Promise: "the loop takes 5 clocks, so changes >= 5 clocks apart are each a record of their
  own, closer ones share one."
- What happens: closer changes do not always share a record. At a gap of 4 clocks the second
  change is in neither record. The SM wakes on the one-clock `pins_changed` pulse, which ends
  while the loop is still busy with the record before. The last record shows pins 0x1 while the
  pins are at 0x3, and no record ever shows 0x3. Gaps of 1 to 3 clocks share one record, and
  gaps of 5 and 6 get their own records.
- Evidence: `python3 .hunt/record_gap.py` gives, for gap 4, words `[0, 49, 1]`, last pins 0x1,
  actual 0x3.
- Certainty: certain.

## 5. usb_rx: wrong CRC verdicts and lost packets at the promised 6-clock minimum bit

- Where: `programs/usb/usb_rx.asm:4-5`.
- Promise: "minimum bit >= 6 clocks, H >= 768 ticks ... Tolerates >= +-2 % rate error ... with
  edges jittered up to 1/16 bit."
- What happens: at exactly 6 clocks a bit, with no rate error and no jitter, 4 packets are sent
  but only 2 verdicts come back, both "CRC wrong" (2), and the bytes are garbage (0x80, 0xc3, ...
  for a sent 0x00 / 0xf1 ...). 6.5 clocks still fails ([1, 2]). 7 clocks passes ([1, 1, 1, 1]).
  The test sweep (`test_usb.py` `test_sweep`) starts at 8 clocks.
- Evidence: `JIT=0 python3 .hunt/usb_min.py 6,0,1 6,0,2 6.5,0,1 7,0,1`.
- Certainty: certain.

## 6. hdlc_rx: good frames reported as FCS wrong near the 6-clock minimum, within +-4 %

- Where: `programs/hdlc/hdlc_rx.asm:4` and `:7` (promises), `:43-44` (end-of-frame check).
- Promise: "minimum bit >= 6 clocks, H >= 768 ticks", and "Tolerates >= +-4 % rate error with
  1/16 bit edge jitter".
- What happens: at nominal 6 clocks a bit with +3 % or -2 % rate error (and at 6.1 nominal with
  -1 %), frames are received with the right bytes but the verdict says the FCS is wrong. The
  `set x, 1` flag is "checked 5 clocks after its last bit, before the next bit feeds the CRC", and
  a short bit lets the next bit feed the CRC first. `test_receiver_sweep` starts at 8 clocks.
- Evidence: `python3 .hunt/hdlc_sweep.py 6,0.03,1 6,0.03,2 6.2,-0.02,1 6.1,-0.01,1` gives the
  right bytes with a "wrong" FCS verdict.
- Certainty: certain.

## 7. mfm_controller: reads fail well inside "up to 12.5 Mbit/s" and "+-3 %"

- Where: `programs/mfm/mfm_controller.asm:5-7`.
- Promise: "override pau_half for any rate up to 12.5 Mbit/s, H >= 512 ticks" and "reads disks
  up to +-3 % fast or slow with +-1/8 half-cell peak shift jitter".
- What happens: at 8 clocks a cell (6.25 Mbit/s, H = 1024) and -3 %, sectors come back short or
  empty (10/12, 0/7 and 0/40 words). It also fails at -2 % (22/24). At 4 clocks a cell
  (12.5 Mbit/s) and only -1 %, 0/19 words arrive. Cells of 9 to 10 clocks and more pass. The
  test sweep covers 16 to 128 clocks a cell.
- Evidence: `python3 .hunt/mfm_rd.py 8,-0.03,1 8,-0.03,2 8,-0.03,6 8,-0.02,7 4,-0.01,4`, which
  uses the `MfmDisk` reference with jitter of 1/16 cell, the 1/8 half-cell of the promise.
- Certainty: certain.

## 8. fourb5b_rx: fails within +-10 % at the promised minimum H >= 512 ticks

- Where: `programs/fourb5b/fourb5b_rx.asm:5-6`.
- Promise: "minimum H >= 512 ticks). Tolerates a transmitter +-10 % fast or slow ... with edges
  wandering up to 1/16 of a half-bit."
- What happens: at 4 clocks a bit (H = 512) with +10 %, -10 % or +5 % rate error, and at 8
  clocks a bit (H = 1024) with -10 %, the symbols received differ from those sent. 10 clocks a
  bit and more pass. `test_sweep` starts at 16 clocks.
- Evidence: `python3 .hunt/b5b_min.py 4,0.1,1 4,-0.1,1 4,0.05,6 8,-0.1,3 8,-0.1,5 8,-0.1,6`
  gives `ok False` for each (BmcTx reference, jitter bit/32).
- Certainty: certain.

## 9. uart_autobaud: the top of the promised rate range (512 clocks a bit) fails

- Where: `programs/uart/uart_autobaud.asm:6` (promise), `:25-31` (measurement).
- Promise: "Rates: bit time 10..512 clocks".
- What happens: at 512 clocks a bit, 8 bit times are 8 * 512 * 256 / 16 = 65536 units, which
  does not fit in 16-bit X. The rate is learned wrong, every data byte is wrong and IRQ 0
  (framing) is raised. 511.9 clocks works. The bound is off by one: it holds for bits < 512
  clocks. The test's top rate is 434 clocks (115200 baud).
- Evidence: `python3 .hunt/autobaud.py 511.9 512` gives `511.9 ... ok True irq False` and
  `512.0 measured 511.99 ok False irq True`.
- Certainty: certain (narrow: exactly the inclusive end of the range).

## 10. dali_master: the +-25 % symmetric half-bit tolerance fails at -25 %

- Where: `programs/dali/dali_master.asm:7`.
- Promise: "achieving symmetric +-25 % half-bit tolerance (IEC 62386-101 requires +-20 %)".
- What happens: a slave 25 % fast (half-bits at 0.75 Te), with no jitter, gives wrong answers and
  no IRQ 0 for Te = 32 and 100 clocks. It still fails at -24.9 % and passes at -24 %. The ISA
  rounds ties to fewer half-bits, so exactly 25 % may be the documented boundary, but -24.9 %
  is not a tie. `test_sweep` covers only +-20 %.
- Evidence: `python3 .hunt/dali_min.py 32,-0.25,8,0 100,-0.25,10,0 100,-0.249,15,0` fails,
  and `100,-0.24,...` passes.
- Certainty: possible (a boundary effect; whether "+-25 %" was meant to be inclusive is unclear).

## Checked and found consistent (no finding)

- Lockstep of model and RTL: `sm_fuzz --pau` (seed 917331, 50/50), chip lockstep (seed 55123,
  40/40) and top lockstep (seed 8812, 20/20), run in the project's dev container.
- Model unit tests pass. All program test files that finished pass (can, dali, ethernet,
  fourb5b, hdlc, i2c, i2s, iso7816, jtag, lin, logic). The rest were still running when the
  hunt stopped.
- Rate minimums that hold: uart_tx at 5 clocks; usb_tx at 4; hdlc_tx at H = 256 (2 clocks a bit,
  frames, FCS and tick grid right); i2s_out with i2s_in at H = 768; spi_master at H = 1280 and
  1281 to 1535 (all 4 modes); edges.asm at 4 clocks an edge; modbus_rx at 16 clocks +-2 %;
  modbus_slave at 16 clocks; dali Te = 16 at +-20 %; logic_analyzer 133 samples; uart_autobaud
  from 10 to 511.9 clocks.
- Docs against code: the echo SPI example in `docs/info.md`, the quadrature table, host.py
  register bursts and the MANUAL's instruction encodings.
