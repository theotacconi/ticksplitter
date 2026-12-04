# Writing programs for Ticksplitter

This is the guide to writing Ticksplitter programs. It opens with a **reference card**, everything on one screen to keep at hand. Then it explains the language step by step: how a program file is written, how to configure the state machine, how a program loops, how it thinks in time, and three real programs read line by line.

Every instruction's exact encoding is in the [instruction reference](docs/reference.md). The last word is the specification, [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md), which the Python model runs and the chip matches clock for clock. How the chip is built is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Reference card

**The machine.** One state machine (SM): 256 instructions of 16 bits, one instruction per clock.
**1 tick = 1/256 of a clock** (78.125 ps at 50 MHz). **1 unit = 2^U ticks** (`.unit U`).

| Register | Bits | What it holds |
|---|---|---|
| `X`, `Y` | 16 | counters, durations, values |
| `OSR` | 16 | output shift register: a word from the host, sent bit by bit |
| `ISR` | 16 | input shift register: bits received, then a word to the host |
| `T` | 32 | the **cursor**: the instant timed actions refer to, in ticks |
| `now` | 32 | the chip's time, in ticks (read only, +256 every clock) |
| `E` | 32 | the instant of the last input edge taken by `wait event` |
| `S` | 16 | the step of `@t+`, in units |
| `H` | 32 | the PAU's half-bit, in ticks |
| TX, RX FIFO | 133 words each | words from the host, words to the host |

**Instructions.** One clock each; the last column says when one can wait instead.

| Op | Syntax | What it does | Waits |
|---|---|---|---|
| `000` | `jmp [cond,] label` | jump, always or if `cond` is true | |
| | `jmp x--, label` | jump if `X != 0`, then `X = X - 1` (same with `y--`) | |
| `001` | `time + d`, `time - d` | `T = T + d`, `T = T - d` | |
| | `time now + d` | `T = now + d` | |
| | `time event + d` | `T = E + d` | |
| | `time at least now + d` | `T = now + d`, unless `T` is already later | |
| | `time x`, `time y` | `X` (or `Y`) `= E - T`, in units; with `, now`: `now - T` | |
| | `time step d`, `time half d` | `S = d`, `H = d` | |
| `010` | `in src, n [auto] [@t]` | shift `n` bits of `src` into the `ISR`; `@t`: the pins as they were at `T` | `@t`: until sampled; `auto`: RX full |
| `011` | `out dst, n [auto] [@t]` | shift `n` bits out of the `OSR` into `dst`; `@t`: at `T` | `@t`: queue full; `auto`: TX empty |
| `100` | `mov dst, src` | `dst = src`; also `rev`, `and`, `or`, `xor`, `xnor`, `add`, `sub`, `not`, `nop` | a pin write: until the queue is empty |
| `101` | `wait until t` | until `T` has come | yes |
| | `wait event a\|b\|any [until t]` | until an edge on channel A or B; `E` = its instant | yes |
| | `wait 0\|1 cond [until t]` | until `cond` is 0 or 1 | yes |
| `110` | `pull [noblock] [ifempty]` | `OSR` = a word from the TX FIFO | TX empty |
| | `push [noblock] [iffull]` | the `ISR` to the RX FIFO | RX full |
| | `irq [clear] [wait] n` | set (or clear) IRQ flag `n` for the host | `wait`: until cleared |
| | `flush writes\|a\|b` | drop the queued timed writes, or the queued edges of A or B | |
| | `pau crc_reset\|crc_append\|tx_abort\|crc_feed n` | PAU actions | |
| `111` | `set dst, v [@t]` | `dst = v`, 0..255; `@t`: at `T` | `@t`: queue full |

**Operands.**

