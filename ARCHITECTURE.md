# How Ticksplitter works

Ticksplitter changes a pin, or tells when a pin changed, in steps of 78 ps: 256 times finer than
the clock that runs it. That sounds impossible for a digital chip, where everything happens on
clock edges. It isn't, and on this page we build the whole thing step by step, from a single gate
to the whole chip. No chip design background needed.

How to program it is in [MANUAL.md](MANUAL.md); the exact rules are in
[sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md).

## Everything happens on a clock edge

A digital chip is made of two kinds of things: **logic gates**, which compute, and
**flip-flops**, one-bit memories that copy their input only when the **clock** rises. Our clock
runs at 50 MHz, so it rises every 20 ns. Between two edges the gates compute; on the edge the
flip-flops store the results, all together. That's what makes digital chips reliable, and it is
also the problem: a pin is driven by a flip-flop, so **a pin can only change on a clock edge**, and
an input is only looked at on a clock edge.

For many protocols a 20 ns grid hurts. 115200 baud from 50 MHz is 434.03 clocks a bit, so a pin on
the grid either drifts (434 clocks a bit) or jitters (434 and 435 in turn). 10BASE-T Ethernet
changes its line every 50 ns, two and a half clocks: the grid can't even draw it. And a pulse can
only be measured in whole clocks.

## A tiny processor for pins

The Raspberry Pi's RP2040 made a good idea popular: the **PIO**, a tiny processor that only runs
short programs moving bits between pins and memory, one instruction per clock, with timing exact
to the clock. But "exact to the clock" is also its limit: everything we just saw applies to it.

Ticksplitter keeps the tiny processor and changes the **unit of time**. Programs don't count
clocks; they say *when*, in **ticks** of 1/256 of a clock.

## The whole chip

![Ticksplitter architecture](docs/architecture.svg)

- **The host**, your microcontroller, talks to the chip over SPI (4 wires): it loads a program,
  starts it, and sends and receives data. The chip has an interrupt line to call it.
- **The state machine** runs the program, one instruction every clock.
- **Two FIFOs** (first in, first out queues) of 133 words each way sit between the host and the
  state machine, so the host can send and read in bursts and go back to its own work.
- **The time front end** keeps the chip's time and turns instants into edges on the outputs, and
  edges into instants on the inputs, with delay lines.
- **The PAU** is an optional helper for line codes, bit stuffing and CRCs.
- **The pins**: 14 usable, 2 timed outputs and 2 timed inputs on any of them.

Follow a byte: the host writes it over SPI into the TX FIFO; the program takes it (`pull`), puts a
start bit on the timeline, moves the cursor one bit at a time and hangs each bit on it; each bit
waits in a small queue and the time front end puts it on the pin at its tick. Receiving is the
mirror: each edge on an input pin comes with its instant, the program reads the bits and sends the
byte to the host through the RX FIFO.

## The state machine

The state machine (SM) is a small processor with a memory of 256 instructions. Every instruction
is 16 bits and takes one clock. There's no cache, no shared bus, no interrupt: an instruction
either runs in its clock or **stalls** for a reason you can read in the program, like an empty
FIFO or an instant that hasn't come. That's why a program's timing is predictable.

It has two 16-bit registers for counting, `X` and `Y`, and two shift registers: the **OSR**, which
holds the word being sent and hands out its bits, and the **ISR**, which collects the bits
received. There are eight instructions: `jmp`, `time`, `in`, `out`, an ALU (`mov`, `add`...),
`wait`, a few controls (`push`, `pull`, `irq`, `flush`) and `set`.

What's new is time:

- **`now`** counts the chip's time in ticks. It grows by 256 every clock.
- **`T`**, the **cursor**, holds an instant. `time + x` moves it; `@t` on a pin write says "not
  now, at `T`".
- A timed write doesn't happen when its instruction runs. It goes into a **queue** of four, with
  its instant, and the hardware takes it out at the right clock. The program only has to be early:
  at least 2 clocks before the instant.

![The UART transmitter on the model: the program runs ahead of the pin, its changes wait in the queue with their instants](docs/figures/cursor_program.svg)

