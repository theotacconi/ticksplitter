# Ticksplitter host interface v1

The host (a microcontroller, e.g. the RP2040 on the Tiny Tapeout demo board) loads programs,
configures and runs the state machines (SMs) and moves data over an SPI slave. Instruction set:
`ISA.md`. Reference model: `sim/model/chip.py`.

## SPI

- Pins: `ui_in[0]` SCLK, `ui_in[1]` MOSI, `ui_in[2]` CS_N, `uo_out[0]` MISO.
- Mode 0 (CPOL = 0, CPHA = 0), MSB first, sampled by the system clock: SCLK high and low phases
  of at least 3 `clk` cycles (`SCLK <= clk / 6`, 8.3 MHz at 50 MHz).
- MOSI is stable at least 2 `clk` cycles (40 ns at 50 MHz) before SCLK rises: each line has its
  own synchronizer, which may take a change in the clock it came or the next, and the written
  word is a 2-cycle path (`src/signoff.sdc`). A mode 0 master that changes MOSI as SCLK falls
  gives it half an SCLK period, 3 cycles or more.
- CS_N falls at least 5 `clk` cycles (100 ns at 50 MHz) before the first SCLK edge: the slave
  sees the fall 2 or 3 clocks after it (synchronizer) and loads MISO's first bit a clock later,
  then the bit crosses the output pad. Closer, the header's MISO starts with a wrong bit, and an
  edge within 2 clocks may be lost. A master whose hardware CS_N leads the first edge by half an
  SCLK period then needs `SCLK <= clk / 10` (5 MHz at 50 MHz). CS_N stays high at least 2 `clk`
  cycles between transactions.
- A transaction is CS_N low, a 16-bit header, then any number of 16-bit data words (a burst),
  then CS_N high. Each word is a host access of one clock (`ISA.md`, Timing within a clock): a
  read word in its first clock, a write word in the clock after its last bit is in.

```
header:  15  14  13 | 12  11 | 10 .. 6 | 5 .. 0
            Op      |   SM   |    0    |  Addr
```

| Op | Command | Each data word |
|---|---|---|
| `000` | NOP | ignored |
| `001` | reserved | ignored |
| `010` | REG_WR | register `Addr` of SM `SM` <= word, then `Addr + 1` |
| `011` | REG_RD | MISO = register `Addr`, then `Addr + 1` |
| `100` | TX_PUSH | TX FIFO <= word (dropped when full; `ISA.md`, FIFOs) |
| `101` | RX_POP | MISO = RX FIFO head, popped (0 when empty); `Addr` = words to pop, 1..63 (`0 = 64`), words beyond them read 0 and pop nothing |
| `110` | IMEM_WR | the first word is an address `A` (0..255 in its low 8 bits), then instruction `A` <= word, then `A + 1` (SM stopped, no `STEP` under way: `CTRL`; `Addr` ignored) |
| `111` | IMEM_RD | the first word is an address `A`, then MISO = instruction `A`, then `A + 1` (SM stopped, no `STEP` under way; 0 while it runs: the port fetches; `Addr` ignored) |

MISO carries the read data during the data words of `REG_RD`, `RX_POP` and `IMEM_RD` after its
address (the value is taken when the word starts) and the SM's `STATUS` register during every
other word. During the header MISO carries the `STATUS` of the previous transaction's SM (SM 0
after reset), taken when CS_N falls: the header's SM field arrives after MISO's top bits. Chip
registers (`Addr` `0x20..0x2F`) ignore `SM`; IMEM addresses take a data word, the same for any
IMEM size.

A read word's MSB is on MISO before its first SCLK edge, so the slave reads a word as the
previous one ends, before it knows whether the master clocks it: reads have no destructive side
effect except `RX_POP`, which pops only its `Addr` words so a burst never loses one. Reading
`NOW_LO` updates the `NOW_HI` snapshot non-destructively; but so does the read ahead of a burst
that ends at `0x2C`. Read the time as one burst from `0x2D`: `NOW_LO`, then `NOW_HI`.

Keep a burst within `0x00..0x3F`: the address counts on past `0x3F` to `0x00` on the chip, while
the model takes no register there.

## Registers of an SM (`Addr` 0x00..0x1F, 0x30..0x3F)