| | Can be |
|---|---|
| `in` source | `pins`, `x`, `y`, `isr`, `osr`, `null` (zeros), `status` |
| `out` destination | `pins`, `pindirs`, `x`, `y`, `isr`, `null` (discard), `pc` (jump to the bits) |
| ALU source, destination | `pins`, `pindirs`, `x`, `y`, `isr`, `osr`, `null`; also source `status`, destination `cond` |
| `set` destination | `pins`, `pindirs`, `x`, `y`, `pau_ctl` |
| `d` of `time` | 0..511 units, a duration (`768ticks`, `2us`), or `x`, `y`, `osr`, `null` |

**Modifiers.** `@t` the action at `T` · `@t+` the same, then `T = T + S` · `auto` push or pull a
whole word by itself · `noblock` don't wait · `!cond` the opposite condition.

**Conditions** (for `jmp` and `wait`): `pin n`, `in_base n`, `irq n`, `x n` and `y n` (bit `n`);
the status bits `x_zero`, `y_zero`, `x_eq_y`, `timeout`, `osr_empty`, `isr_full`, `tx_empty`,
`rx_full`, `pin_changed`, `event_level`, `event_b`, `late`, `overrun`, `passed`; the PAU's
`tx_idle`, `rx_idle`, `tx_ready`, `rx_ready`, `crc_ok`, `stuff_err`, `bit_err`, `line_00`..`line_11`.
Up to 4 different conditions in a program.

**Directives.**

| Directive | Sets | Default |
|---|---|---|
| `.program name` | the program's name | |
| `.clock f` | the clock durations are converted with, e.g. `50MHz` | 50 MHz |
| `.unit U` | a unit is 2^U ticks, U = 0..15 | 0 |
| `.x v`, `.y v` | `X`, `Y` at the start (numbers or durations) | 0 |
| `.start label` | where the program starts | address 0 |
| `.wrap_target`, `.wrap` | the loop the program goes round with no `jmp` | the whole program |
| `.set_pins p [n]` | the first pin `set` writes, and how many (1..7) | 0, 5 |
| `.out_pins p`, `.in_pins p` | the first pin of `out pins`, of `in pins` | 0 |
| `.timed_out p [, p]` | the pins of the 2 timed outputs | off |
| `.tick_a p`, `.tick_b p` | the pins timed input channels A and B watch | off |
| `.pin_mask p, ...` | the pins the program may change | all |
| `.open_drain p, ...` | pins that only pull low | none |
| `.pin_inv p, ...` | pins whose output is inverted | none |
| `.shift_out dir`, `.shift_in dir` | `right` (LSB first) or `left` (MSB first) | right |
| `.pull_thresh n`, `.push_thresh n` | bits in a word, for `auto` and the conditions, 1..16 | 16 |
| `.fifo_split n` | the TX FIFO's share of the FIFO memory, in 8 words | half |
| `.cond0` .. `.cond3 cond` | puts a condition in a given slot | automatic |
| `.pau ...`, `.crc ...` | the PAU's line code, bit time, stuffing, CRC | off |
| `.word v` | a raw 16-bit instruction | |

**Timing.**

| Rule | Value |
|---|---|
| A timed write lands on its tick | if issued at least **2 clocks** before `T`; later: at the next clock edge, and `late` is set |
| Timed-write queue | 4 writes |
| A timed write on a pin without a timed output | lands on the first clock edge at or after `T` |
| An untimed pin write | waits for the queue to empty, then the next clock edge |
| An input edge reaches `wait event` | 1.5 to 2.5 clocks after it happened |
| Edges a channel keeps | 4 (one more sets `overrun`), at most one per half clock |
| Pins seen by `in`, the ALU, conditions | as they were 2 clocks before |
| Longest wait on one `T` | 2^31 ticks, 168 ms at 50 MHz |

## A program file

A program is a text file, one instruction per line:

```asm
.program blink              ; a directive: it starts with a dot
.set_pins 0 1               ; set writes 1 pin, from pin 0
.unit 7                     ; a unit is 128 ticks (10 ns at 50 MHz)
.x 10us                     ; X starts at 10 us, converted to units: 1000

    set pindirs, 1          ; an instruction: pin 0 is an output
    time now + 6            ; T = 6 units (3 clocks) from now
loop:                       ; a label: the address of the next instruction
    set pins, 1 @t          ; the pin goes high at T
    time + x                ; T moves 10 us on
    set pins, 0 @t          ; low at T
    time + x
    jmp loop                ; and again: a 50 kHz square wave
```

