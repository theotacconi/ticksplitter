# ac97: notes

`solution.asm` (174 instructions, one SM, 50 MHz clock assumed: BIT_CLK is about 4.07 clocks a cycle).

## How it works

**The PAU does the bit clocking.** I configure it with an external clock on channel B = BIT_CLK (pin 0):
`.pau code=nrz ext cpol=0 cpha=1`. With that setting it shifts on the rising edges and samples on the
falling edges. TX drives SDATA_OUT (pin 2). RX samples SDATA_IN (pin 3, channel A) at each falling
edge. Both are MSB first (`.shift_out left`, `.shift_in left`). A bit the PAU takes on rising edge
`r` reaches the pin at `c(r) + 2` clocks, which is 3.5 to 4.5 clocks after `r`. That puts it
around the next rising edge, so every SDATA_OUT bit lands in the middle of the window between two
falling edges. TX is turned on at the very start, before BIT_CLK runs, so channel B's edges always
go to the PAU and its event queue can never overrun.

**The TX queue is kept full in 8-bit chunks.** An `out pins, n` stalls until the 16-bit queue has
room for `n` bits. A stall therefore ends in the clock after the PAU takes one known bit, so each
stall is tied to BIT_CLK, and a gap-free stream of 256-bit frames follows.

**SYNC is placed from that anchor.** The out of a frame's bits 0..7 always waits for the PAU to
take bit -9 (bit 247 of the previous frame). One clock later, `time now + 131` puts the cursor 8
BIT_CLK periods on, at bit -1's edge. `set pins, 9 @t` raises SYNC there. Then `time + 260` (16
periods on) and `set pins, 8 @t` lower it at bit 15's edge. The unit is 64 ticks. SYNC (pin 1) is
a timed output, so these edges land to the tick. Because the anchor comes every frame,
BIT_CLK's ppm error never builds up.

**Lining RX up with the frames.** RX is turned on 3 clocks after an anchored out (the PAU takes
bit 231 of a virtual frame of zeros, which is sent before the first SYNC). At that offset the
first sample is always that same bit. I worked out the window: RX-on must be in
`(C + 3 clk, C + 6 clk]` after the pop clock `C`, and 3 clocks after the out is `C + 4 clk`. Five
bits are then dropped, so every later `in pins, 8` takes the frame bits `8i+4 .. 8i+11`. The ins
alternate with the outs in the order their data becomes available. Each in or out has about 8
cycles of slack.

**One straight-line body per kind of frame.** The bodies differ only in their first 56 bits and in
what comes after them:
- `wr_body`: idle frames (tag 0) until the SDATA_IN tag shows codec ready (bit 15). It keeps SDATA_IN
  bits -4..11 in X and checks bit 11.
- `idle_body`: an idle frame.
- `hold_body`: an idle frame while X holds a write whose data word has not reached the FIFO yet.
- `read_body`: tag `0xC000`; slot 1 is read bit + address, taken from the host word with
  `out pins,1 / out null,8 / out pins,7`; slot 2 is zero. After a read, the next frame is always
  `idlep_body`.
- `idlep_body`: an idle frame that pushes SDATA_IN bits 36..51 (slot 2 bits 19..4, the codec's
  answer), with `push noblock`.
- `write_body`: tag `0xE000`, slot 1 the address, slot 2 the data in bits 19..4.

**Picking the next frame.** `decide` runs after the out of bits 240..247. If the TX FIFO is empty,
the next frame is idle. Otherwise it pulls the word, and bit 15 picks a read. A write also needs
the TX FIFO non-empty for its data word; if that word is not there yet, the program holds the
request in X and sends idle frames until it comes. The pulls are blocking, but they only stall for
the few clocks a word spends between the IN register and the front, and there are about 14 cycles
of slack before the next frame's anchor. The tags are built in the ISR (`not osr`, `in osr,3`,
`in null,13`).

**Reset.** RESET# (pin 4) is held low 2 µs from the start, then raised. The program then waits,
however long, for BIT_CLK.

## What I tested (`work/`)

- **Codec model (`work/run.py`).** I wrote one for the bench from the spec. BIT_CLK starts 2 to
  20 µs after RESET# rises, at ±50 ppm with a random phase, and SDATA_IN changes on rising edges
  (0 to 400 ticks late). The model samples SYNC and SDATA_OUT at its falling edges from the exact
  tick transitions. It checks that SYNC is high for exactly 16 samples (cycle -1 to bit 14), that
  frames come every 256 cycles, the tag and slot rules, and that no request comes before ready. It
  answers reads in the next frame from a random register file.
- **Checks on each run.** Every SYNC and SDATA_OUT edge is at least 10 ns from every falling edge.
  The commands the codec saw equal the host's requests, and the pushed words equal what it
  returned. I also check the `late` flag, contention, event `overrun`, PAU RX overrun and
  `Chip.hazards`.
- **sigrok.** The pins are exported to a binary capture at 100 MHz, 200 MHz, 500 MHz and 1 GHz and
  run through `sigrok-cli -P ac97`. Its READ/WRITE, ADDR and DATA annotations equal the requests,
  with no warnings or errors.
- **Sweep (`work/sweep.py`, `work/extra.py`).** I ran 24+ seeds, ppm at ±50, start delays of 2 and
  20 µs, hosts pushing one word per clock and one per 100, 300 or 1000 clocks (1000 exercises
  `hold_body`), pull-ups on the pins, and 120-request runs of 250 frames. Every run passed. The
  smallest distance from a SYNC or SDATA_OUT edge to a falling BIT_CLK edge was 360 ticks (28 ns);
  10 ns is required.

## Unsure or not done

- **50 MHz system clock assumed.** The SYNC constants (131 and 260 units) and the stall timing
  depend on it.
- **The SYNC width.** TASK.md says SYNC "falls one cycle before slot 0's last bit" and also "high
  for 16 cycles". I followed the 16 cycles and the Intel spec: rise at the edge before slot 0 bit
  15, fall at the edge that starts slot 0's last bit (bit 0). The codec therefore samples it high
  16 times.
- **Idle frames send tag `0x0000`**, with the valid-frame bit clear, since no slot holds data.
- **The read answer is not checked.** In the frame after a read, the program pushes SDATA_IN
  slot 2 without looking at the codec's tag or address bits.
- **One read per two frames.** A read always takes two frames, because no request goes out in the
  frame that carries its answer. Writes can go every frame.
- **Codec ready is checked only at the start.** If the codec dropped ready later, the program
  would not notice.
- **A full RX FIFO drops the answer.** `push noblock` drops an answer when the RX FIFO is full (133
  words) instead of stalling, because stalling would break the frame stream.