The program races ahead, fills the queue in a few clocks, and stalls until the oldest change
reaches the pin. If it's ever too late, the change still happens, at the next clock edge, and a
`late` flag goes up.

On the input side every edge on a timed input becomes an **event**, its instant and its new level,
in a queue of four. `wait event` takes one and puts its instant in a register `E`; `time event + y`
puts the cursor relative to it, and `time x` measures the distance. A receiver can sample in the
middle of each bit, anchored to the real instant of the start bit, or skip sampling and just
measure:

![A UART byte read from the instants of its edges](docs/figures/timestamps_rx.svg)

Now the interesting part: how does a digital chip put an edge *between* two clock edges?

## Splitting the clock: the delay line

A logic gate isn't instant. When its input changes, its output follows a little later, because
the transistors inside need time to charge tiny capacitances. The simplest gate is a **buffer**:
its output is just its input, slightly delayed. On our process a buffer delays a signal by about
68 ps (in 68 ps light travels 2 cm).

Put buffers in a row, each feeding the next, and take a wire from the output of each one (a
**tap**). An edge entering on the left reaches tap *k* after *k* buffer delays. It's a stadium
wave: each person stands up a moment after their neighbour. That's a **delay line**, and it's made
of ordinary digital gates: nothing analog, nothing special.

![A row of 512 buffers of 68 ps; one clock holds 294 of them, the rest are spare for faster chips](docs/figures/readme_line.svg)

We use it both ways.

## Placing an edge

To send, we split the wanted instant in two: **which clock edge** comes just before it, and **how
many ticks after** that edge it is. Because a clock is 256 ticks, the split is free: the lowest 8
bits of an instant are the ticks into the clock, and the bits above count the clocks.

A flip-flop launches the new level on that clock edge, as on any digital chip. But instead of going
straight to the pin, the level goes into a delay line of 512 buffers, and a **multiplexer** (a
switch that connects one of many inputs to its output) picks the tap that delays it by the right
amount. The pin hangs on the multiplexer's output.

![An instant of 144 ticks: the flip-flop launches at the clock edge, 144 ticks are tap 165, and the multiplexer connects it to the pin](docs/figures/readme_out.svg)

In the submitted layout, simulated with the delays of every routed wire, a placed edge lands within
0.19 ns of its instant on a typical chip.

## Measuring an edge

Receiving uses the same line, read the other way round. The input pin feeds the line, and every
tap feeds a **latch**: a memory cell that follows its input while open, and keeps the last value
when closed. On a clock edge all the latches close together. It's a photo of the whole line, taken
at a known instant.

If an edge entered the line shortly before the photo, the taps it already reached show the new
level, the others the old one. Count the taps it reached and you know how long before the photo it
arrived.

![An input edge runs down the buffers; the clock edge freezes the line with 206 buffers passed: the edge came 179 ticks before the clock](docs/figures/readme_in.svg)

A few details make it work in practice:

- **Two photos a clock.** Each line has two sets of latches, one closing on the rising clock edge
  and one on the falling edge. Each photo covers half a clock, so the line needs only 226 buffers.
- **One edge per photo.** Two edges in the same half clock show only the newest: a pulse shorter
  than 10 ns is invisible to a timed input.
- **Majority of three.** A latch closing exactly while its input changes can end up undecided, so
  each tap is read as the majority of three neighbouring latches.

Reading the photo and turning it into an instant takes time: an edge reaches the program 1.5 to 2.5
clocks after it happened. For a protocol that's nothing, and the instant itself is exact.

## Buffers are terrible rulers

There's a catch, and it's a big one. 68 ps is a *typical* buffer. The real delay depends on the
chip (transistors come out faster or slower from wafer to wafer), on the supply voltage, and on the
temperature. Chip designers check three corners: fast, typical and slow; for our buffers they are
46, 68 and 109 ps. Assume 68 on a chip running at 109 and every measurement is 60 % off.