The rules are few:

- **Comments** start with `;`, `//` or `#` and run to the end of the line.
- **Labels** are a name followed by `:`, alone on a line or before an instruction. A label is the
  address of the instruction after it; `jmp` takes a label or a number.
- **Instructions** are a mnemonic and its operands, separated by commas or spaces, in lowercase.
  Indenting is just for the eye.
- **Directives** start with a dot. They aren't instructions: they set the SM's configuration, which
  the host writes together with the program. By habit they go at the top.
- **Numbers** are decimal (`42`), hex (`0x2A`) or binary (`0b101010`).
- **Durations** are a number with its unit: `ticks`, `ps`, `ns`, `us`, `ms` or `s`, decimals
  allowed (`8.68us`). The assembler converts them to units with the `.clock` and `.unit` written
  *before* them, and stops with an error if the result doesn't fit its field.
- **Modifiers** go after the operands: `out pins, 1 @t`, `in x, 15 auto`, `pull noblock`.

## Configuring the state machine

Directives say what the SM looks like to the program: which pins its instructions touch, how long a
unit is, what `X` starts at. Here they are by topic.

### Time: `.clock` and `.unit`

Every time in a program is a number of **units**, and a unit is 2^U ticks. You choose `U` with
`.unit`: a small unit is precise but doesn't reach far, a big one reaches far but is coarse. A
`time` immediate holds 0..511 units, a register 0..65535:

| `.unit` | One unit | `time + 511` reaches | A 16-bit register reaches |
|---|---|---|---|
| 0 | 78 ps | 40 ns | 5.1 µs |
| 1 | 156 ps | 80 ns | 10 µs |
| 3 | 625 ps | 320 ns | 41 µs |
| 7 | 10 ns | 5.1 µs | 655 µs |
| 10 | 80 ns | 41 µs | 5.2 ms |
| 15 | 2.56 µs | 1.3 ms | 168 ms |

(At 50 MHz.) Pick the smallest unit that holds your longest time. A UART at 115200 baud has bits of
8.68 µs: with `.unit 1` that's 55556 units, a 16-bit number, with a resolution of 2 ticks. A slow
protocol with millisecond pulses wants `.unit 10` or more. The unit only scales the numbers: a
timed output still places each edge to the tick.

`.clock` tells the assembler the chip's clock, so that `10us` becomes the right number of ticks. It
doesn't change the chip: ticks are a fraction of whatever clock the chip gets, so a program written
for 50 MHz and run at 40 MHz has all its times 25 % longer.

### Pins

The chip has 16 pin positions (14 usable on the Tiny Tapeout chip). Instructions don't name pins
one by one: each kind of instruction works on a group of consecutive pins from a **base**.

- `.set_pins 2 3`: `set pins, v` writes the low 3 bits of `v` to pins 2, 3 and 4. `set pindirs, v`
  makes the same pins outputs (1) or inputs (0).
- `.out_pins 0`: `out pins, n` writes `n` bits to pins 0, 1, ... `n - 1`.
- `.in_pins 3`: `in pins, n` reads pins 3, 4, ...; in conditions, `in_base 0` means pin 3.

On top of the groups, a few pins can get hardware of their own:

- `.timed_out 0` gives pin 0 one of the two **timed outputs**: its timed writes land on their tick.
  Without it, a timed write lands on the first clock edge at or after its instant.
- `.tick_a 3` makes timed input channel A watch pin 3: each edge becomes an event with its instant,
  for `wait event a`. `.tick_b` does the same for channel B.
- `.open_drain 4, 5` makes pins 4 and 5 open drain: they pull low or let go, for buses with a
  pull-up like I2C and 1-Wire.