| Addr | Name | R/W | Reset | Fields |
|---|---|---|---|---|
| `0x00` | `STATUS` | R | `0x0005` | whole FIFOs (`ISA.md`, FIFOs): `[0]` TX empty, `[1]` TX full: a `TX_PUSH` now would be dropped (the FIFO's input register still holds the last word; it is set for a few clocks after every push, so during a `TX_PUSH` burst MISO's `STATUS` reads it: room is `FIFO_LEVEL`), `[2]` RX empty, `[3]` RX full, `[4]` stalled, `[5]` enabled, `[6]` `late` (sticky), `[7]` `overrun` (sticky), `[15:8]` PC |
| `0x01` | `WRAP` | RW | `0xFF00` | `[7:0]` `wrap_bottom` (0), `[15:8]` `wrap_top` (255) |
| `0x02` | - | - | `0x0000` | reserved (read 0, writes ignored) |
| `0x03` | `PINBASE` | RW | `0x5000` | `[3:0]` `in_base` (0), `[7:4]` `out_base` (0), `[11:8]` `set_base` (0), `[14:12]` `set_count` (5) |
| `0x04` | `PIN_MASK` | RW | `0xFFFF` | `[15:0]` pins this SM may change |
| `0x05` | `MISC` | RW | `0x0003` | `[0]` ISR shift right (1), `[1]` OSR shift right (1), `[2]` strict timing: a timed write that is not on time is dropped (0; `ISA.md`, Timed writes), `[11:8]` push threshold (0 = 16), `[15:12]` pull threshold (0 = 16) |
| `0x06` | - | - | `0x0000` | reserved (read 0, writes ignored) |
| `0x07` | `COND_CFG` | W | - | `{Slot[9:8], condition[7:0]}`, one condition per write (`ISA.md`, Conditions); reads 0 |
| `0x08` | `COND_CFG01` | R | `0x6160` | `COND_CFG` slots 1 `[15:8]`, 0 `[7:0]` |
| `0x09` | `COND_CFG23` | R | `0xE400` | `COND_CFG` slots 3 `[15:8]`, 2 `[7:0]` |
| `0x0A` | `PAU_MODE` | RW | `0x0000` | `ISA.md`, PAU |
| `0x0B` | `CRC_CFG` | RW | `0x0000` | `ISA.md`, PAU |
| `0x0C` | `CRC_POLY_LO` | RW | `0x0000` | `CRC_POLY[15:0]` (MSB-aligned, as `CRC_RES`) |
| `0x0D` | `CRC_POLY_HI` | RW | `0x0000` | `CRC_POLY[31:16]` |
| `0x0E` | `CRC_RES_LO` | RW | `0x0000` | `CRC_RES[15:0]` |
| `0x0F` | `CRC_RES_HI` | RW | `0x0000` | `CRC_RES[31:16]` |
| `0x10` | `IRQ` | RW | `0x0000` | read: flags `[7:0]`; write: `[7:0]` clear flags whose bit is 1, then `[15:8]` set them |
| `0x11` | `PC` | RW* | `0x0000` | `[7:0]` program counter (0..255, no pages) |
| `0x12` | `X` | RW* | `0x0000` | `[15:0]` scratch register X |
| `0x13` | `Y` | RW* | `0x0000` | `[15:0]` scratch register Y |
| `0x14` | `ISR` | RW* | `0x0000` | `[15:0]` input shift register |
| `0x15` | `OSR` | RW* | `0x0000` | `[15:0]` output shift register |
| `0x16` | `COUNTS` | RW* | `0x1000` | `[4:0]` `isr_count` (0), `[12:8]` `osr_count` (16: OSR empty) |
| `0x17` | `COND01` | R | `0x6160` | `COND` (live) slots 1 `[15:8]`, 0 `[7:0]` |
| `0x18` | `COND23` | R | `0xE400` | `COND` (live) slots 3 `[15:8]`, 2 `[7:0]` |
| `0x19` | `CRC_LO` | R | `0x0000` | `CRC[15:0]` (MSB-aligned; `0xFFFF` on `CTRL.RESET` when `CRC_CFG[5] = 1`) |
| `0x1A` | `CRC_HI` | R | `0x0000` | `CRC[31:16]` (MSB-aligned; `0xFFFF` on `CTRL.RESET` when `CRC_CFG[5] = 1`) |
| `0x1B` | `SM_STATUS` | R | `0x1757` | the `STATUS` operand (`ISA.md`): SM status `[7:0]`, PAU status `[15:8]` |
| `0x1C` | `FIFO_LEVEL` | R | `0x0000` | words in TX FIFO `[7:0]`, in RX FIFO `[15:8]` (0..253; `ISA.md`, FIFOs) |
| `0x1D` | `IRQ_MASK` | RW | `0x00FF` | what reaches `HOST_IRQ`: `[7:0]` IRQ flags when set (`0xFF`), `[8]` RX FIFO not empty (0), `[9]` TX FIFO at most 64 words (0) |
| `0x1E..0x1F` | - | - | `0x0000` | reserved (read 0, writes ignored) |
| `0x30` | `PAU_CODE` | RW | `0x00FA` | the line code table (`ISA.md`, PAU; `0x00FA` = NRZ) |
| `0x31` | `PAU_CFG` | RW | `0x0000` | `[1:0]` `RUN` (`ISA.md`, PAU) |
| `0x32` | `FIFO_SPLIT` | RW | `0x0000` | `[4:0]` `n`: TX ring `8n` words, RX ring `256 - 8n` (1..31; `0 = 16`, 128 each); applied on `CTRL.RESET` |
| `0x33` | `UNIT` | RW | `0x0000` | `[3:0]` time unit `U` (0..15): durations scale by `2^U` ticks (`ISA.md`, Time) |
| `0x34` | `TICK_PINS` | RW | `0x0000` | timed input channels: `[3:0]` channel A pin, `[4]` A on, `[11:8]` channel B pin, `[12]` B on |
| `0x35` | `OUT_TIMED` | RW | `0x0000` | timed outputs (edge placers): `[3:0]` output 0 pin, `[4]` output 0 on, `[11:8]` output 1 pin, `[12]` output 1 on |
| `0x36` | `PAU_HALF_LO` | RW | `0x0100` | PAU half-bit duration `H[15:0]` in ticks (reset `256` = 1 clock; also written by `time half`) |
| `0x37` | `PAU_HALF_HI` | RW | `0x0000` | PAU half-bit duration `H[31:16]` in ticks |
| `0x38` | `T_LO` | RW* | `0x0000` | cursor `T[15:0]`; writing clears `passed` |
| `0x39` | `T_HI` | RW* | `0x0000` | cursor `T[31:16]`; writing clears `passed` |
| `0x3A` | `E_LO` | R | `0x0000` | last popped event instant `E[15:0]` |
| `0x3B` | `E_HI` | R | `0x0000` | last popped event instant `E[31:16]` |
| `0x3C` | `SHARE` | RW | SM 0 `0x01FF`, others `0x0000` | the core and the chip's resources (`ISA.md`, Multiple state machines): `[3:0]` issue slots held, bit `s` = clocks with `now[9:8] = s`; owned: `[4]` the PAU, `[5]` timed input line 0, `[6]` line 1, `[7]` placer 0, `[8]` placer 1. A slot or a resource claimed by several SMs goes to the highest-numbered. The PAU's state and a line's queued events stay with the resource: move one only while the SMs involved are stopped, then `CTRL.RESET` the new owner, which puts it in its reset state (`host.py` `Host.load` does); until then what the new owner sees of it is undefined |
| `0x3D` | `LEAD` | R | `0xFFFF` | the least lead of a timed write since `CTRL.RESET`: `(T - now) >> 8` in clocks at its issue, `0` when not ahead, at most `0xFFFF` |
| `0x3E` | `QMAX` | R | `0x0000` | the most entries seen since `CTRL.RESET` at a clock's start: `[2:0]` timed-write queue, `[6:4]` event queue A, `[10:8]` event queue B |
| `0x3F` | - | - | `0x0000` | reserved (read 0, writes ignored) |

