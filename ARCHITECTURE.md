# How Ticksplitter works

Ticksplitter changes a pin, or tells when a pin changed, in **ticks of 1/256 of a clock** (78 ps
at 50 MHz), with nothing but ordinary digital gates. A tick is the unit a program counts in;
what sets how close a real edge lands is the delay lines' taps and how well they are calibrated
(within 0.19 ns for a placed edge in the typical corner of the routed layout:
[WRITEUP.md](WRITEUP.md), Verifying time). The first part of this page shows the idea, with no
knowledge of chip design assumed. The second part goes through every block of the chip. The exact rules, bit by bit, are in
[MANUAL.md](MANUAL.md) (the programmer's manual), [sim/model/ISA.md](sim/model/ISA.md) (the
instruction set) and [sim/model/HOST.md](sim/model/HOST.md) (how a microcontroller talks to the
chip).

## Contents

- [The idea](#the-idea)
- [Words used on this page](#words-used-on-this-page)
- [The whole chip](#the-whole-chip)
- [The journey of a byte](#the-journey-of-a-byte)
- [The host interface](#the-host-interface)
- [The state machine](#the-state-machine)
  - [Program and control](#program-and-control)
  - [Time and ticks](#time-and-ticks)
  - [Timed writes and their queue](#timed-writes-and-their-queue)
  - [X, Y and the ALU](#x-y-and-the-alu)
  - [Conditions](#conditions)
  - [IRQ flags](#irq-flags)
  - [OSR: the output path](#osr-the-output-path)
  - [ISR: the input path](#isr-the-input-path)
  - [FIFOs](#fifos)
- [Timed outputs](#timed-outputs)
- [Timed inputs](#timed-inputs)
- [Why delay lines in standard cells work](#why-delay-lines-in-standard-cells-work)
- [The PAU](#the-pau)
- [Pins](#pins)
- [One state machine on the chip](#one-state-machine-on-the-chip)
- [Why the timing is exact](#why-the-timing-is-exact)

## The idea

A buffer is a small logic gate that just copies its input to its output. The useful thing about buffers is that they add a little delay, in the order of tens of picoseconds. Put a few hundred buffers in a row and tap the output of each one. An edge entering the chain reaches tap *k* after *k* buffer delays.

That's a **delay line**, made only of ordinary buffers.

![A row of 512 buffers of 68 ps; one clock, 20 ns between two rising edges, holds 294 of them, the rest are spare for faster chips; an edge that entered at the first clock edge has passed 147 buffers: 68 ps x 147 = 10 ns](docs/figures/readme_line.svg)

Ticksplitter's output lines have 512 buffers, more than a clock holds even on the fastest chip.

The numbers on this page are those of one bare buffer, 68 ps on a typical chip, to keep the arithmetic simple. In the chip's lines each tap also drives a multiplexer or two latches, so in the routed layout an output tap is about 40 / 59 / 94 ps and an input tap about 59 / 89 / 143 ps (fast / typical / slow chip). The method is the same.

How long is a buffer? The chip can't know it in picoseconds: a buffer's delay changes from chip to chip (about 50 ps on a fast one, 68 ps on a typical one, 95 ps on a slow one) and with the voltage and the temperature. The only time the chip knows exactly is its clock: 20 ns at 50 MHz. So it measures its buffers with the clock, in one more line of buffers, the **reference line**:

1. the line is fed by the clock itself, instead of a pin. The clock is a signal that falls half a clock after it rises;
2. on every rising edge of the clock the line is frozen, like an input line. At that moment the clock's last falling edge entered the line exactly half a clock (10 ns) before, so the buffer it reached is the number of buffers in half a clock;
3. on a typical chip that edge has reached buffer 147, so a whole clock holds 2 × 147 = **294** buffers (20 ns / 68 ps);
4. the measure is repeated every clock and averaged over 256 clocks, so that a single unlucky one doesn't count, and the count follows the chip as it warms up.

![A line of buffers fed by the clock: the clock falls at 10 ns, the line is frozen at the rising edge at 20 ns, and the falling edge has got 147 buffers in, so a clock holds 2 x 147 = 294 buffers](docs/figures/readme_ref.svg)

The chip keeps that count in a register; call it `buffers in a clock`.

A clock is now split into 294 buffers: from steps of 20 ns to steps of 68 ps.

But 294 belongs to this chip, at this temperature, as we said buffers' delay may change: another chip may count 400, or 211. A program can't write its times in buffers, so Ticksplitter defines its own unit of time, the **tick**: **1/256 of a clock**, 78.125 ps at 50 MHz, the same on every chip.

Why 256, and not 512? Two reasons:

- **a tick should be about as long as a buffer.** 1/256 of a clock is 78 ps, close to a typical buffer's 68 ps. A tick of 1/512 would be 39 ps, about half a typical buffer: the last bit of every number would promise a precision that the silicon can't deliver. A tick of 1/128, 156 ps, would throw away half of the buffers' precision;
- **256 is a power of two.** An instant in ticks is `clocks × 256 + ticks`, so its lowest 8 bits (a byte) are the ticks into the clock and the bits above count the clocks: the chip splits an instant in two just by taking its bits apart, with no division.

Programs speak in ticks, and the chip turns ticks into buffers, and back, with a proportion.

```
ticks : 256 = buffers : buffers in a clock
```

Two examples on the typical chip, with 294 buffers in a clock:

- **out**, an edge wanted 144 ticks (11.25 ns) after a clock edge: `144 : 256 = buffers : 294`, so buffers = 144 × 294 / 256 = **165**. The edge is taken from buffer 165;
- **in**, an edge that got 206 buffers into the line before the freeze: `ticks : 256 = 206 : 294`, so ticks = 206 × 256 / 294 = **179**. The edge came 179 ticks (14 ns) before the clock.

On a fast chip, with 400 buffers in a clock, the same 144 ticks are buffer = 144 × 400 / 256 = 225: a different buffer, the same time.

So Ticksplitter counts time in ticks where a normal chip counts clocks. At the same 50 MHz clock, the smallest step a number can say:

| | a normal chip, in clocks | Ticksplitter, in ticks |
|---|---|---|
| `0000000000000001` | 1 clock = 20 ns | 1 tick = 78.125 ps |

Ticks are 256 times finer, and being finer costs nothing in reach: a longer time is just a bigger count.

Ticksplitter uses the delay line both ways:

- **Out:** an instant in ticks splits in two: its upper bits say which clock edge, its lowest 8 bits how many ticks after it. A flip-flop launches the new level on that clock edge into the line, and a **multiplexer** picks the tap: a circuit with many inputs and one output, which connects to its output the input whose number is on its select input. Here the select is the lowest 8 bits, turned into buffers with the measured count, as above. The pin changes at its instant, to a tick (a tick is the resolution; each real edge also carries the lines' error, within 0.19 ns in the typical corner of the routed layout: [WRITEUP.md](WRITEUP.md), Verifying time).

![The instant 11.25 ns is 144 ticks, clock 0 and tick 144: a flip-flop launches the level at rising edge 0 into the buffers; with 294 buffers in a clock, 144 ticks are tap 165, and a multiplexer with select 165 connects it to the pin](docs/figures/readme_out.svg)

- **In:** the input pin runs down a delay line, and on the next rising clock edge the whole line is frozen. Counting how far the edge got tells how long before the clock it arrived.

![An input edge at 26 ns runs down the buffers; the rising clock edge at 40 ns freezes the line with 206 buffers passed, 14 ns or 179 ticks, so the edge came in at 26 ns](docs/figures/readme_in.svg)

- **Calibration:** the reference line keeps the count of buffers in a clock up to date, so the same instant in ticks is the same time on every chip, cold or hot.

![On a fast, a typical and a slow chip a clock holds 400, 294 and 211 buffers, and the same input edge passes 80, 59 and 42: 51 ticks on all three](docs/figures/readme_cal.svg)

*Blue: the buffers one clock holds, counted by the reference line. Yellow: the buffers an input edge passed, 4 ns before the clock. On a faster chip both counts grow, but not their ratio: yellow / blue × 256 is how many ticks before the clock the edge came, 51 on every chip.*

Around this sits a tiny processor for pins, in the family of the Raspberry Pi's PIO: a **state machine** that runs a short program, plus a **line layer** (the PAU) for line codes, bit stuffing and CRCs. The difference is the unit of time: programs don't count clocks, they say *when*.

### Writing programs

With instants to a tick, a program no longer counts clocks. It keeps a **cursor** `T`, moves it
one bit time at a time, and attaches each pin change to it (`@t`). The change waits in a small
queue and reaches the pin at its instant, while the program is already preparing the next one.
This is the UART transmitter running on the chip's model, one frame per clock:

![The UART transmitter: the program runs ahead of the pin, its changes wait in a queue with their instants](docs/figures/cursor_program.svg)

Receiving is the mirror: each input edge comes with its instant. A receiver can anchor its
samples to the start bit's edge, to a tick, or read a byte from the edges alone: the time between
two edges, divided by the bit time, is how many equal bits lie between them.

![A UART byte read from the instants of its edges](docs/figures/timestamps_rx.svg)

The rest of this page is the same chip, block by block.

## Words used on this page

| Word | Meaning |
|---|---|
| **bit** | a single 0 or 1 |
| **word** | 16 bits handled together; registers and FIFOs hold 16-bit words |
| **pin** | a metal contact of the chip: one wire to the outside world |
| **clock** | a signal that ticks at a fixed rate (50 million times a second, every 20 ns, on the chip); the digital logic moves forward once per clock |
| **tick** | 1/256 of a clock (78.125 ps at 50 MHz): the chip's unit of fine time |
| **instant** | a 32-bit tick count naming an exact moment in time |
| **register** | a small piece of memory inside the chip that holds one value |
| **host** | the microcontroller that controls Ticksplitter |
| **program** | a list of instructions; each instruction is one simple action |
| **TX / RX** | transmit (send) / receive |

## The whole chip

![Ticksplitter architecture](docs/architecture.svg)

From left to right:

- **Your microcontroller**, the host, talks to the chip over SPI (4 wires), a simple serial
  link for loading programs and moving data, and receives an interrupt wire, `HOST_IRQ`, that
  the chip raises when it needs attention.
- **The host interface** handles the host's commands: load a program, change a setting, start
  or stop, send data, read data.
- **The state machine** does the work: a tiny processor that runs one instruction every clock,
  schedules pin changes ahead of time, and reads timestamped input edges. The Tiny Tapeout chip
  has one state machine; the instruction set and model also allow two or four.
- **The PAU** (Protocol Acceleration Unit) is an optional helper inside the state machine. It
  handles the parts of a serial protocol that are too fast or too fiddly for software, timed in
  ticks.
- **The time front end** keeps the chip's time `now` and turns instants into edges on the
  outputs and edges into instants on the inputs, using delay lines calibrated against the clock.
- **Pin control** connects the chip to its pins: direction, output polarity, open drain, and
  the two-clock input synchronizer for ordinary pin reads.
- **Your circuit** is whatever Ticksplitter talks to: a sensor, a display, a bus transceiver,
  a USB device, another microcontroller.

Data moves in a straight line, one way in each direction. Blue arrows in the drawings are data,
grey arrows are control and settings.

## The journey of a byte

Sending the letter `A` (the byte `0x41`) over a 115200 baud UART
([programs/uart/uart_tx.asm](programs/uart/uart_tx.asm)):

1. The host writes the byte over SPI. It lands in the **TX FIFO**, a queue of words waiting to
   be sent.
2. `pull block` moves the word from the TX FIFO into the **OSR** (output shift register).
3. `time at least now + 768ticks` puts the cursor `T` 3 clocks ahead after an idle gap, or
   leaves `T` untouched when bytes run back to back.
4. `set pins, 0 @t` queues the start bit at `T`. Two clocks later, the timed output places the
   falling edge at `T`, to a tick.
5. Eight times, `time + x` moves `T` forward by one bit time (`U = 1`, `X = 55556`: 111,112
   ticks = 434.03125 clocks, 115200 baud at 50 MHz within 8 ppm) and `out pins, 1 @t` queues
   the next bit from the OSR at `T`.
6. `time + x` and `set pins, 1 @t` place the stop bit, and a final `time + x` sets the earliest
   start of the next byte. Nothing in the loop counts clocks, and back-to-back bytes never
   drift.

Receiving is the mirror image ([programs/uart/uart_rx.asm](programs/uart/uart_rx.asm)):
`wait event a` pops the start bit's falling edge and records its instant `E`; `time event + y`
moves `T` to the middle of the start bit (`E` + half a bit); eight times, `time + x` and
`in pins, 1 @t` sample the centre of each data bit into the **ISR** (input shift register);
after checking the stop bit, `push` puts the byte into the **RX FIFO**, where the host reads
it over SPI.

The whole UART transmitter is 12 instructions. The rest of this page describes each block along
that path.

## The host interface

The host talks to the chip over **SPI** (mode 0, MSB first; [src/spi.v](src/spi.v)). SPI uses
four wires: a clock (`SCLK`, `ui_in[0]`) driven by the host, data into the chip (`MOSI`,
`ui_in[1]`), data back (`MISO`, `uo_out[0]`), and a chip-select line (`CS_N`, `ui_in[2]`)
pulled low for each exchange. The chip samples SPI with its own clock, so `SCLK` high and low
phases must last at least 3 system clocks (`SCLK <= clk / 6`, 8.3 MHz at 50 MHz, giving about
7.8 Mbit/s on long bursts). `CS_N` must fall at least 5 clocks (100 ns at 50 MHz) before the
first `SCLK` edge and stay high at least 2 clocks between exchanges.

Every exchange (*transaction*) starts with a 16-bit header (`Op`, `SM`, `Addr`) followed by
any number of 16-bit data words:

| Command | What it does |
|---|---|
| `IMEM_WR` / `IMEM_RD` | write / read program memory (first data word is the start address 0..255; SM must be stopped) |
| `REG_WR` / `REG_RD` | write / read settings and status registers (address increments each word) |
| `TX_PUSH` | put words into the TX FIFO (dropped if full) |
| `RX_POP` | take words out of the RX FIFO (`Addr` gives the count, 1..63, 0 = 64, so a burst never loses a word) |

During the header and during write words, MISO sends back the SM's `STATUS` register (FIFO
flags, stalled, enabled, `late`, `overrun`, and the 8-bit PC), so the host sees the state
without a separate read.

Registers `0x00..0x1F` and `0x30..0x3B` belong to an SM; `0x20..0x2F` are chip-wide. A few
matter in everyday use:

- **`CTRL` (`0x20`)** starts, stops, resets, or single-steps SMs. One write can reset and start
  an SM (or several in multi-SM builds) on the same clock.
- **`IRQ_MASK` (`0x1D`)** chooses what raises **`HOST_IRQ`** (`uo_out[1]`): any of the 8 IRQ
  flags, data waiting in the RX FIFO, or the TX FIFO at or below 64 words.
- **Time registers**: `UNIT`, `TICK_PINS`, `OUT_TIMED`, `PAU_HALF_LO/HI`, `T_LO/HI`, `E_LO/HI`
  per SM, and `NOW_LO/HI`, `REF_RISE`, `REF_FALL`, `TICK_CFG` chip-wide. Reading `NOW_LO`
  snapshots `NOW_HI` so the host gets a consistent 32-bit time.

Every command and register is listed in [sim/model/HOST.md](sim/model/HOST.md). In practice
[sim/model/host.py](sim/model/host.py) drives the interface and
[sim/model/asm.py](sim/model/asm.py) turns assembly text into the program words and register
settings.

## The state machine

A state machine (SM, [src/ts_sm.v](src/ts_sm.v)) is a small processor that runs one
instruction every clock. It has:

- its own **program memory** of 256 instructions, loaded by the host;
- **time registers** (`T`, `S`, `E`, `H`, unit `U`, and the `passed` flag) for computing and
  measuring instants;
- a 4-entry **timed-write queue** that holds scheduled pin changes until their clock comes;
- two 16-bit working registers, **X** and **Y**, and a small **ALU**;
- four programmable **conditions** for jumps and waits;
- eight **IRQ flags** to signal the host (or a peer SM);
- two 16-bit shift registers, **OSR** and **ISR**, for moving bits to and from the pins;
- two **FIFOs** (TX and RX) backed by one 256-word SRAM;
- a **PAU**, the optional line layer.

### Program and control

![Program and control](docs/blocks/core.svg)

There is no clock divider: the SM runs one instruction on every clock. The **PC** (program
counter) is 8 bits wide and reaches all 256 instructions directly, with no pages. After each
instruction the PC normally moves to `PC + 1`; when it reaches `wrap_top` it jumps back to
`wrap_bottom` at no extra cost (the *wrap*).

Each instruction is 16 bits. Bits `[15:13]` choose one of eight opcodes, and bits `[12:0]`
carry that opcode's fields (there is no delay or side-set field):

| Opcode | Instruction | What it does |
|---|---|---|
| `000` | `jmp` | jump to any address 0..255, always, on `x--` / `y--`, or on `cond0..cond3` |
| `001` | `time` | move `T`, set step `S` or PAU half-bit `H`, or measure `(E - T)` / `(now - T)` into `X` or `Y` |
| `010` | `in` | shift 1..16 bits into the ISR; `in pins @t` / `@t+` samples at instant `T` |
| `011` | `out` | shift 1..16 bits out of the OSR (to pins, pindirs, PAU, X, Y, ISR, or PC); `@t` / `@t+` schedules at `T` |
| `100` | `mov`, `add`, ... | 16-bit ALU operations between registers, pins, pindirs, `STATUS`, or `COND` |
| `101` | `wait` | stall until `T`, an input event (channel A, B, or any), or a condition level, with optional deadline `until t` |
| `110` | `irq`, `push`/`pull`, `flush`, `pau` | set/clear/wait IRQ flags, move FIFO words, clear time/event queues, or control PAU CRC/TX |
| `111` | `set` | write an 8-bit constant (0..255) to pins, pindirs, X, Y, or `PAU_CTL` (`@t` / `@t+` on pins, pindirs, `PAU_CTL`) |

An instruction can **stall** — stay at the same PC until what it needs is ready: a `pull`
while the TX FIFO is empty, a `push` while the RX FIFO is full, a timed write while its 4-deep
queue is full, an untimed pin write while that queue is not empty, a `wait`, an `in pins @t`
waiting for its sample, a `wait` on an IRQ flag, or a PAU queue or CRC action. Every stall
comes from a known cause, so timing stays predictable.

### Time and ticks

All timing in Ticksplitter starts from **`now`**, a chip-wide 32-bit unsigned counter of ticks
([src/ticksplitter.v](src/ticksplitter.v)). `now` starts at 0 on chip reset, advances by 256
every clock (its low 8 bits are always 0; the hardware stores the upper 24-bit clock count),
wraps every 2^24 clocks (about 335.5 ms at 50 MHz), and is not reset by a per-SM `CTRL.RESET`.

Instants are compared modulo 2^32: `a` is before `b` when `(b - a)` as a signed 32-bit number
is positive. That gives a valid window of +/- 2^31 ticks (about 167.8 ms at 50 MHz). Longer
delays are written as loops.

Each SM keeps five time registers and one flag ([sim/model/ISA.md](sim/model/ISA.md),
[src/ts_sm.v](src/ts_sm.v)):

- **`T` (32 bits, the cursor):** the instant the next timed action refers to — pin writes
  (`@t`, `@t+`), pin samples (`in pins @t`), `wait until t`, `wait ... until t`,
  `wait ... after t`, and interval measurements.
- **`U` (4 bits, host register `UNIT`, 0..15):** scales every duration `d` by `2^U` ticks
  (`d << U`). Because `65535 << 15 < 2^31`, any 16-bit duration in `X`, `Y`, `OSR`, or `S`, and
  any 9-bit `time` immediate, fits in the forward half of the 32-bit window. Example: WS2812B
  LEDs run at 800 kHz (1250 ns per bit, 62.5 clocks at 50 MHz); with `U = 7` (128 ticks = 10 ns
  per unit), the program simply writes `time + 40`, `time + 80`, and `time + 45` for 400 ns,
  800 ns, and 450 ns.
- **`S` (16 bits, the step):** set by `time step d`. Any timed write or sample marked **`@t+`**
  uses `T` and then sets `T = T + (S << U)` in the same clock. On a fixed-rate stream, one
  `out pins, 1 @t+` places an edge and advances to the next bit in a single instruction, doing
  the job of a delay counter, but to a tick.
- **`E` (32 bits):** the instant of the last input edge popped by `wait event`. `time event + d`
  anchors `T` to that edge, and `time x` / `time y` stores `(E - T) >> U` (or `(now - T) >> U`
  with `time now x`), clamped to `0..65535` (0 if negative). Example: measuring a pulse width
  is `wait event a`, `time event + 0`, `wait event a`, `time x`.
- **`H` (32 bits):** the PAU half-bit time in ticks (`PAU_HALF_LO/HI`, reset 256), also
  writable live by `time half d` for autobaud.
- **`passed` (1 bit, sticky):** checked at the start of every clock the SM runs. As soon as
  `now` is at or after `T`, `passed` becomes 1 and stays 1 until `T` is written again (and
  resets to 1 on `CTRL.RESET`). Every test of "has `T` come?" uses `passed`. Without it, an SM
  left idle for more than 167.8 ms would see `now - T` wrap around and mistake an old `T` for
  the future. With `passed`, `time at least now + d` always catches up after any idle gap,
  however long, yet leaves `T` untouched when frames arrive back to back.

### Timed writes and their queue

`set pins @t`, `set pindirs @t`, `out pins @t` (when PAU TX is off), and `out pindirs @t` do
not change the pins immediately. They push an entry — target instant `T`, pins or pindirs,
pin mask, and value — into the SM's **4-entry FIFO timed-write queue**
([src/ts_sm.v](src/ts_sm.v)).

The queue lets the program run a few edges ahead of the wire. In a WS2812B loop, for instance,
each bit schedules a rising edge and a falling edge; the 4-entry queue buffers two full bits
(125 clocks), so loop branches and `out` autopulls never threaten a deadline.

The queue follows six rules ([sim/model/ISA.md](sim/model/ISA.md)):

1. **On time means at least 2 clocks ahead.** A timed write issued in clock `now` is on time
   when `passed = 0` and `(T - now) >= 512` ticks. Those 2 clocks give the hardware one clock
   to pop the entry ahead of the edge and compute its delay-line tap count, and the next rising
   edge to launch it.
2. **Queue full stalls.** If 4 entries are already waiting, the instruction stalls and retries
   next clock without consuming OSR bits or marking itself late.
3. **Popping in time.** At the start of each clock, consecutive head entries whose instant falls
   in the upcoming clock `[now + 256, now + 512)` pop together. Writes to different pins at the
   same `T` take effect together; two writes to the same pin at the exact same `T` coalesce
   with the later write winning.
4. **Timed outputs vs ordinary pins.** A `pins` write to a configured timed output fires at `T`
   exactly. Any write to a non-timed pin — and every `pindirs` write — updates the pin latch at
   the first rising clock edge at or after `T`: `s(T) = (T + 255) & ~255` (rounded up, never
   early: at `now + 256` if `T[7:0] == 0`, else deferred one clock to `now + 512`).
5. **Late writes set `late`.** If a timed write is issued with `passed = 1` or
   `(T - now) < 512`, or if a queued entry is already past when it reaches the head, or if a
   second entry tries to move the same timed output at a different instant within the same
   clock, the SM sets the sticky **`late`** flag (SM status 11, host `STATUS[6]`) and applies
   the write at the next rising clock edge (`now + 256`, or after earlier entries in the
   queue).
6. **Untimed writes wait in line.** An untimed pin write (`set`, `out`, or `alu` without `@t`)
   stalls until the timed-write queue is empty, then applies at `now + 256`, so an untimed
   write never overtakes a scheduled one. `flush` can drop queued writes if a protocol aborts
   (an edge already launched at the previous clock edge is not affected).

### X, Y and the ALU

![X, Y and the ALU](docs/blocks/alu.svg)

**X** and **Y** are two 16-bit registers for counting, durations, and temporary values. A loop
uses `set y, 7` (8-bit constants 0..255) then `jmp y--, bit` to run 8 times; `time x` and
`time y` write measured intervals into them.

The **ALU** (Arithmetic Logic Unit) takes the current value of a destination `D` and a source
`S`, and writes `D op S` back to `D`:

- `mov` copies `S`, `rev` copies `S` with its 16 bits reversed;
- `and`, `or`, `xor`, `xnor` combine `D` and `S` bit by bit (`xnor d, null` is bitwise NOT);
- `add` and `sub` add and subtract (16 bits, wrapping).

Sources and destinations include `X`, `Y`, `ISR`, `OSR`, all 16 `PINS` and `PINDIRS` (untimed,
within `PIN_MASK`), `NULL`, `STATUS` (read-only), and `COND` (write-only, rewriting one of the
4 condition slots from the next clock).

### Conditions

![Conditions](docs/blocks/conditions.svg)

`jmp` and `wait` test one of **4 programmable condition slots** (`COND0..COND3`), each 8 bits
choosing a source, an index, and an invert bit:

- a GPIO pin (`0..15`, or `in_base + Index` mod 16);
- an IRQ flag (`0..7`, own or peer);
- one bit of `X` or `Y` (`0..15`);
- an **SM status bit** (`0..13`): `X == 0`, `Y == 0`, `X == Y`, `timeout`, OSR empty, ISR full,
  TX FIFO empty, RX FIFO full, a pin changed since last clock, **event level** (9), **event
  channel** (10), **`late`** (11), **`overrun`** (12), and **`passed`** (13);
- a **PAU status bit** (`0..12`): TX idle, RX idle, TX queue empty, RX queue not empty,
  `CRC == CRC_RES`, stuff error, RX overrun, the four 2-pin line states, and monitor `bit error`.

The host writes `COND_CFG`; `CTRL.RESET` copies it into live `COND`, and the program can
rewrite any slot with the ALU while running.

`wait` has three modes (there is no wait for a pin edge: input edges come from timed
inputs):

- `wait until t`: stalls until `passed = 1`.
- `wait event <a|b|any> [until t | after t]`: pops the oldest event from channel A, channel B,
  or whichever came first (`any`, A on a tie), loading `E`, event level, and event channel.
  With `after t`, any queued head at or before `T` is dropped first. With `until t`, if
  `passed = 1` before an event arrives, the wait finishes and sets the `timeout` status bit.
- `wait <0|1> cond [until t]`: stalls until the chosen condition slot has that level, or until
  `passed = 1` when `until t` is given (setting `timeout`).

### IRQ flags

![IRQ flags](docs/blocks/irq.svg)

Each SM has **8 flags** (`0..7`), set or cleared by `irq` or by the host's `IRQ` register.
`irq wait n` sets flag `n` and stalls until it is cleared. Through `IRQ_MASK`, any flag (along
with RX FIFO not empty on bit 8 and TX FIFO at most 64 words on bit 9) raises the chip's
**`HOST_IRQ`** pin (`uo_out[1]`) so the microcontroller does not have to poll.

In builds with two or four SMs, peer SMs (`0` and `1`, `2` and `3`) can also set, clear, and
test each other's flags. On the one-SM Tiny Tapeout chip, peer flags read 0 and writes to them
are ignored.

### OSR: the output path

![OSR: the output path](docs/blocks/osr.svg)

The **OSR** (Output Shift Register) holds one 16-bit word being sent. `pull` loads it from the
TX FIFO (a non-blocking `pull` on an empty FIFO copies `X` instead). Each `out` shifts 1..16
bits out to `PINS` (or the PAU TX queue when PAU TX is on), `PINDIRS`, `X`, `Y`, `ISR`,
`NULL`, or `PC` (a computed jump to `value[7:0]`). Adding `@t` or `@t+` on `out pins` or
`out pindirs` schedules the write in the timed-write queue. `time` can also read the OSR as a
duration without shifting or pulling.

Bits leave lowest first (*shift right*, as in UART) or highest first (*shift left*, as in SPI).
A counter tracks bits used; with **autopull** on (`auto`), once `osr_count` reaches the host's
pull threshold (1..16), `out` refills the OSR from the TX FIFO automatically — even in the same
clock after the shift if a word is ready, so continuous streams run without gaps.

### ISR: the input path

![ISR: the input path](docs/blocks/isr.svg)

The **ISR** (Input Shift Register) collects 1..16 bits on each `in` from `PINS` (or the PAU RX
queue when PAU RX is on), `X`, `Y`, `ISR`, `OSR`, `STATUS`, or `NULL` (zeros). `push` moves
the word into the RX FIFO and clears the ISR and its bit counter; with **autopush** (`auto`),
`in` pushes automatically once `isr_count` reaches the push threshold.

**Sampling `@t`:** `in pins, n @t` (or `@t+`, with PAU RX off) samples the pins as they were at
the first rising clock edge at or after `T`, `s(T) = (T + 255) & ~255`. Because every digital
input passes a 2-clock synchronizer, that sample appears on `gpio_in` at `target = s(T) + 512`.
The SM stalls until `now == target` and then shifts `n` bits into the ISR; if `now` is already
past `target`, it sets `late` and shifts the current `gpio_in` immediately. In the UART
receiver, `in pins, 1 @t` samples the centre of each data bit cleanly without polling.

### FIFOs

![TX and RX FIFOs](docs/blocks/fifo.svg)

A **FIFO** (First In, First Out) is a queue where words leave in the order they arrived
([src/fifo.v](src/fifo.v)). The SM has two — **TX** (host to SM) and **RX** (SM to host) —
sharing one 256 x 16 single-port SRAM.

Each queue has three stages with no bypasses: a 1-word register on the host side, a ring in
SRAM (128 words each by default), and a 4-word fast front next to the SM. That gives **133
words** each way by default (`8n + 5` TX and `261 - 8n` RX, where `n = FIFO_SPLIT`, 1..31,
0 = 16, applied on `CTRL.RESET`). Moving the split gives up to **253 words** one way and 13
the other — enough to hold a burst when the wire is faster than SPI, as in 10BASE-T Ethernet.

The SRAM port serves one move per clock in round-robin order — TX refill, TX store, RX store,
RX fetch — so every pending request is served within 4 clocks (and a lone request every clock).
Because an SPI word takes at least 96 clocks, the host always finds room in its IN register and
a ready word in its OUT register, while the SM only touches its 4-word fronts.

## Timed outputs

![Timed outputs](docs/blocks/timed_out.svg)

Each SM has **2 timed outputs** (edge placers) — **2 on the Tiny Tapeout chip**. The SM's
`OUT_TIMED` register assigns each placer to any of the 16 pin positions (within `PIN_MASK`) and
turns it on. Any timed `pins` write or PAU TX edge targeting that pin uses the placer instead
of waiting for the next clock edge.

A timed output has two parts ([src/ticksplitter.v](src/ticksplitter.v),
[src/tick_line_cells.v](src/tick_line_cells.v)):

1. **Launch flip-flop.** Every output pin comes from a single flip-flop (`pad_q`) that combines
   the pin latch, PAU override, and `PIN_INV` before the clock edge, so handoffs never glitch.
   At rising edge `T & ~255`, that flip-flop launches the new pin level.
2. **Tapped delay line (`tick_out`).** The flip-flop feeds a chain of **512 `sg13cmos5l_buf_1`
   buffers** (a 20 ns clock period is about 505 taps in the fast corner, so 512 always spans
   a full clock). To keep the selector small, a 32:1 tree of explicit `sg13cmos5l_mux2_1` cells
   picks every 16th tap (`sel[8:4]`), feeds a 15-buffer (16-tap) fine line, and a 16:1
   `mux2_1` tree picks the final tap (`sel[3:0]`). Explicit `mux2_1` cells hold their output
   steady when both inputs agree, so changing the select while the line behind the last edge
   holds one level does not glitch.

To choose how many taps `n` delay an edge by `f = T[7:0]` ticks (0..255) into its clock,
[src/ticksplitter.v](src/ticksplitter.v) multiplies `f` by a factor `G`, the placer taps a clock
holds:

```
G = ((REF_RISE + REF_FALL + 768) * gain + 2^13) >> 14
n = min((f * G + 1024) >> 11, 511)
```

`REF_RISE + REF_FALL + 768` is the reference line's taps per clock (`768` adds the 1.5-tap
offset of each polarity's 256 summed codes). The placer's taps are not the reference line's:
those each drive two latches, the placer's only the next buffer, so a placer tap is faster, by
1.50 to 1.59 across the corners of two routed layouts. `gain` (`TICK_CFG[15:6]`, reset 770, so
1.504) carries that ratio, and a host can trim it per chip by placing edges on a pin a timed
input watches. A serial multiplier recomputes `G` every 256 clocks, with the factors `R`.

The fine line's taps are slower again (each drives a mux input): 5/4 of a coarse tap. So the
coarse tree takes `n >> 4` groups of 16 taps and the fine tree `(4 * (n & 15) + 2) / 5` fine
taps. The select is registered alongside `pad_q` at the launching clock edge, and kept through
the next clock unless that clock launches a timed edge: an edge placed late in its clock is still
in the line when the next one starts (the taps plus the trees' ~1 ns), and a select back at 0
then let it out up to 2 ns early in the routed layout. Because one
flip-flop launches the pin, a timed output changes at most once per clock; silicon adds the same
fixed path delay (flip-flop, mux trees, pad) to every edge, so intervals between edges stay
exact to the taps.

Example: at 115200 baud, consecutive UART edges fall 434.03125 clocks apart. From bit to bit,
`T[7:0]` steps by 8 ticks (0.625 ns), and the placer smoothly shifts each edge across the 20 ns
clock period instead of snapping it to 434 or 435 clocks.

## Timed inputs

![Timed inputs](docs/blocks/timed_in.svg)

Each SM has **2 timed input channels**, **A** and **B** (**2 on the Tiny Tapeout chip**), plus
**1 shared reference line** for the chip ([src/tt_um_theotacconi_ticksplitter.v](src/tt_um_theotacconi_ticksplitter.v)).
`TICK_PINS` chooses which pin (0..15) each channel watches and enables it. Unlike ordinary pin
reads, a timed input taps the input pad directly, **before** the 2-flip-flop synchronizer.

### Two-bank capture

In [src/tick_line_cells.v](src/tick_line_cells.v), the input runs down **226 `sg13cmos5l_buf_1`
buffers**: enough to hold one half-clock (10 ns at 50 MHz) even in the fast corner, where the
routed layout's reference line counts 164 to 174 taps in a half clock (108 to 117 typical). Every tap feeds **two latches**:

- **Bank 0 (`ql`, `dllrq_1`)** is transparent while `clk` is low and freezes at the **rising**
  edge `256n`, capturing the low half `(256n - 128, 256n]`.
- **Bank 1 (`qh`, `dlhrq_1`)** is transparent while `clk` is high and freezes at the **falling**
  edge `256n + 128`, capturing the high half `(256n, 256n + 128]`.

Two banks use the same number of latches as one full-period line, but half the buffers and half
the travel distance, which halves supply-noise accumulation and gives each bank's encoder a
full half-clock (10 ns) to read the frozen taps ([src/tick_in.v](src/tick_in.v)).

The encoder (`tick_enc` in [src/tick_in.v](src/tick_in.v)) finds the newest edge in two steps:
first it checks 14 coarse group boundaries (every 16 taps) to find the first group whose end
differs from tap 0's level, then it scans that group's 18 taps to locate tap `k` (meaning the
edge travelled `k + 1.5` taps, +/- 0.5 tap, before the bank froze). Every tap is filtered by a
**majority of three** adjacent latches so a single latch caught mid-transition is outvoted.

Each half-clock records at most one edge: an odd number of edges records the newest edge and
the end-of-half level, while an even number (a pulse shorter than half a clock, < 10 ns at
50 MHz) is not seen. A channel can therefore capture up to **2 edges per clock**.

### The event queue and the latency rule

At each rising clock edge `m + 1`, `tick_in` registers the two halves that froze at `256m`
(bank 0) and `256m + 128` (bank 1). During clock `m + 1`, [src/ticksplitter.v](src/ticksplitter.v)
converts their tap codes into 32-bit instants and loads them into the SM's **4-deep event
queue** for channel A or B (`{instant, level}`, chronological order: bank 0 then bank 1). If an
edge arrives when the queue is already full, the new edge is dropped and the SM sets sticky
**`overrun`** (SM status 12, host `STATUS[7]`). While the PAU uses a channel, its events go
directly to the PAU instead of the queue.

That pipeline gives a fixed **latency rule** ([sim/model/ISA.md](sim/model/ISA.md)):

- an edge in the first half of clock `n`, `(256n, 256n + 128]`, becomes visible at the start of
  clock `n + 2`;
- an edge in the second half of clock `n`, `(256n + 128, 256n + 256]`, becomes visible at the
  start of clock `n + 3`.

Every edge therefore arrives **1.5 to 2.5 clocks** (384 to 640 ticks) after it happened. Said
another way, at the start of clock `now`, every edge with instant `e <= now - 384` has been
delivered.

### Calibration by the reference line

Buffer delay varies across chips, voltage, and temperature, and rising edges do not travel at
the exact same speed as falling edges. The **reference line** (`u_ref` in
[src/tt_um_theotacconi_ticksplitter.v](src/tt_um_theotacconi_ticksplitter.v)) is an identical
`tick_in` fed by the chip's own clock `clk`. Every clock, it measures one falling edge
(`ref_k0`) and one rising edge (`ref_k1`) that are **exactly half a clock (128 ticks) old**.

Over every **256-clock window** (5.12 us at 50 MHz), [src/ticksplitter.v](src/ticksplitter.v)
sums those 256 codes into **`REF_RISE`** and **`REF_FALL`** (Q8.8 taps per half-clock; reset
`0x9100`, 145 taps). When a window ends, a serial restoring divider takes 24 clocks (12 bits
for rising, 12 for falling) to compute one calibration factor per polarity:

```
R = min(floor(2^26 / (REF + 384)), 4095)
```

which enters service 32 clocks after the window ends (reset value 1789). When an input event
with code `k` is delivered, its offset before the bank's closing edge `close` is computed with
the `R` of its polarity (`REF_RISE` for level 1, `REF_FALL` for level 0):

```
offset  = min(((2k + 3) * R + 2048) >> 12, 128)
instant = close - offset
```

That is `(k + 1.5)` taps divided by the measured taps per half-clock, times 128 ticks,
rounded. Example: if a falling edge arrives 3 ns before a rising clock edge, bank 0 catches it
around tap 34 (about 85 ps a tap in the typical corner of the routed layout); calibration
scales 35.5 against the reference's ~118.5 taps per 10 ns and stamps it 38 ticks (2.97 ns)
before the rising edge. Setting `TICK_CFG[0] = 1` enables
**raw mode**, storing `{23'b0, bank, k[7:0]}` directly so the delay lines can be inspected on
silicon.

## Why delay lines in standard cells work

Digital chips normally restrict everything to clock edges. Ticksplitter resolves edges between
them, in taps of 40 to 143 ps counted in 78 ps ticks, from ordinary standard cells, with no
analog circuits and no PLL, for four reasons ([src/tick_line_cells.v](src/tick_line_cells.v),
[src/tick.sdc](src/tick.sdc), [agents/KNOWLEDGE.md](agents/KNOWLEDGE.md)):

1. **A tap is about a tick.** On IHP 130 nm CMOS5L, one routed `sg13cmos5l_buf_1` delays an
   edge by **45.8 / 68.3 / 108.6 ps** (fast / typical / slow corner). In the lines, where each
   tap also drives latches or a multiplexer, the routed layout's taps are **40 / 59 / 94 ps**
   for an output and **59 / 89 / 143 ps** for an input; a clock still fits inside 512 output
   taps, and half a clock inside 226 input taps, in the fast corner.
2. **Process, voltage, and temperature drift are shared across the die.** The slow corner is
   about 1.57x slower than typical, so an uncalibrated buffer chain would be useless. Because
   the input lines, output lines, and reference line are all built from the same `buf_1` cells
   on the same silicon, their delays move together. Measuring the clock every 256 clocks cancels
   that drift continuously for both polarities. Through the routed layout's delays, a placed edge
   lands within **±125 / 189 / 197 ps** of its instant (fast / typical / slow), and in gate-level
   simulation a measured edge is read with **68 to 88 ps rms** of error; on the
   Tang Nano FPGA prototype, twin carry chains correlated at **0.973** and a clock-fed
   reference line cut real edge error from 191 ps to 106 ps.
3. **Metastability and glitches are contained.** An asynchronous input edge can hit a latch
   just as it closes; majority-of-three filtering in `tick_enc` outvotes any single uncertain
   latch. On the output side, a single launch flip-flop and explicit `mux2_1` trees keep every
   placed edge glitch-free.
4. **The synthesis and layout tools are constrained to preserve the lines.** Left alone,
   synthesis removes "redundant" buffer chains, and clock-tree synthesis treated the clock-fed
   reference line as a clock net and built 226 clock trees on it. Hand-instantiated `(* keep *)`
   cells, dont-touch rules ([src/config.json](src/config.json)), and
   [src/tick.sdc](src/tick.sdc) (`set_disable_timing` on the reference line's first tap,
   `set_false_path` on async latch inputs and delayed outputs) keep the chains untouched while
   the rest of the chip closes timing at 50 MHz across every corner (down to 1.08 V and 125 C,
   1.26 ns of setup slack).

One physical detail matters on the board ([docs/info.md](docs/info.md),
[agents/KNOWLEDGE.md](agents/KNOWLEDGE.md)): because a timed input watches the pad before the synchronizer,
a slowly rising wire (such as an open-drain bus with a weak pull-up) can cross the input
threshold more than once and queue an extra rise/fall pair. Keep pull-ups strong and wires
short.

## The PAU

![PAU](docs/blocks/pau.svg)

Some parts of a serial protocol are too fast or too fiddly to do one bit at a time in a
program. The **PAU** (Protocol Acceleration Unit, [src/pau.v](src/pau.v)) sits between
`out`/`in pins` and the pins, and runs its own bit timing in **ticks**. It is optional:
programs that do not enable it drive and read the pins directly, as in the UART example.

When PAU TX is on, `out pins` appends bits into its 16-bit **TX queue** and the PAU drives pin
`out_base` (and `out_base + 1` with `PIN2`). When PAU RX is on, `in pins` takes already-decoded
bits from its 16-bit **RX queue**. Each feature is a setting, not a hardwired protocol:

- **Line code (`PAU_CODE`).** A 16-bit table says what the line does (hold, toggle, 0, or 1) in
  each half of a bit given the bit and the previous bit, covering NRZ, NRZI (USB, HDLC),
  Manchester (10BASE-T Ethernet, DALI), biphase mark (USB PD), FM0, differential Manchester,
  and Miller (MFM floppy disks).
- **Bit timing in ticks (`H`).** With its own clock (`EXT = 0`), a half-bit lasts `H` ticks
  (`PAU_HALF_LO/HI`, minimum 256, or written live by `time half d`). The transmitter advances a
  32-bit phase accumulator `tx_t += H` (starting at `T` if turned on with `set pau_ctl @t`,
  else `now + 512`) and places edges through the SM's timed outputs when configured on its
  pins. With an external clock (`EXT = 1`, level codes), **channel B** timed-input events
  supply the shift and sampling edges for all four SPI `CPOL`/`CPHA` modes.
- **Clock recovery from edge instants.** With RX on, the PAU takes **channel A** timed-input
  events directly and tracks one 32-bit phase accumulator `rx_t` up to the horizon `now - 384`:
  level codes re-anchor at `e + H` (bit centre) and step by `2H`; transition codes re-anchor at
  `e + H/2` and step by `H`, ending a frame after more than `RUN + 2` half-bits at one level or
  a code violation. Because edges arrive with tick instants rather than clock-grid samples,
  10BASE-T Ethernet (`H = 640` ticks at 50 MHz) receives at 50 MHz without needing a faster
  clock.
- **Bit stuffing.** Inserts a stuffed bit after `STUFF_LEN` qualifying bits (USB, CAN, HDLC)
  when sending, removes it when receiving, and sets sticky `stuff error` if the stuffed bit is
  wrong.
- **CRC.** Computes any 1-to-32-bit MSB-aligned CRC (`CRC_CFG`, `CRC_POLY`, `CRC_RES`), one bit
  per clock, as data bits pass TX or RX (or fed from the ISR with `pau crc_feed`), appends it
  on `pau crc_append`, and reports `CRC == CRC_RES`.
- **Monitor.** On a shared wired-AND bus (CAN, LIN, 1-Wire), compares each monitored TX bit
  against channel A's level at the end of its first half (`t_start + H`, or at the channel B
  sampling edge when `EXT = 1`). On a mismatch, it sets sticky `bit error` and releases the
  pins immediately.

A protocol is then one point in those settings plus a short framing program: USB low speed, for
example, is NRZI on two complementary pins (`PIN2`), bit stuffing after six 1s, a CRC-16, and a
short program that handles packet framing and end-of-packet states.

## Pins

The instruction set has **16 pin positions**, numbered 0 to 15. On the Tiny Tapeout chip
([src/tt_um_theotacconi_ticksplitter.v](src/tt_um_theotacconi_ticksplitter.v),
[docs/info.md](docs/info.md)), 14 are usable:

| Pins | Pads | What they can do |
|---|---|---|
| 0 to 7 | `uio[0..7]` | bidirectional: direction latch, open drain, PAU monitor |
| 8, 9 | — | none: those pads belong to the host SPI (`SCLK`, `MOSI`, `MISO`, `HOST_IRQ`) |
| 10 | `uo_out[2]` | output only (its input pad is `CS_N`) |
| 11 to 15 | `uo_out[3..7]`, `ui_in[3..7]` | output and input on separate pads |

**Pin control** ([src/ticksplitter.v](src/ticksplitter.v)) does four things:

- **Direction.** Bidirectional pins are outputs or inputs under `set pindirs`, `out pindirs`,
  or `alu pindirs`. Direction changes always happen on a rising clock edge.
- **Output polarity (`PIN_INV`).** Setting bit `i` of chip register `PIN_INV` inverts the
  output driven on pin `i` (before open drain) for timed writes, untimed writes, and PAU TX
  alike, without inverting inputs. Example: switching an SPI controller between `CPOL = 0` and
  `CPOL = 1` is one bit in `PIN_INV`, with the same program.
- **Open drain (`GPIO`).** On shared buses (I2C, 1-Wire, SWD), a pin marked open drain only
  pulls low or floats (an external pull-up resistor pulls it high). Only pins 0..7 support open
  drain and reading back their own driven wire.
- **Input synchronizer vs timed inputs.** Ordinary pin reads (`gpio_in`) pass a 2-flip-flop
  synchronizer so the digital logic always sees a clean 0 or 1, exactly two clocks late. Timed
  inputs (`TICK_PINS`) bypass the synchronizer and read the pad directly.

Every output pin is driven from a single flip-flop (`pad_q`, optionally followed by a timed
output's delay line), so switching between the pin latch, the PAU, and `PIN_INV` never glitches
a clock line.

## One state machine on the chip

The Tiny Tapeout chip fits in **8 x 4 tiles (1.72 x 0.71 mm)** on IHP 130 nm CMOS5L and carries
**one state machine** (`ID = 0x1154`: ISA v1, 1 SM, `'T'`;
[src/tt_um_theotacconi_ticksplitter.v](src/tt_um_theotacconi_ticksplitter.v)).

Why one? A second state machine does not fit the tiles with room to route
([agents/KNOWLEDGE.md](agents/KNOWLEDGE.md), "Final audit of two SMs"). Time as data is not
cheap: a second SM adds 141.8k um^2 of cells to 451.0k (its registers 44k, its timed-write queue
42k, its FIFO 21.8k, the muxes that pick the issuing SM 15.3k), plus two SRAM macros. A trial
layout with two SMs started global placement at 62.9 % and failed detailed placement after clock
tree synthesis; the highest utilization ever routed and signed off here is 54.8 %.

With **1 SM** the chip lands at **47k standard cells and 2 SRAMs, about 16 mW**, signed off at
50 MHz in every corner. One SM still runs two protocols at once: the PAU keeps one on its own bit
clock while the program runs the other ([programs/bridge/](programs/bridge/)). The Tang Nano
20K FPGA build ([fpga/tang_nano_20k/tang_top.v](fpga/tang_nano_20k/tang_top.v)) also runs 1 SM,
at 27 MHz, matching the taped-out chip.

The instruction set ([sim/model/ISA.md](sim/model/ISA.md)), the Python reference model
([sim/model/chip.py](sim/model/chip.py)), and the RTL core
([src/ticksplitter.v](src/ticksplitter.v), parameter `N_SM`) all keep support for **1, 2, or 4
SMs**. When multiple SMs are built:

- all SMs share chip time `now`, so two SMs scheduling writes at the same `T` change their pins
  together to a tick;
- one write to `CTRL` starts or resets any set of SMs on the same clock;
- peer SMs (`0` and `1`, `2` and `3`) signal each other through peer IRQ flags;
- all SMs share the 16 pin latches under their `PIN_MASK`, with the highest-numbered SM winning
  if two target the same pin (including timed outputs and PAU TX).

## Why the timing is exact

Every instruction takes one clock, with no cache, no shared bus, and only known stalls. Unlike
a clock-grid PIO, a program does not have to match its instruction count to the wire's bit
rate: it computes the instant of each edge and hands it to the timed-write queue, or waits for
an input edge's measured instant.

As long as every timed write is issued at least 2 clocks before `T` (and every `in pins @t`
before `s(T) + 512`), the hardware places or captures it at the exact instant regardless of how
many instructions ran in between. One issued later still happens, at the next clock edge, and
sets the sticky `late` flag (SM status 11, host `STATUS[6]`). Every program test fails if it is
set ([test/shared/bench.py](test/shared/bench.py)), and most programs state in their header the
shortest bit they keep up with.

The drawings on this page are generated by [docs/diagrams.py](docs/diagrams.py).