The fix is to measure the buffers against something we do know: the clock, which comes from a
quartz crystal and is right to a few parts per million. So the chip has a third kind of line, the
**reference line**: the same as an input line, but fed by the clock itself. Every clock it takes a
photo of a clock edge that is exactly half a clock old, which tells how many taps fit in half a
clock. It averages that count over 256 clocks and keeps updating it.

![A line fed by the clock: frozen at the rising edge, the falling edge has gone 147 buffers in, so a clock holds 294 buffers](docs/figures/readme_ref.svg)

Now a measurement doesn't need to know how fast a buffer is. If an edge passed *m* taps and half a
clock is *R* taps, the edge came *m / R* of half a clock, *m / R* × 128 ticks, before the photo.
Both lines are the same buffers on the same piece of silicon at the same temperature: when they
slow down, both counts change together and the ratio stays right.

![On a fast, a typical and a slow chip a clock holds 400, 294 and 211 buffers, and the same edge passes 80, 59 and 42: 51 ticks on all three](docs/figures/readme_cal.svg)

The placers use the same count to know how many of their taps make a clock. Their taps are about
1.5 times faster than the input lines' (an input tap also drives two latches, a placer tap only the
next buffer), and a gain set by the host carries that ratio. That's why ticks are a fraction of a
clock and not picoseconds: a tick is always 1/256 of whatever clock the chip gets, and the lines
adapt.

## Fighting the tools

Delay lines in a digital chip fight the design tools at every step. The synthesis tool, which turns
code into gates, deletes chains of buffers because they "do nothing". The tool that builds the
clock distribution saw a line fed by the clock and helpfully built 226 clock trees on it. So every
buffer of the lines is written out one by one in the code, marked untouchable, and the timing
checks are told which paths are delays on purpose. The rest of the chip closes timing at 50 MHz in
every corner, down to 1.08 V and 125 °C.

## The PAU: line codes in hardware

Some parts of a protocol are too fast or too fiddly to do one bit at a time in a program: Manchester
encoding, bit stuffing, CRCs, recovering the clock from the data. The **PAU** (Protocol
Acceleration Unit) sits between the state machine and the pins and does them.

Each feature is a setting, not a protocol: a small table says what the line does for each bit
(that's how one block does NRZ, NRZI, Manchester, Miller...), plus a stuffing length and a CRC
polynomial. Its bit time is in ticks too, and when receiving it recovers the clock from the edges'
instants instead of from samples. That's what makes 10BASE-T Ethernet, with its edges every 2.5
clocks, work at 50 MHz.

## Pins

The chip has 14 usable pins: 8 that go both ways, 5 with an input and an output on separate pads,
and one output. Any of them can take one of the 2 timed outputs or the 2 timed inputs. Pins can be
open drain, for buses like I2C and 1-Wire, and each output can be inverted with a setting. Ordinary
inputs pass a 2-flip-flop synchronizer (so the logic always sees a clean 0 or 1, 2 clocks late);
timed inputs read the pad directly.

## Why one state machine

A PIO block usually has several state machines. Time isn't free: 32-bit instants, write queues and
event queues doubled the size of each one, and a second state machine doesn't fit the chip's area
(a trial layout with two failed placement). So the Tiny Tapeout chip has one. It still runs two
protocols at once: the PAU keeps one on its own bit clock while the program runs the other, as the
UART-to-SPI bridge in [programs/bridge/](programs/bridge/) does. The model and the Verilog keep support for two and four
state machines, sharing the same time.

## In numbers

| | |
|---|---|
| Unit of time | 1 tick = 1/256 of a clock = 78 ps at 50 MHz |
| Timed outputs | 2, each a flip-flop and 512 taps, on any pin |
| Timed inputs | 2, lines of 226 taps photographed twice a clock, on any pin |
| Calibration | 1 reference line, averaged over 256 clocks |
| Program | 256 instructions, 1 per clock |
| FIFOs | 133 words each way (up to 253 one way) |
| Chip | IHP 130 nm, 1.72 x 0.71 mm, 47k standard cells and 2 SRAMs, about 16 mW |

The drawings on this page come from [docs/figures_readme.py](docs/figures_readme.py),
[docs/figures.py](docs/figures.py) and [docs/diagrams.py](docs/diagrams.py).