`RW*`: written only while the SM is stopped (`CTRL.EN = 0`); writes while it runs are ignored.
Bits outside the fields above read 0.

## Chip registers (`Addr` 0x20..0x2F, any `SM`)

| Addr | Name | R/W | Reset | Fields |
|---|---|---|---|---|
| `0x20` | `CTRL` | RW | `0x0000` | `[3:0]` `EN`: SM `i` runs while bit `i` is 1. Write only: `[7:4]` `RESET`, `[11:8]` `STEP`, one bit per SM (bits above the number of SMs are ignored) |
| `0x21` | `GPIO` | RW | `0x0000` | open-drain mask, bit = pin; effective on bidirectional pads only |
| `0x22` | `PINS` | R | `0x0000` | values at the output pads, bit = pin (a timed output's after this clock's edge) |
| `0x23` | `PINS_OE` | R | `0xFC00` | output enables of the output pads (`1` on output-only pads, `0` on bidirectional at reset) |
| `0x24` | `PINS_IN` | R | - | `gpio_in`, bit = pin (reflects synchronized pad levels) |
| `0x25` | `IRQ_SUM` | R | `0x0000` | bit `i`: SM `i` requests `HOST_IRQ` (its `IRQ_MASK`) |
| `0x26` | `ID` | R | `0x1154` | `[15:12]` ISA version (`1`), `[11:8]` number of SMs sharing the core (`1` on the Tiny Tapeout chip and the FPGA build), `[7:0]` `0x54` (`'T'`) |
| `0x27` | `PADS_OUT` | R | `0xFCFF` | pins with an output pad |
| `0x28` | `PADS_IN` | R | `0xF8FF` | pins with an input pad |
| `0x29` | `PADS_BIDIR` | R | `0x00FF` | pins whose output and input pads are one bidirectional line |
| `0x2A` | `TICK_CFG` | RW | `0xC080` | `[0]` raw mode (`0`: calibrated fine time; `1`: events carry `{23'b0, bank, k[7:0]}`); `[15:6]` the placers' gain, their taps per reference tap times 512 (reset 770: 1.504; `ISA.md`, Timed outputs). A write sets both: change one by reading the register first |
| `0x2B` | `REF_RISE` | R | `0x9100` | reference line, rising edges: the sum of 256 clocks' codes (Q8.8 taps per half clock), updated every 256 clocks (`ISA.md`, Timed inputs) |
| `0x2C` | `REF_FALL` | R | `0x9100` | reference line, falling edges: as `REF_RISE` |
| `0x2D` | `NOW_LO` | R | `0x0000` | chip time `now[15:0]` (low 8 bits always 0); reading snapshots `now[31:16]` for `NOW_HI` |
| `0x2E` | `NOW_HI` | R | `0x0000` | `now[31:16]` from the most recent `NOW_LO` read |
| `0x2F` | `PIN_INV` | RW | `0x0000` | output polarity, bit = pin: `1` inverts the value the chip drives on the pin (before open drain), for timed and untimed writes and the PAU alike; inputs are not inverted |

