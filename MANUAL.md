# Ticksplitter Programmer's Manual

This manual is for writing Ticksplitter programs by hand: what the machine looks like to a program, how time works, how to write and run a program, and every instruction with its encoding. You don't need to know how the chip is built; [ARCHITECTURE.md](ARCHITECTURE.md) tells that story.

The exact rules, down to what happens in every clock, are in the specification, [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md). The Python model in `sim/model/` *is* the specification you can run, and the Verilog matches it clock for clock. When this manual and the specification disagree, the specification wins (and this manual has a bug: please report it).

Every encoding in the tables below is checked against the assembler by `test/model/test_manual.py`.

**Contents**

1. [The machine](#1-the-machine)
2. [Time](#2-time)
3. [Writing a program](#3-writing-a-program)
4. [Three programs, step by step](#4-three-programs-step-by-step)
5. [Instruction formats](#5-instruction-formats)
6. [Instructions](#6-instructions)
7. [Conditions](#7-conditions)
8. [Pins](#8-pins)
9. [The PAU](#9-the-pau)
10. [Timing rules](#10-timing-rules)
11. [Opcode map](#11-opcode-map)

## 1. The machine

A program runs on a **state machine** (SM): a tiny processor that executes one 16-bit instruction per clock from its own memory of 256 instructions. There is no cache, no bus to share and no interrupt: an instruction takes one clock, or it **stalls** (waits) for a reason you can read in the program, like an empty FIFO or an instant that hasn't come yet.

The chip on Tiny Tapeout has one SM, and so has the FPGA build (the same top). The model, and the RTL core with `N_SM` changed in the top, can have 2 or 4; a few features (peer IRQ flags) only matter then.

What a program can see and change:

| State | Size | What it is |
|---|---|---|
| `PC` | 8 bits | the address of the next instruction, 0 to 255 |
| `X`, `Y` | 16 bits each | general purpose: counters, durations, values |
| `ISR` | 16 bits + count | the input shift register: bits shift in, then the word goes to the host |
| `OSR` | 16 bits + count | the output shift register: a word from the host, then bits shift out |
| `now` | 32 bits | the chip's time in ticks, read-only, shared by every SM |
| `T` | 32 bits | the **cursor**: the instant the next timed action refers to |
| `S` | 16 bits | the **step** `T` moves by after a `@t+` action |
| `E` | 32 bits | the instant of the last input edge the program took |
| `H` | 32 bits | the half-bit time of the PAU, in ticks |
| `COND0`..`COND3` | 8 bits each | four programmable conditions for `jmp` and `wait` |
| IRQ flags | 8 bits | flags the program raises for the host (and a peer SM) |
| pins | 16 positions | levels and directions, see [Pins](#8-pins) |

Around the SM:

- **Two FIFOs** to the host: **TX** (host to SM) and **RX** (SM to host), 133 words each by default. `pull` takes a word from TX into the `OSR`, `push` sends the `ISR` to RX.
- **Two timed outputs**: delay lines that let a pin change at any tick, not only on a clock edge.
- **Two timed inputs**, channels **A** and **B**: every edge on their pin becomes an **event** (its instant and its level) in a 4-deep queue.
- **The PAU** (Protocol Acceleration Unit): an optional serial transmitter and receiver between the shift registers and the pins, for line codes, bit stuffing and CRCs.

The host (a microcontroller, over SPI) loads the program and its configuration, starts and stops the SM, and moves data through the FIFOs.

## 2. Time

### Ticks and instants

A **tick** is 1/256 of a clock: 78.125 ps at 50 MHz. Every time in a program is in ticks, or in **units** of `2^U` ticks (below).

`now` counts ticks since reset. It grows by 256 every clock, so its low 8 bits are always 0, and wraps after 2^32 ticks (335.5 ms at 50 MHz). An **instant** is a 32-bit tick count, and two instants are compared on the circle: `a` is before `b` when `b - a`, as a signed 32-bit number, is positive. Any two instants less than 2^31 ticks apart (167.8 ms at 50 MHz) compare correctly; longer waits are loops.

### The unit

Durations in `X`, `Y`, the `OSR` and the `time` instruction's immediate are counts of **units**: a unit is `2^U` ticks, with `U` from 0 to 15 set by the host (the `.unit` directive). A 16-bit duration then reaches `65535 << U` ticks: 5.1 µs at `U = 0`, 168 ms at `U = 15`. Pick the smallest `U` your longest duration fits in.

### The cursor `T`

A program doesn't wait a number of clocks; it moves a cursor along the timeline and attaches actions to it:

```asm
    time now + 64           ; T = now + 64 units
    set pins, 1 @t          ; the pin goes high exactly at T
    time + 100              ; T moves 100 units on
    set pins, 0 @t          ; and the pin goes low there: a pulse of 100 units
```

`time` moves `T` (relative to itself, to `now` or to the last event `E`). `@t` on a pin write or a sample makes it happen at `T` instead of now. `@t+` does the same, then moves `T` on by the step `S`, so one instruction can place one edge of a steady stream.

### On time, and late

The SM issues a timed write *before* its instant, and the chip holds it in a 4-entry queue until then. A timed write is **on time** when it issues at least 2 clocks before `T`. A write that comes later still happens, as soon as possible (the next clock edge), and sets the sticky **`late`** flag, which the program and the host can read. The program tests treat `late` as a failure: if your program never sets it, every edge fell exactly where you put it.

So the question to ask of a loop is not "how many clocks does it take?" but "does it issue each action at least 2 clocks ahead?". A UART bit loop of 3 instructions against a bit of 434 clocks has plenty of room.

`passed` is the SM's answer to "has `T` come?": it is set when `now` reaches `T` and cleared whenever `T` is written. It is sticky, so a `T` left behind for longer than 167.8 ms still reads as past.

### Input edges

A timed input watches one pin and turns every edge into an event: the edge's instant, to a tick, and the level the pin went to. Events reach the program 1.5 to 2.5 clocks after the edge (the delay lines have to be read and converted). `wait event a` takes the oldest event of channel A, puts its instant in `E` and its level in the condition `event_level`. From there `time event + d` puts `T` relative to the edge, and `time x` measures from `T` to `E`.

A timed input sees at most one edge per half clock: a pulse shorter than half a clock (10 ns at 50 MHz) is invisible to it.

The chip converts a delay line's reading to ticks assuming its taps are equal. Real taps are not, so an instant can be off by a few taps depending on where in the clock the edge fell. With `TICK_CFG[0] = 1` (raw mode, a host register) `E` holds the line's raw code `{bank, k}` instead, and the host can do the conversion with a table of its own: `board/density.py` builds one from how often each code comes up over edges at every phase (the code density test) and applies it.

## 3. Writing a program

### Source

A program is a text file, usually `.asm`. One instruction per line; a comment starts with `;`, `//` or `#`; a label is a name followed by `:`.

```asm
.program blink              ; a name (optional)
.set_pins 0 1               ; SET writes pin 0, 1 pin wide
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

Numbers are decimal, `0x` hexadecimal or `0b` binary. A **duration** is a number with a unit: `ticks`, `ps`, `ns`, `us`, `ms` or `s`. The assembler converts it to units with the clock of `.clock` (50 MHz unless you set it) and `.unit`, rounding to the nearest unit, and stops with an error when it doesn't fit.

### Directives

Directives set the SM's configuration, which the host writes with the program. A field you don't set keeps its reset value ([HOST.md](sim/model/HOST.md)).

| Directive | Sets |
|---|---|
| `.program <name>` | the program's name |
| `.clock <f>[Hz\|kHz\|MHz]` | the system clock the durations are converted with (50 MHz) |
| `.unit <0..15 \| duration>` | `U`: a unit is `2^U` ticks (0) |
| `.x <v>`, `.y <v>` | `X` and `Y` after reset (numbers or durations) |
| `.start <label>` | where the program starts (address 0) |
| `.wrap_target`, `.wrap` | the loop the program wraps around without a `jmp` (below) |
| `.set_pins <pin> [<count>]` | the first pin `set` writes, and how many, 1..7 (0, 5) |
| `.out_pins <pin>`, `.in_pins <pin>` | the first pin `out` and `in` use (0) |
| `.pin_mask <pins>` | the pins this SM may change (all) |
| `.open_drain <pins>` | pins that never drive high, for I2C, 1-Wire, SWD |
| `.pin_inv <pins>` | pins whose output is inverted |
| `.tick_a <pin>`, `.tick_b <pin>` | the pins timed input channels A and B watch (off) |
| `.timed_out <pin> [, <pin>]` | the pins the two timed outputs drive (off) |
| `.shift_in left\|right`, `.shift_out left\|right` | the shift directions of the `ISR` and `OSR` (right) |
| `.push_thresh <1..16>`, `.pull_thresh <1..16>` | the autopush and autopull thresholds, in bits (16) |
| `.fifo_split <1..31>` | the TX FIFO's share of the FIFO memory, in 8 words (16: half each) |
| `.cond0` .. `.cond3 <condition>` | fixes a condition to a slot ([Conditions](#7-conditions)) |
| `.pau ...`, `.crc ...` | the PAU's line code, timing and CRC ([The PAU](#9-the-pau)) |
| `.word <value>` | a raw 16-bit instruction word |

**Wrap.** After the instruction at `.wrap`, the SM goes to `.wrap_target` with no `jmp` and no extra clock. Without the directives the program wraps from its last instruction to address 0.

### Running it

In Python, on the model ([README.md](README.md) has a complete example):

```python
from asm import assemble                     # sim/model/
program = assemble(open("blink.asm").read())
print(program.config())                      # the registers the host writes
```

`python3 sim/model/asm.py blink.asm` writes the 16-bit words to `blink.bin` and prints the conditions it chose. `sim/model/host.py` loads a program into the model or, through `board/`, into a real chip: `host.load(0, program)` stops the SM, writes the program and every register its directives set, and `host.start(0b01)` starts it.

`disassemble(word)` in `asm.py` turns a word back into text, handy when reading a dump.

To see a program run, clock by clock, write it in your editor and make its page:

```
python3 scripts/timeline.py blink.asm --tx 0x55 --edges "2048 3 0; 113160 3 1" --html blink.html
```

`--tx` gives the host's words to the TX FIFO, `--edges` the edges played on input pins (`instant
pin level`, in ticks; `--edges @file` reads them one per line). The page shows each instruction
with its stalls, `T`, the timed-write queue, the pins at their ticks and the words the program
pushes to the host, and exports the timeline as SVG. The same page, with an editor in front, is
at <https://theotacconi.github.io/ticksplitter/>.

## 4. Three programs, step by step

### Placing edges: a UART transmitter

[programs/uart/uart_tx.asm](programs/uart/uart_tx.asm), 115200 baud from 50 MHz. A bit is 434.03 clocks, which no clock counter can hit; here it is 55556 units of 2 ticks, 8 ppm from exact.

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

- `time at least now + 768ticks` is the one subtle line. After the line has been idle, `T` is in the past, so it moves `T` 3 clocks ahead: enough for the next write to be on time. When bytes come back to back, `T` (the end of the last stop bit) is still ahead, so it leaves `T` alone and the next start bit follows the stop bit exactly, with no gap and no drift.
- The bit loop takes 3 clocks and a bit lasts 434: the loop runs ahead until the 4-entry write queue is full, then `out` stalls until a write leaves the queue. Nothing waits on a clock count.
- Because pin 0 is a timed output, every edge lands on its tick. On a pin without one, it would land on the first clock edge at or after its instant: never early, at most a clock late.

The same program on the chip's model, with a bit shortened to 6.4 clocks so a frame fits: the program runs ahead, each `@t` write waits in the queue with its instant, and `out` stalls while the queue is full.

![uart_tx.asm on the model, clock by clock: the cursor, the queue and the pin](docs/figures/cursor_program.svg)

### Taking edges: a UART receiver

[programs/uart/uart_rx.asm](programs/uart/uart_rx.asm). Instead of sampling the line 16 times a bit to find the start bit, it takes the start bit's edge with its exact instant and samples every bit at its centre from there.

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

- `time event + y` anchors the whole frame to the start bit's edge, to a tick: the samples land at the bit centres even if the sender is 3 % off.
- `in pins, 1 @t` samples the pin as it was at `T`. Like every input, the pin reaches the SM through a 2-flip-flop synchronizer, so the sample is taken when it arrives, 2 clocks later; the program doesn't need to care.
- Conditions are written by name (`event_level`, `!isr_full`, `in_base 0`): the assembler finds them a slot.

### Measuring: the delay between two pins

[programs/skew/skew.asm](programs/skew/skew.asm) feeds one edge to two pins, one of them through a cable, and reports the delay, in ticks, of every edge.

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

`time x` is the measuring instruction: `X = (E - T) >> U`, clamped to 0..65535. With `U = 0` it's in ticks: one word per edge, and thousands of edges average to a fraction of a tick.

![One edge to two pins, one through a cable: counting clocks gives 20 or 40 ns, the instants give 270 ticks wherever the edge falls](docs/figures/cable_skew.svg)

## 5. Instruction formats

Every instruction is 16 bits. Bits 15..13 are the **opcode**; the rest depends on it. There is no delay field and no side-set: timing comes from `T`.

| 15–13 | Instruction | Does |
|---|---|---|
| `000` | `jmp` | jump, always or on a condition |
| `001` | `time` | move `T`, set `H` or `S`, measure |
| `010` | `in` | shift bits into the `ISR` |
| `011` | `out` | shift bits out of the `OSR` |
| `100` | ALU | `mov`, `rev`, `and`, `or`, `xor`, `xnor`, `add`, `sub` |
| `101` | `wait` | stall until `T`, an input edge or a condition |
| `110` | control | `irq`, `push`, `pull`, `flush`, PAU actions |
| `111` | `set` | write an 8-bit constant |

A field marked `0` must be 0. A reserved encoding (a reserved code, or a non-zero `0` field) executes as a `nop`: nothing changes and the program moves on.

### Operands

`in`, `out`, the ALU and `time` share one 3-bit operand code:

| Code | Name | `in` source | `out` destination | ALU source | ALU destination | `time` duration |
|---|---|---|---|---|---|---|
| `000` | `pins` | pins from `in_base`, or the PAU receiver | pins from `out_base`, or the PAU transmitter | all 16 pins | all 16 pin levels | reserved |
| `001` | `pindirs` | reserved (reads 0) | directions from `out_base` | all 16 directions | all 16 directions | reserved |
| `010` | `x` | `X` | `X` | `X` | `X` | `X` |
| `011` | `y` | `Y` | `Y` | `Y` | `Y` | `Y` |
| `100` | `isr` | `ISR` | `ISR` | `ISR` | `ISR` | reserved |
| `101` | `osr` | `OSR` | reserved (discarded) | `OSR` | `OSR` | `OSR` |
| `110` | `null` | zeros | discarded | 0 | discarded | 0 |
| `111` | special | `status` | `pc` (a computed jump) | `status` | `cond` | reserved |

`status` (read-only) is the SM status (bits 7..0) and the PAU status (bits 15..8), bit `i` being index `i` of the tables in [Conditions](#7-conditions).

## 6. Instructions

Each instruction below has its syntax, its encoding, what it does and how long it takes. "One clock" means it never stalls; any other case is spelled out.

### `jmp`: jump

```
jmp [<condition>,] <target>
```

| 15–13 | 12–10 | 9–8 | 7–0 |
|---|---|---|---|
| `000` | condition | `00` | target |

| Condition | Code | Jumps when |
|---|---|---|
| (none) | `000` | always |
| `x--` | `010` | `X != 0`; then `X = X - 1`, whether it jumps or not |
| `y--` | `011` | `Y != 0`; then `Y = Y - 1` |
| `cond0`..`cond3`, or a condition by name | `100`..`111` | the programmable condition is true |

The target is an address, 0 to 255: one instruction reaches the whole memory. The condition is read as it was at the start of the clock. One clock, taken or not.

| Example | Encoding |
|---|---|
| `jmp 5` | `0x0005` |
| `jmp x--, 12` | `0x080C` |
| `jmp y--, 0` | `0x0C00` |
| `jmp cond0, 40` | `0x1028` |
| `jmp cond3, 255` | `0x1CFF` |

`jmp x--` is the loop counter: with `X = n` the loop body runs `n + 1` times.

### `time`: move the cursor

```
time + d                    T = T + d                 (in units: d << U ticks)
time - d                    T = T - d
time now + d                T = now + d
time event + d              T = E + d
time at least now + d       if T has passed or now + d is after T: T = now + d
time half d                 H = d                     (the PAU's half-bit)
time step d                 S = d                     (the step of @t+)
time x [, now]              X = (E - T), or (now - T), in units, clamped to 0..65535
time y [, now]              Y = the same
```

`d` is a 9-bit immediate (0..511 units, or a duration the assembler converts) or a register: `x`, `y`, `osr` (read without shifting) or `null` (0).

With an immediate:

| 15–13 | 12–10 | 9 | 8–0 |
|---|---|---|---|
| `001` | op | `1` | `d` |

With a register:

| 15–13 | 12–10 | 9 | 8–3 | 2–0 |
|---|---|---|---|---|
| `001` | op | `0` | `000000` | register |

Measuring (`op = 110`): `ref` is `00` for `E`, `01` for `now`; `dest` is 0 for `X`, 1 for `Y`.

| 15–13 | 12–10 | 9 | 8–7 | 6–4 | 3 | 2–0 |
|---|---|---|---|---|---|---|
| `001` | `110` | `0` | ref | `000` | dest | `000` |

| op | Form | `passed` |
|---|---|---|
| `000` | `time + d` | cleared |
| `001` | `time - d` | cleared |
| `010` | `time now + d` | cleared |
| `011` | `time event + d` | cleared |
| `100` | `time at least now + d` | cleared if `T` changes |
| `101` | `time half d` | unchanged |
| `110` | `time x` / `time y` | unchanged |
| `111` | `time step d` | unchanged |

The measuring form computes `ref - T` as a signed 32-bit number: if `ref` is before `T` the result is 0, otherwise `(ref - T) >> U`, at most 65535. One clock.

`time at least now + d` is the start of every burst: after an idle line it moves `T` just far enough ahead, and back to back it keeps the stream's own timing.

| Example | Encoding |
|---|---|
| `time + 100` | `0x2264` |
| `time - 1` | `0x2601` |
| `time now + 511` | `0x2BFF` |
| `time event + 0` | `0x2E00` |
| `time at least now + 6` | `0x3206` |
| `time half 300` | `0x372C` |
| `time step 434` | `0x3FB2` |
| `time + x` | `0x2002` |
| `time now + y` | `0x2803` |
| `time event + osr` | `0x2C05` |
| `time x` | `0x3800` |
| `time y, now` | `0x3888` |

### `in`: shift into the `ISR`

```
in <source>, <count> [auto] [@t | @t+]
```

| 15–13 | 12 | 11 | 10–8 | 7–5 | 4 | 3–0 |
|---|---|---|---|---|---|---|
| `010` | `@t` | `+` | `000` | source | auto | count |

Shifts `count` bits (1..16; 16 is encoded 0) of the source into the `ISR`, in the direction of `.shift_in`, and adds them to the `ISR`'s count.

- `in pins` reads the pins from `in_base` upward. While the PAU receiver is on, it takes decoded bits from the PAU instead, and stalls until `count` of them are there.
- `@t` (only on `in pins`, PAU receiver off) samples the pins as they were at `T`. The sample reaches the SM 2 clocks after `T`'s clock edge (the synchronizer), so the instruction stalls until then; if it issues after that, it takes the pins as they are now and sets `late`. `@t+` then moves `T` on by `S`.
- `auto` (autopush): if the count reaches the push threshold, the `ISR` goes to the RX FIFO and the count restarts; on a full FIFO the instruction stalls until there is room.

| Example | Encoding |
|---|---|
| `in pins, 1` | `0x4001` |
| `in pins, 1 @t` | `0x5001` |
| `in pins, 8 @t+` | `0x5808` |
| `in x, 16` | `0x4040` |
| `in y, 1 auto` | `0x4071` |
| `in isr, 4` | `0x4084` |
| `in osr, 3` | `0x40A3` |
| `in null, 7` | `0x40C7` |

### `out`: shift out of the `OSR`

```
out <destination>, <count> [auto] [@t | @t+]
```

| 15–13 | 12 | 11 | 10–8 | 7–5 | 4 | 3–0 |
|---|---|---|---|---|---|---|
| `011` | `@t` | `+` | `000` | destination | auto | count |

Shifts `count` bits (1..16) out of the `OSR`, in the direction of `.shift_out`, into the destination.

- `out pins` writes the pins from `out_base` upward; `out pindirs`, their directions. While the PAU transmitter is on, `out pins` queues the bits for it instead, and stalls while its 16-bit queue has no room.
- `@t` (on `out pins` with the transmitter off, and on `out pindirs`) is a timed write at `T`; `@t+` then moves `T` on by `S`. See [Timing rules](#10-timing-rules) for the write queue.
- `out pc, n` jumps to the bits shifted out: a jump table.
- `auto` (autopull): if the `OSR` is empty (its count has reached the pull threshold) when the instruction issues, it stalls until the TX FIFO has a word, loads it and issues on the next clock. After shifting, it reloads the `OSR` in the same clock if a word is waiting, so a steady stream has no gaps.

| Example | Encoding |
|---|---|
| `out pins, 1` | `0x6001` |
| `out pins, 1 @t` | `0x7001` |
| `out pins, 2 @t+` | `0x7802` |
| `out pindirs, 4 @t` | `0x7024` |
| `out x, 8` | `0x6048` |
| `out y, 16 auto` | `0x6070` |
| `out isr, 5` | `0x6085` |
| `out null, 6` | `0x60C6` |
| `out pc, 8` | `0x60E8` |

### ALU: `mov`, `rev`, `and`, `or`, `xor`, `xnor`, `add`, `sub`

```
<op> <destination>, <source>
not <destination>             (xnor <destination>, null)
nop                           (mov null, null)
```

| 15–13 | 12–10 | 9–8 | 7–5 | 4–3 | 2–0 |
|---|---|---|---|---|---|
| `100` | op | `00` | destination | `00` | source |

| op | Name | Result |
|---|---|---|
| `000` | `mov` | source |
| `001` | `rev` | source with its 16 bits reversed |
| `010` | `and` | destination & source |
| `011` | `or` | destination \| source |
| `100` | `xor` | destination ^ source |
| `101` | `xnor` | ~(destination ^ source) |
| `110` | `add` | destination + source, 16 bits, no carry |
| `111` | `sub` | destination - source, 16 bits, no borrow |

Every value is 16 bits. `pins` and `pindirs` are all 16 pin positions, bit `i` for pin `i`, with no base. Writing the `ISR` leaves it empty (count 0), so `mov isr, x` then `push` sends `X`; writing the `OSR` leaves it full. Writing `cond` replaces a condition: bits 9..8 of the value are the slot and bits 7..0 the condition ([Conditions](#7-conditions)), from the next clock.

One clock, except a write to `pins` or `pindirs`: it waits for the timed-write queue to empty, then applies at the next clock edge.

| Example | Encoding |
|---|---|
| `mov x, osr` | `0x8045` |
| `mov isr, null` | `0x8086` |
| `mov pins, x` | `0x8002` |
| `mov pindirs, y` | `0x8023` |
| `mov cond, osr` | `0x80E5` |
| `mov x, status` | `0x8047` |
| `rev isr, x` | `0x8482` |
| `and y, x` | `0x8862` |
| `or osr, x` | `0x8CA2` |
| `xor pins, y` | `0x9003` |
| `not x` | `0x9446` |
| `add x, y` | `0x9843` |
| `sub y, x` | `0x9C62` |
| `nop` | `0x80C6` |

### `wait`: stall

```
wait until t
wait event a | b | any [until t | after t]
wait 0 | 1 <condition> [until t]
```

| 15–13 | 12 | 11–10 | 9–8 | 7 | 6–2 | 1–0 |
|---|---|---|---|---|---|---|
| `101` | `0` | `00` (until `T`) | `00` | `0` | `00000` | `00` |
| `101` | until | `01` (event) | channel | after | `00000` | `00` |
| `101` | until | `10` (condition) | `00` | polarity | `00000` | slot |

- **`wait until t`** stalls until `T` has passed.
- **`wait event`** takes the oldest edge of channel A (`00`), B (`01`) or either (`10`, the earlier one, A on a tie): `E` becomes its instant, the condition `event_level` its level and `event_b` its channel. It stalls while there is none.
  - `until t` gives up when `T` passes: the wait ends without an edge and sets the `timeout` condition, which it cleared when it started. An edge and `T` in the same clock: the edge wins.
  - `after t` first drops the queued edges at or before `T` (one clock each), then takes the next one.
- **`wait 0|1 <condition>`** stalls until the condition equals the polarity; `until t` gives up as above.

While the PAU uses a channel (its receiver or its bus monitor on A, an external bit clock on B), that channel's edges go to the PAU and `wait event` doesn't see them.

| Example | Encoding |
|---|---|
| `wait until t` | `0xA000` |
| `wait event a` | `0xA400` |
| `wait event b until t` | `0xB500` |
| `wait event any after t` | `0xA680` |
| `wait 1 cond2` | `0xA882` |
| `wait 0 cond1 until t` | `0xB801` |

### Control: `irq`, `push`, `pull`, `flush`, PAU actions

| 15–13 | 12–8 | 7–6 | 5–0 |
|---|---|---|---|
| `110` | `00000` | type | arguments |

| Type | Instruction | Arguments, bits 5–0 |
|---|---|---|
| `00` | `irq` | clear (5), wait (4), peer (3), flag (2–0) |
| `01` | `push`, `pull` | pull (5), block (4), if (3), `000` |
| `10` | `flush` | `000`, events B (2), events A (1), timed writes (0) |
| `11` | PAU action | action (5–4), count (3–0) |

**`irq [clear] [wait] [peer] <flag>`** sets flag 0..7 (or clears it). With `wait` it then stalls until someone (the host, or the peer SM) clears it. `peer` names the peer SM's flags. The host reads and clears them (its `IRQ` register), and its `HOST_IRQ` line rises while a flag its `IRQ_MASK` selects is set.

**`push [noblock] [iffull]`** sends the `ISR` to the RX FIFO and empties it. Blocking (the default), it stalls on a full FIFO; `noblock` drops the word instead. `iffull` pushes only when the count has reached the push threshold.

**`pull [noblock] [ifempty]`** loads the `OSR` from the TX FIFO. Blocking, it stalls on an empty FIFO; `noblock` copies `X` into the `OSR` instead. `ifempty` pulls only when the count has reached the pull threshold.

**`flush writes | a | b`** drops everything queued: the timed writes, the events of channel A, of channel B, any mix. A write already launched at the last clock edge still happens. One clock.

**`pau <action>`**: `crc_reset` (`00`), `crc_append` (`01`), `tx_abort` (`10`), `crc_feed <n>` (`11`, `n` 1..16). See [The PAU](#9-the-pau).

| Example | Encoding |
|---|---|
| `irq 3` | `0xC003` |
| `irq clear 3` | `0xC023` |
| `irq wait 0` | `0xC010` |
| `irq peer 7` | `0xC00F` |
| `push` | `0xC050` |
| `push noblock` | `0xC040` |
| `push iffull` | `0xC058` |
| `pull` | `0xC070` |
| `pull noblock` | `0xC060` |
| `pull ifempty block` | `0xC078` |
| `flush writes` | `0xC081` |
| `flush a` | `0xC082` |
| `flush a, b` | `0xC086` |
| `flush writes, a, b` | `0xC087` |
| `pau crc_reset` | `0xC0C0` |
| `pau crc_append` | `0xC0D0` |
| `pau tx_abort` | `0xC0E0` |
| `pau crc_feed 8` | `0xC0F8` |
| `pau crc_feed 16` | `0xC0F0` |

### `set`: write a constant

```
set <destination>, <value> [@t | @t+]
```

| 15–13 | 12 | 11 | 10–8 | 7–0 |
|---|---|---|---|---|
| `111` | `@t` | `+` | destination | value |

| Code | Destination | Effect | `@t` |
|---|---|---|---|
| `000` | `pins` | the `set_count` pins from `set_base` take the value's low bits | yes |
| `001` | `pindirs` | their directions, the same way | yes |
| `010` | `x` | `X = value`, 0 to 255 | no |
| `011` | `y` | `Y = value` | no |
| `100` | `pau_ctl` | turns the PAU's parts on and off: `tx`, `rx`, `stuff`, `crc`, `monitor` | yes |

With `@t` the write happens at `T`; `@t+` then moves `T` on by `S`. `set pau_ctl, tx @t` starts the transmitter's first bit exactly at `T`. Write timing as for `out`.

| Example | Encoding |
|---|---|
| `set pins, 0` | `0xE000` |
| `set pins, 1 @t` | `0xF001` |
| `set pins, 3 @t+` | `0xF803` |
| `set pindirs, 1` | `0xE101` |
| `set x, 7` | `0xE207` |
| `set y, 255` | `0xE3FF` |
| `set pau_ctl, tx \| crc @t` | `0xF409` |
| `set pau_ctl, 0` | `0xE400` |

## 7. Conditions

`jmp` and `wait` test one of four programmable conditions, `COND0` to `COND3`. Each is one byte:

| 7 | 6–4 | 3–0 |
|---|---|---|
| invert | source | index |

| Source | Name in the assembler | Index |
|---|---|---|
| `000` | `gpio <n>` or `pin <n>` | pin 0..15 |
| `001` | `in_base <n>` | pin `in_base + n` (wrapping at 16) |
| `010` | `irq <n>` | the SM's IRQ flag 0..7 |
| `011` | `peer <n>` | the peer SM's IRQ flag 0..7 |
| `100` | `x <n>` | bit `n` of `X` |
| `101` | `y <n>` | bit `n` of `Y` |
| `110` | `status <name>` or the bare name | SM status, below |
| `111` | `pau <name>` | PAU status, below |

`!` in front inverts a condition: `jmp !isr_full, bit`.

| Index | SM status | Name | PAU status | Name |
|---|---|---|---|---|
| 0 | `X == 0` | `x_zero` | transmitter idle | `tx_idle` |
| 1 | `Y == 0` | `y_zero` | receiver idle: no edge for 2 bits | `rx_idle` |
| 2 | `X == Y` | `x_eq_y` | transmitter queue empty | `tx_ready` |
| 3 | the last `wait ... until t` timed out | `timeout` | receiver has bits | `rx_ready` |
| 4 | `OSR` empty (count at the pull threshold) | `osr_empty` | CRC correct | `crc_ok` |
| 5 | `ISR` full (count at the push threshold) | `isr_full` | - | |
| 6 | TX FIFO empty | `tx_empty` | stuffing error (sticky) | `stuff_err` |
| 7 | RX FIFO full | `rx_full` | receiver overrun (sticky) | `overrun` |
| 8 | a pin changed since the last clock | `pin_changed` | line `in_base + 1`, `in_base` = 0, 0 | `line_00` |
| 9 | level of the last event | `event_level` | line = 0, 1 | `line_01` |
| 10 | channel of the last event (1: B) | `event_b` | line = 1, 0 | `line_10` |
| 11 | `late` (sticky) | `late` | line = 1, 1 | `line_11` |
| 12 | an input edge was lost (sticky) | `overrun` | monitored bit read back wrong (sticky) | `bit_err` |
| 13 | `T` has passed | `passed` | - | |

A few short names come from the RP2040's PIO: `!x` is `X == 0`, `!y` is `Y == 0`, `x==y`, `x!=y`, `!osre` is "OSR not empty".

**Slots.** You rarely pick a slot: write the condition by name and the assembler puts it in a free slot (the same condition twice shares one, and an inverted use of a condition already in a slot flips the `wait` polarity instead of taking another). `.cond0 <condition>` fixes a slot yourself, for a program that rewrites it at run time with `mov cond, ...`. The host writes the slots with the program; after a reset the SM starts from them.

## 8. Pins

The instruction set has 16 pin positions, 0 to 15. On the Tiny Tapeout chip, pins 0 to 7 are bidirectional, pin 10 is an output, pins 11 to 15 have an input and an output on separate pads, and pins 8 and 9 belong to the host interface ([docs/info.md](docs/info.md)).

- `in`, `out` and `set` work on groups of consecutive pins from their base (`.in_pins`, `.out_pins`, `.set_pins`) and stop at pin 15. The ALU works on all 16 at once.
- A pin's **direction** says whether the SM drives it. **Open drain** pins (`.open_drain`) only pull low or let go, for buses with pull-up resistors; set the direction to 1 and write 0 to pull, 1 to release.
- Every input passes a 2-flip-flop synchronizer: `in pins`, the ALU and conditions see the pins as they were 2 clocks before. Timed inputs read the pin before the synchronizer, so they don't add this delay to an edge's instant.
- **Timed outputs** (`.timed_out`): on these pins a timed write lands on its tick. On every other pin a timed write lands on the first clock edge at or after its instant. A timed output changes at most once per clock.

## 9. The PAU

The PAU (Protocol Acceleration Unit) is a serial transmitter and receiver that sits between `out pins` / `in pins` and the pins when it's on. The program feeds it bits and frames them; the PAU keeps every bit's timing exact and does what a program can't do fast enough. Every part is a setting, so a protocol is a point in a small space:

| Part | Choices | Directive |
|---|---|---|
| bit timing | its own, `H` ticks a half-bit; or an external clock on channel B (SPI modes) | `.pau baud=<bits/s>` or `half=<d>`; `ext cpol=0\|1 cpha=0\|1` |
| line code | `nrz`, `nrzi`, `manchester`, `bmc`, `fm0`, `diff_manchester`, `miller`, or a raw table | `.pau code=<name\|value>` |
| second pin | none, the complement, or the bit clock | `.pau pin2=none\|complement\|clock` |
| polarity | inverted line | `.pau inv` |
| stuffing | a bit after `n` ones, or after `n` equal bits | `.pau stuff=<n> stuff_mode=ones\|equal` |
| CRC | 1 to 32 bits, any polynomial, initial value, complement | `.crc width=<w> poly=<p> [init=ones] [xorout=1] [res=<r>]` |
| bus access | push-pull, or open drain with the monitor (CAN, LIN, 1-Wire) | `.open_drain`, `set pau_ctl, ... \| monitor` |

The program turns the parts on with `set pau_ctl` (`tx`, `rx`, `stuff`, `crc`, `monitor`), moves bits with `out pins` and `in pins`, and uses the actions:

- `pau crc_reset`: the CRC back to its initial value (and the receiver's sticky errors cleared);
- `pau crc_append`: send the CRC after the bits queued so far;
- `pau tx_abort`: drop everything queued and let go of the pins;
- `pau crc_feed <n>`: feed the CRC the last `n` bits shifted into the `ISR` (one clock each).

USB low speed, for example, is `.pau code=nrzi pin2=complement stuff=6` with a CRC-16, and a program of a few dozen instructions for the packets. The receiver needs channel A on its pin (`.tick_a`). The exact behaviour of each part, down to how the receiver rounds an interval to half-bits, is in [ISA.md](sim/model/ISA.md), section 4.

## 10. Timing rules

Everything a program needs to keep its edges on time:

| Rule | Value |
|---|---|
| One instruction | 1 clock, unless it stalls |
| A taken `jmp`, a wrap | no extra clock |
| A timed write is on time | issued at least 2 clocks before `T` |
| Timed-write queue | 4 entries; a timed write on a full queue stalls |
| An untimed pin write | waits for the queue to empty, then applies at the next clock edge |
| A timed write on a timed output | lands at `T`, to the tick |
| A timed write on any other pin, or on directions | lands on the first clock edge at or after `T` |
| `in pins, n @t` | samples the pins at the first clock edge at or after `T`; the value arrives 2 clocks later |
| An input edge reaches its queue | 1.5 to 2.5 clocks after it happened |
| Event queue | 4 edges per channel; one more is lost and sets `overrun` |
| Shortest pulse a timed input sees | half a clock |
| Pins seen by `in`, the ALU, conditions | as they were 2 clocks before |
| A timed output | changes at most once per clock |
| PAU half-bit | at least 1 clock (`H >= 256` ticks) |
| Longest wait in one `T` | 2^31 ticks (167.8 ms at 50 MHz) |

The exact order of everything inside a clock is in [ISA.md](sim/model/ISA.md), "Timing within a clock".

## 11. Opcode map

All the formats on one page. `c` count (1..16, 16 as 0), `d` immediate, `r` register operand, `s` source, `t` destination, `a` target address.

| Instruction | 15–13 | 12 | 11 | 10 | 9 | 8 | 7 | 6 | 5 | 4 | 3 | 2 | 1 | 0 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `jmp` | `000` | cond | cond | cond | 0 | 0 | a | a | a | a | a | a | a | a |
| `time` op, imm | `001` | op | op | op | 1 | d | d | d | d | d | d | d | d | d |
| `time` op, reg | `001` | op | op | op | 0 | 0 | 0 | 0 | 0 | 0 | 0 | r | r | r |
| `time x\|y` | `001` | 1 | 1 | 0 | 0 | ref | ref | 0 | 0 | 0 | y | 0 | 0 | 0 |
| `in` | `010` | @t | + | 0 | 0 | 0 | s | s | s | auto | c | c | c | c |
| `out` | `011` | @t | + | 0 | 0 | 0 | t | t | t | auto | c | c | c | c |
| ALU | `100` | op | op | op | 0 | 0 | t | t | t | 0 | 0 | s | s | s |
| `wait until t` | `101` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `wait event` | `101` | until | 0 | 1 | ch | ch | after | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| `wait` condition | `101` | until | 1 | 0 | 0 | 0 | pol | 0 | 0 | 0 | 0 | 0 | slot | slot |
| `irq` | `110` | 0 | 0 | 0 | 0 | 0 | 0 | 0 | clear | wait | peer | n | n | n |
| `push` / `pull` | `110` | 0 | 0 | 0 | 0 | 0 | 0 | 1 | pull | block | if | 0 | 0 | 0 |
| `flush` | `110` | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | B | A | writes |
| PAU action | `110` | 0 | 0 | 0 | 0 | 0 | 1 | 1 | act | act | c | c | c | c |
| `set` | `111` | @t | + | t | t | t | v | v | v | v | v | v | v | v |
