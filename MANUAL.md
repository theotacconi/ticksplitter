# Writing programs for Ticksplitter

This page teaches you to write Ticksplitter programs: what the machine looks like from a program,
how we think about time, and three real programs read line by line. You don't need to know how the
chip is built ([ARCHITECTURE.md](ARCHITECTURE.md) tells that story), and you don't need to learn
the encodings: the assembler does that. When you want every instruction and its exact syntax, the
[instruction reference](docs/reference.md) has them all on one page. The last word is the
specification, [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md),
which the Python model runs and the chip matches clock for clock.

## The machine

A program runs on the **state machine** (SM), a tiny processor with room for 256 instructions. It
runs one instruction every clock. There is no cache, no shared bus and no interrupt: an instruction
takes exactly one clock, or it **stalls**, waiting for something you can see in the program (a byte
from the host, an instant that hasn't come yet, a full queue).

What a program works with:

| | What it is |
|---|---|
| `X`, `Y` | two 16-bit registers: counters, durations, values |
| `OSR` | the output shift register: a word from the host, then its bits go out one by one |
| `ISR` | the input shift register: bits come in, then the word goes to the host |
| `now` | the chip's time, in ticks; it only reads |
| `T` | the **cursor**: an instant, in ticks, that the next timed action refers to |
| `E` | the instant of the last input edge the program took |
| pins | 16 positions; on the Tiny Tapeout chip 14 are usable |

Around the SM there are two FIFOs to the host (TX brings words in, RX takes them out, 133 words
each), two **timed outputs** that let a pin change at any tick, two **timed inputs** that stamp
every edge on a pin with its instant, and the **PAU**, an optional helper for line codes, bit
stuffing and CRCs.

The host, a microcontroller on the other side of an SPI bus, loads the program and its settings,
starts the SM, and moves data through the FIFOs.

## Time

A **tick** is 1/256 of a clock: 78 ps at 50 MHz. Every time in a program is a number of ticks.

To fit long times in 16-bit registers, durations count in **units** of 2^U ticks; you pick `U` with
the `.unit` directive. With `.unit 0` a unit is a tick and 16 bits reach 5 µs; with `.unit 7` a
unit is 128 ticks (10 ns at 50 MHz) and 16 bits reach 0.6 ms. Pick the smallest unit your longest
time fits in.

A program doesn't wait a number of clocks. It moves the cursor along the timeline and hangs
actions on it:

```asm
    time now + 64           ; T = now + 64 units
    set pins, 1 @t          ; the pin goes high exactly at T
    time + 100              ; T moves 100 units on
    set pins, 0 @t          ; and the pin goes low there: a pulse of 100 units
```

`time` moves `T`: forward, back, relative to `now`, or relative to the last input edge.
`@t` on a pin write means "not now: at `T`". The write waits in a 4-entry queue and reaches the pin
at its instant, while the program goes on with the next one.

### The one rule

A timed write is **on time** when it is issued at least **2 clocks** (512 ticks) before its
instant. Then it lands exactly on its tick. A write that comes later still happens, at the next
clock edge, and sets the sticky **`late`** flag, which the program and the host can read.

So the question to ask of a program is not "how many clocks does this loop take?" but "does every
write leave at least 2 clocks early?". A UART loop of 3 instructions, for a bit of 434 clocks, has
all the room in the world. Every test of every program in this repository fails if `late` goes up.

### Input edges

A timed input watches one pin and turns each edge into an **event**: its instant, to a tick, and
the level the pin went to. `wait event a` takes the oldest event of channel A, puts its instant in
`E` and its level in the condition `event_level`. From there, `time event + d` puts `T` relative to
the edge, and `time x` measures the distance from `T` to `E` into `X`.

Two things to remember: an event reaches the program 1.5 to 2.5 clocks after the edge (the delay
lines have to be read), and a timed input sees at most one edge every half clock, so a pulse
shorter than 10 ns at 50 MHz is invisible to it.

## A first program

A program is a text file, one instruction a line. A comment starts with `;`, a label ends with
`:`, and the lines starting with a dot are **directives**: settings the host writes together with
the program.

```asm
.program blink              ; a name (optional)
.set_pins 0 1               ; set writes pin 0, 1 pin wide
.unit 7                     ; a unit is 128 ticks
.x 10us                     ; X starts at 10 us, in units

    set pindirs, 1          ; pin 0 is an output
    time now + 6            ; T 6 units (3 clocks) ahead
loop:
    set pins, 1 @t
    time + x
    set pins, 0 @t
    time + x
    jmp loop
```

Numbers can be decimal, `0x` hex or `0b` binary. A time can carry its unit (`ticks`, `ns`, `us`,
`ms`...): the assembler converts it with the clock of `.clock`, 50 MHz unless you say otherwise.
`.wrap_target` and `.wrap` mark a loop the SM goes round with no `jmp` and no extra clock. The
full list of directives is in the [reference](docs/reference.md#directives).

## Sending: a UART transmitter

[programs/uart/uart_tx.asm](programs/uart/uart_tx.asm), 115200 baud from 50 MHz. A bit is 434.03
clocks, a number no clock counter can hit. Here it's 55556 units of 2 ticks: 111112 ticks, 8 ppm
from exact.

```asm
.unit 1
.x 55556                 ; the bit time: 111112 ticks = 434.03125 clocks
.set_pins 0 1            ; TX
.out_pins 0
.timed_out 0             ; timed output 0 drives pin 0

    set pins, 1                     ; the line idles high
    set pindirs, 1
.wrap_target
    pull block                      ; wait for a byte from the host
    time at least now + 768ticks    ; after idle: 3 clocks ahead; back to back: keep T
    set pins, 0 @t                  ; start bit, at T
    set y, 7                        ; 8 data bits to go
bit:
    time + x                        ; T moves one bit on
    out pins, 1 @t                  ; next bit to the pin, at T
    jmp y--, bit
    time + x
    set pins, 1 @t                  ; stop bit
    time + x                        ; the earliest start of the next byte
.wrap
```

- `time at least now + 768ticks` is the one subtle line. After an idle line `T` is in the past, so
  it jumps 3 clocks ahead: enough for the next write to be on time. When bytes come back to back,
  `T` is still ahead (at the end of the last stop bit), so it stays there and the next start bit
  follows exactly, with no gap and no drift.
- The loop runs in 3 clocks and a bit lasts 434: it runs ahead until the queue is full, then `out`
  waits for a slot. Nothing waits on a clock count.
- Pin 0 has a timed output, so every edge lands on its tick. On a pin without one, a timed write
  lands on the first clock edge at or after its instant: never early, at most a clock late.

[How a program runs](https://theotacconi.github.io/ticksplitter/uart_tx_run.html) shows it sending a
byte clock by clock, with the bit cut to 6.4 clocks so that a byte fits: which instruction runs in
each clock and which waits, and every queued write from the clock it enters the queue to the tick
it reaches the pin.

## Receiving: a UART receiver

[programs/uart/uart_rx.asm](programs/uart/uart_rx.asm). A classic receiver looks at the line 16
times a bit to find the start bit. This one takes the start bit's edge with its exact instant, and
samples every bit at its centre from there.

```asm
.unit 1
.x 55556                 ; the bit time
.y 27778                 ; half a bit
.in_pins 3               ; RX
.tick_a 3                ; channel A watches pin 3
.push_thresh 8

    wait 1 in_base 0                ; an idle (high) line first
    flush a
.wrap_target
start:
    wait event a                    ; the next edge on the line
    jmp event_level, start          ; a rising edge: not a start bit
    time event + y                  ; T = the start bit's middle
    time + 256ticks                 ; one clock more, for the pin to reach the SM
    wait until t
    jmp in_base 0, false_start      ; high again at its middle: a glitch, not a start bit
    time - 256ticks
bit:
    time + x                        ; the next bit's middle
    in pins, 1 @t                   ; sample it there
    flush a                         ; drop the data edges: we only sample
    jmp !isr_full, bit              ; until 8 bits are in
    time + x                        ; the stop bit's middle
    time + 256ticks                 ; one clock more, for the pin to reach the SM
    wait until t
    jmp in_base 0, good             ; is the stop bit high?
    mov isr, null                   ; no: a framing error, drop the byte
    irq 0                           ; and tell the host
    wait 1 in_base 0
    flush a
    jmp start
good:
    push noblock
.wrap
false_start:
    flush a
    jmp start
```

- `time event + y` anchors the whole frame to the start bit's edge, to a tick: the samples land in
  the middle of the bits even if the sender is 3 % off.
- `in pins, 1 @t` samples the pin as it was at `T`. The value reaches the SM 2 clocks later
  (every input passes a 2-flip-flop synchronizer); the instruction waits for it, the program
  doesn't need to care.
- Conditions are written by name (`event_level`, `!isr_full`, `in_base 0`) and the assembler finds
  them a slot.

A receiver can also skip sampling and read the bits from the edges alone: the time between two
edges, divided by the bit time, is how many equal bits lie between them.

![A UART byte read from the instants of its edges](docs/figures/timestamps_rx.svg)

## Measuring: the delay between two pins

[programs/skew/skew.asm](programs/skew/skew.asm) feeds one edge to two pins, one of them through a
cable, and reports the delay of every edge, in ticks.

```asm
.unit 0                  ; a unit is a tick
.tick_a 5
.tick_b 4
.shift_in left
.push_thresh 16

    time now + 511          ; 4 clocks: let edges from before the start arrive
    time + 511
    wait until t
    flush a                 ; and drop them
    flush b
.wrap_target
    wait event a            ; an edge on A: its instant in E
    time event + 0          ; T = E_A
    time - 255              ; minus the lead B may have
    wait event b            ; the same edge on B
    set y, 0
    jmp !event_level, push  ; B went low
    set y, 1                ; B went high
push:
    time x                  ; X = E_B - T, in ticks
    in y, 1
    in x, 15 auto           ; level and delay: one word to the host
.wrap
```

`time x` is the measuring instruction: `X = E - T`, in units. A clocked chip could only say 20 or
40 ns, depending on where the edge fell; the instants say 270 ticks every time, and thousands of
edges average to a fraction of a tick.

![One edge to two pins, one through a cable: counting clocks gives 20 or 40 ns, the instants give 270 ticks](docs/figures/cable_skew.svg)

## The instructions

There are eight. Each one is a single 16-bit word.

| Instruction | What it does | Common forms |
|---|---|---|
| `jmp` | jump to any of the 256 addresses, always or on a condition | `jmp loop`, `jmp y--, bit`, `jmp !isr_full, bit` |
| `time` | move `T`, or measure from `T` | `time + x`, `time now + 6`, `time event + y`, `time at least now + 768ticks`, `time x` |
| `in` | shift bits into the `ISR` from pins or registers | `in pins, 1 @t`, `in x, 15 auto` |
| `out` | shift bits out of the `OSR` to pins or registers | `out pins, 1 @t`, `out x, 8` |
| ALU | `mov`, `rev`, `and`, `or`, `xor`, `xnor`, `add`, `sub` between registers and pins | `mov isr, null`, `add x, y` |
| `wait` | stall until `T`, an input edge or a condition | `wait until t`, `wait event a`, `wait 1 in_base 0` |
| control | `push`, `pull`, `irq`, `flush`, PAU actions | `pull block`, `push noblock`, `irq 0`, `flush a` |
| `set` | write a constant 0..255 to pins, directions, `X`, `Y` or the PAU | `set pins, 0 @t`, `set y, 7` |

`@t+` is a variant of `@t`: after the action, `T` moves on by a fixed step `S` (set with
`time step d`), so one instruction places an edge and gets ready for the next one. `auto` on `in`
and `out` pushes or pulls a whole word by itself when the shift register is full or empty.

**Conditions.** `jmp` and `wait` test one of four programmable conditions: a pin, an IRQ flag, a
bit of `X` or `Y`, or a status bit like `x_zero`, `isr_full`, `event_level`, `late`, `passed` (has
`T` come?), or one of the PAU. Write them by name; `!` in front inverts them.

**Pins.** `in`, `out` and `set` work on groups of consecutive pins starting from their base
(`.in_pins`, `.out_pins`, `.set_pins`). Open-drain pins (`.open_drain`) only pull low or let go,
for buses with a pull-up like I2C and 1-Wire. Every input reaches the SM through a 2-flip-flop
synchronizer, so `in`, the ALU and conditions see the pins as they were 2 clocks before; timed
inputs read the pin before it, so an edge's instant has no such delay. A timed output changes at
most once a clock.

## The PAU

The PAU is a serial transmitter and receiver that sits between `out pins` / `in pins` and the
pins when you turn it on. The program feeds it bits and frames the packets; the PAU keeps every bit
on time and does what a program can't do fast enough. Each part is a setting, so a protocol is a
handful of choices:

| Part | Choices | Directive |
|---|---|---|
| bit time | its own, in ticks; or a clock on channel B (SPI) | `.pau baud=<bits/s>`, `.pau ext cpol=0 cpha=0` |
| line code | `nrz`, `nrzi`, `manchester`, `bmc`, `fm0`, `diff_manchester`, `miller` | `.pau code=<name>` |
| second pin | none, the complement, or the bit clock | `.pau pin2=complement` |
| bit stuffing | a bit after `n` ones, or `n` equal bits | `.pau stuff=<n>` |
| CRC | 1 to 32 bits, any polynomial | `.crc width=<w> poly=<p>` |
| bus | push-pull, or open drain with a monitor that reads back each bit (CAN, LIN, 1-Wire) | `.open_drain` |

The program turns the parts on with `set pau_ctl, tx | crc @t` (with `@t`, the first bit starts
exactly at `T`) and moves bits with `out pins` and `in pins`. USB low speed, for example, is
`.pau code=nrzi pin2=complement stuff=6`, a CRC-16, and a few dozen instructions for the packets.
The details are in [ISA.md](sim/model/ISA.md), section 4.

## Running and debugging

The quickest way is the browser: [theotacconi.github.io/ticksplitter](https://theotacconi.github.io/ticksplitter/).
Write or open a program, give it its inputs, press **Run** and step through the timeline; the
**Pipeline** button shows every instruction in every clock.

From your own editor, one command makes the same page:

```
python3 scripts/timeline.py blink.asm --tx 0x55 --edges "2048 3 0; 113160 3 1" --html blink.html
```

`--tx` gives the words the host sends, `--edges` the edges played on input pins (`instant pin
level`, instants in ticks; `--edges @file` reads them one per line).

In Python, on the model:

```python
from asm import assemble                     # sim/model/
program = assemble(open("blink.asm").read())
print(program.config())                      # the registers the host writes
```

`sim/model/host.py` loads a program into the model or, through `board/`, into a real chip, and
[README.md](README.md) has a complete example with the test bench.

## The rules, in one table

| Rule | Value |
|---|---|
| One instruction | 1 clock, unless it stalls; a taken `jmp` or a wrap costs nothing extra |
| A timed write is on time | issued at least 2 clocks before `T` |
| Timed-write queue | 4 entries; a timed write on a full queue stalls |
| An untimed pin write | waits for the queue to empty, then applies at the next clock edge |
| A timed write on a timed output | lands at `T`, to the tick |
| A timed write on any other pin | lands on the first clock edge at or after `T` |
| An input edge reaches the program | 1.5 to 2.5 clocks after it happened |
| Event queue | 4 edges a channel; one more is lost and sets `overrun` |
| Shortest pulse a timed input sees | half a clock |
| Pins seen by `in`, the ALU, conditions | as they were 2 clocks before |
| Longest wait on one `T` | 2^31 ticks, 167.8 ms at 50 MHz; longer waits are loops |

The same rules with every detail, and every instruction's encoding, are in the
[reference](docs/reference.md).