- **`RESET`** (bit `i`): resets SM `i`'s runtime state: `PC = 0`, `X = Y = ISR = OSR = 0`,
  `isr_count = 0`, `osr_count = 16`, `T = E = S = 0`, `passed = 1`, `late = 0`, `overrun = 0`, timeout
  flag = 0, event level = 0, event channel = 0, `COND = COND_CFG`, IRQ flags cleared, FIFOs
  cleared (applying `FIFO_SPLIT`), timed-write queue and event queues A/B cleared, PAU reset
  (TX/RX off, queues and sticky errors cleared, `CRC` = initial value), `LEAD = 0xFFFF`,
  `QMAX = 0`. Configuration registers (including `PAU_HALF_LO/HI`, `UNIT`, `TICK_PINS`,
  `OUT_TIMED`, `SHARE`), `IMEM`, shared pin latches and chip-wide `now` are kept.
- **`STEP`** (bit `i`, SM stopped): runs SM `i` for one clock, its first slot after the `CTRL`
  write lands. A slot comes every 4 clocks or sooner, so the `STEP` of an SM that holds one
  finishes before any subsequent SPI word can arrive, and `IMEM_WR` / `IMEM_RD` on the next
  transaction never collide with it.
- A `CTRL` write sets `EN` to bits `[3:0]` and applies `RESET` then `STEP` in the same clock: SMs
  enabled together start on the same clock.

## Pins

The Tiny Tapeout chip implements 1 SM, 2 timed input channels (A and B) plus 1 reference line,
and 2 timed outputs (edge placers); so does the FPGA build, which is the same top (`ISA.md`, Multiple state machines). The 16 pin positions of `ISA.md` map to the Tiny Tapeout
pads: pin `k` (0..7) is `uio[k]`, pin `8 + k` is `uo_out[k]` (output) and `ui_in[k]` (input), on
the pads the host SPI does not use.

| Pin | Output pad | Input pad | Kind |
|---|---|---|---|
| 0..7 | `uio_out[k]`, `uio_oe[k]` | `uio_in[k]` | bidirectional: direction latch, open drain |
| 8, 9 | - (MISO, HOST_IRQ) | - (SCLK, MOSI) | none: reads 0 |
| 10 | `uo_out[2]` | - (CS_N) | output only |
| 11..15 | `uo_out[3..7]` | `ui_in[3..7]` | output and input on separate pads |

- A pin's output value is its latch, overridden by an active PAU TX and placed in time when driven
  by a configured timed output (`ISA.md`, Pins in time, Multiple state machines). On a
  bidirectional pad the direction latch enables it and open drain applies; an output-only pad
  always drives it. On pins 11..15 an input reads `ui_in`, not the value the chip drives: open
  drain, reading the own output and the PAU line monitor need pins 0..7.
- All digital inputs (`gpio_in`) pass a 2-flip-flop synchronizer; timed input channels (`TICK_PINS`)
  tap the input pad directly before the synchronizer (`ISA.md`, Timed inputs).
- `uo_out[1]` `HOST_IRQ`: high while any SM requests it through its `IRQ_MASK`: a flag set, RX FIFO
  not empty, or TX FIFO at most 64 words. FIFO requests clear once the host drains or refills the
  FIFO. It is combinational from those registers, so it can glitch as a FIFO level changes: read it
  as a level, and after an edge interrupt read the cause (`IRQ_SUM`, `IRQ`, `FIFO_LEVEL`).
- Other implementations (an FPGA) report their pads in `PADS_OUT`, `PADS_IN` and `PADS_BIDIR`; the
  reference driver `host.py` refuses open drain on a pin without a bidirectional pad.

## Host data rate

`SCLK <= clk / 6` and a burst of `n` words costs `16 * (n + 1)` SCLK periods: about 7.8 Mbit/s of
data at 50 MHz for long bursts.