- `.pin_inv 1` inverts pin 1's output; `.pin_mask` lists the pins the program may change at all.

### Shifting and the FIFOs

Words come from the host through the TX FIFO and go back through the RX FIFO. `pull` loads a word
into the `OSR` and `out` takes bits from it; `in` puts bits into the `ISR` and `push` sends it.

- `.shift_out right` (the default) sends the least significant bit first, as a UART does;
  `.shift_out left` sends the most significant first, as SPI and I2C do. `.shift_in` is the same
  for received bits.
- `.pull_thresh 8` says a word has 8 bits: after 8 bits out, the `OSR` counts as empty
  (`osr_empty`), and `out ... auto` pulls the next word by itself. `.push_thresh 8` likewise:
  after 8 bits in, `isr_full` is true and `in ... auto` pushes the word by itself.
- `.fifo_split` shares the FIFO memory between TX and RX: half each by default, up to 253 words
  one way, for a logic analyzer that only receives.

### Starting values and conditions

`.x` and `.y` set `X` and `Y` at the start, as numbers or durations: a program usually keeps a bit
time in one of them, since `set` only reaches 255. `.start label` starts somewhere other than
address 0.

`jmp` and `wait` can test up to 4 different conditions in a program. Write them by name
(`jmp !isr_full, bit`) and the assembler gives each one a slot. `.cond0` .. `.cond3` pin one to a
slot, only for programs that rewrite a slot while running (`mov cond, x`).

## Loops: `.wrap_target` and `.wrap`

Most programs are a loop: wait for something, do it, start again. The loop could end with a `jmp`,
but that costs an instruction and a clock every turn. Instead, two directives mark the loop:

```asm
.set_pins 0 1
    set pins, 1             ; runs once, at the start
    set pindirs, 1
.wrap_target                ; the loop starts at the next instruction...
    pull block
    out pins, 1
.wrap                       ; ...and ends at the previous one: after it, back to .wrap_target
    nop                     ; never reached by the loop, only by a jmp
```

After the instruction just before `.wrap`, the SM goes back to the instruction just after
`.wrap_target`, for free: no `jmp`, no extra clock. What comes before `.wrap_target` runs once, at
the start. What comes after `.wrap` runs only if a `jmp` goes there: a good place for rare cases,
like the error branch of a receiver.

Without the two directives, the program wraps from its last instruction back to address 0.

The other ways to move around:

- `jmp label` always jumps; `jmp cond, label` jumps if the condition is true, `jmp !cond, label`
  if it's false. A taken jump costs no extra clock, and one instruction reaches all 256 addresses.
- `jmp x--, label` is the loop counter: it jumps while `X` isn't 0, and decrements `X` either way.
  With `X = n` the loop body runs `n + 1` times, so `set y, 7` and `jmp y--, bit` make 8 bits.
- `out pc, n` jumps to the address in the next `n` bits of the `OSR`: a jump table.

## Thinking in time

A program doesn't wait a number of clocks. It moves the cursor `T` along the timeline and hangs
actions on it:

```asm
.set_pins 0 1
.unit 7
    set pindirs, 1
    time now + 64           ; T = now + 64 units
    set pins, 1 @t          ; the pin goes high exactly at T
    time + 100              ; T moves 100 units on
    set pins, 0 @t          ; and low there: a pulse of exactly 100 units, 1 us
```

`@t` on a pin write means "not now: at `T`". The write goes into a queue of 4 with its instant, and
the program moves on at once; the hardware puts the change on the pin at its tick. Instructions
always run on the clock, but what they *schedule* is finer than the clock.

### The one rule

A timed write lands on its tick if it's issued at least **2 clocks** before its instant. A later
one still happens, at the next clock edge, and sets the sticky `late` flag, which the program and
the host can read.

So the question to ask of a program is not "how many clocks does this loop take?" but "does every
write leave at least 2 clocks early?". That's why bursts start with `time at least now + 768ticks`:
`T` goes 3 clocks ahead, one for the next instruction and two of margin. A program that runs ahead
fills the queue, and then its next timed write waits for a place: it's early, not slow. Every test
of every program in this repository fails if `late` goes up.

`@t+` is a shortcut: the action at `T`, then `T = T + S`, with `S` set once by `time step d`. One
instruction places an edge and gets ready for the next.

### Input edges

A timed input channel turns each edge on its pin into an **event**: its instant, to a tick, and its
new level. `wait event a` takes the oldest event of channel A: `E` becomes its instant and the
condition `event_level` its level. From there:

- `time event + d` puts `T` relative to the edge: to sample a bit in its middle, or to answer after
  a fixed delay;
- `time x` measures: `X = E - T`, in units.

An event reaches the program 1.5 to 2.5 clocks after the edge, the time to read the delay lines,
but its instant is exact. A channel keeps 4 events and sees at most one edge per half clock.
`wait event a until t` gives up when `T` comes, and sets `timeout`: that's how a program stops
waiting for a reply.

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

- The two lines before `.wrap_target` run once; each turn of the loop sends one byte.
- `time at least now + 768ticks` is the one subtle line. After an idle line `T` is in the past, so
  it jumps 3 clocks ahead. When bytes come back to back, `T` is still ahead (at the end of the last
  stop bit), so it stays there and the next start bit follows exactly, with no gap and no drift.
- The loop runs in 3 clocks and a bit lasts 434: it runs ahead until the queue is full, then `out`
  waits for a place. Nothing waits on a clock count.

[The debugger](https://theotacconi.github.io/ticksplitter/pipeline.html?example=uart_tx) shows it sending a
byte on the model: which instruction runs in each clock and which waits, and for how long, and
every queued write from the clock it enters the queue to the tick it reaches the pin.

## Receiving: a UART receiver

[programs/uart/uart_rx.asm](programs/uart/uart_rx.asm). A classic receiver looks at the line 16
times a bit to find the start bit. This one takes the start bit's edge with its exact instant, and
samples every bit at its middle from there.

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
- `in pins, 1 @t` samples the pin as it was at `T`. The value reaches the SM 2 clocks later (every
  input passes a 2-flip-flop synchronizer); the instruction waits for it.
- `.push_thresh 8` makes `isr_full` true after 8 bits: the loop counts bits with no counter.
- `false_start` sits after `.wrap`: the loop never falls into it, only the `jmp` goes there.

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

`time x` is the measuring instruction. A clocked chip could only say 20 or 40 ns, depending on
where the edge fell; the instants say 270 ticks every time, and thousands of edges average to a
fraction of a tick.

![One edge to two pins, one through a cable: counting clocks gives 20 or 40 ns, the instants give 270 ticks](docs/figures/cable_skew.svg)

## The PAU

The PAU is a serial transmitter and receiver that sits between `out pins` / `in pins` and the pins
when you turn it on. The program feeds it bits and frames the packets; the PAU keeps every bit on
time and does what a program can't do fast enough. Each part is a setting:

| Part | Choices | Directive |
|---|---|---|
| bit time | its own, in ticks; or a clock on channel B (SPI) | `.pau baud=<bits/s>`, `.pau ext cpol=0 cpha=0` |
| line code | `nrz`, `nrzi`, `manchester`, `bmc`, `fm0`, `diff_manchester`, `miller` | `.pau code=<name>` |
| second pin | none, the complement, or the bit clock | `.pau pin2=complement` |
| bit stuffing | a bit after `n` ones, or after `n` equal bits | `.pau stuff=<n>` |
| CRC | 1 to 32 bits, any polynomial | `.crc width=<w> poly=<p>` |
| bus | open drain, with a monitor that reads back each bit (CAN, LIN, 1-Wire) | `.open_drain` |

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

The assembler stops at the first mistake, with the line and the reason: an unknown directive, a
duration that doesn't fit its field, a fifth condition. `sim/model/host.py` loads a program into
the model or, through `board/`, into a real chip, and [README.md](README.md) has a complete example
with the test bench.
