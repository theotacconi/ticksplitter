**Ticksplitter** is a small open-source chip that speaks serial protocols with sub-nanosecond timing: UART, SPI, I2C, CAN, USB, 1-Wire and many more, including ones it was never designed for. Its twist is that **time is data**. An output edge carries the instant it must happen at and an input edge comes with the instant it happened at, both in **ticks** of 1/256 of a clock: 78 ps at 50 MHz.

It is built on the IHP 130 nm CMOS5L process through [Tiny Tapeout](https://tinytapeout.com).

**See it work:** a [5-minute video](https://youtu.be/clk2Zd6cd1s) of the design on an FPGA decoding an infrared remote, measuring a cable's 21 ns delay steady to 0.02 ns, catching two flip-flops inside a Raspberry Pi Pico, finding how far off a UART can be, becoming a USB device that a PC enumerates, and bringing a PC's Ethernet link up through a cut cable and two resistors. Each demo is explained in [board/DEMO.md](board/DEMO.md).

> [!NOTE]
> **AI disclosure.** The idea and the first hand-drawn design are human; the chip then took shape over many Q&A sessions with AI models, and AI agents wrote all of the code. Humans set the direction and decided what to change. Nothing is trusted because an AI wrote it: every part is checked by an independent judge (a runnable specification, reference devices written from the protocol standards, third-party decoders, formal proofs, gate-level simulation and an FPGA on the bench). [WRITEUP.md](WRITEUP.md) tells how.

## The problem

A digital chip does everything on the edges of its clock. At 50 MHz the edges are 20 ns apart, so a pin can only change on a 20 ns grid, and an input is only looked at every 20 ns.

![A change wanted between two clock edges: a clocked pin waits for the next edge, Ticksplitter's pin changes on time](docs/figures/clock_grid.svg)

Most of the time that's fine. But 115200 baud from 50 MHz is **434.03 clocks** a bit. A pin on the grid either holds every bit for 434 clocks, and the frame drifts, or alternates between 434 and 435, and every edge jitters by up to a clock. On the input side, a pulse can only be measured in whole clocks, so a UART receiver has to look at the line many times a bit just to find its edges.

## The idea

A buffer is a small logic gate that just copies its input to its output. The useful thing about buffers is that they add a little delay, on the order of tens of picoseconds. Put a few hundred buffers in a row and tap the output of each one. An edge entering the chain reaches tap *k* after *k* buffer delays.

That's a **delay line**, made only of ordinary buffers.

![An edge enters a row of buffers; the same edge appears at tap 1, tap 2 and tap 3, each one buffer delay later](docs/figures/readme_taps.svg)

Ticksplitter uses delay lines to split the clock, and defines its own unit of time:

**1 tick** = **1/256 of a clock**

In this way we go from ns resolution to ps resolution:

| | normal chip, in clocks | Ticksplitter, in ticks |
|---|---|---|
| `0000000000000001` | 1 clock = 20 ns | 1 tick = 78.125 ps |

A tick is the resolution: the smallest step a number can say. How close a real edge lands is the accuracy of the delay lines: on the submitted layout, simulated with its routed delays in the typical corner, a placed edge lands within 0.19 ns of its instant, and a measured edge is read with an error of 0.09 ns rms, about a tick. [WRITEUP.md](WRITEUP.md) has every number and how it was obtained.

A program sets how many ticks after a clock edge an output changes, and reads how many ticks before a clock edge an input changed.

![Out: an output set to change 144 ticks after a rising clock edge. In: an input edge read as 179 ticks before the next rising clock edge](docs/figures/readme_ticks.svg)

How the delay lines do it, and how the chip turns ticks into buffers whatever its buffers' delay, is in [ARCHITECTURE.md](ARCHITECTURE.md), which explains every part, from a single buffer to the whole chip.

## A program

On a normal microcontroller, a program waits in delay loops and toggles pins right when it wants an edge. On Ticksplitter you don't wait or count clocks: you **schedule edges on a timeline**.

The state machine has a few hardware registers:

- **`x`, `y`** — general-purpose 16-bit registers (here `x` holds the bit duration and `y` is the loop counter).
- **`T`** — a dedicated 32-bit **time register** holding a timestamp in ticks (a cursor on the chip's timeline).
- **`now`** — a read-only 32-bit counter of the chip's current time in ticks.

Two pieces of syntax work with `T`:

- **`time ...`** updates register `T` (for example, `time + x` adds `x` ticks to `T`).
- **`@t`** on a pin instruction (`set pins, ... @t`, `out pins, ... @t`) means *"don't change the pin now, queue this change to happen when `now` reaches `T`"*.

Here is a complete UART transmitter: 115200 baud, 8 data bits and a stop bit, from a 50 MHz clock. Before reading it, keep two kinds of time apart:

- **Instructions run on the clock.** One instruction per clock, always on a clock edge. Most take exactly one clock; only two kinds can wait, and the comments below say which.
- **Pin changes run on ticks.** `@t` doesn't touch the pin when the instruction runs: it puts the change in a **queue** of 4, together with its instant, and the hardware puts it on the pin at that instant, anywhere *inside* a clock, to 1/256 of it.

So the program works on the clock, but what it *programs* is finer than the clock.

```asm
.unit 1                  ; durations count in units of 2 ticks
.x 55556                 ; x = one bit: 111112 ticks = 434 clocks + 8 ticks
.set_pins 0 1            ; set writes pin 0
.out_pins 0              ; out writes pin 0
.timed_out 0             ; pin 0 gets a delay line: its edges land on their tick

                                    ; clocks it takes
    set pins, 1                     ; 1    the line idles high
    set pindirs, 1                  ; 1    pin 0 is an output
.wrap_target
    pull block                      ; 1, or WAITS until the host sends a byte
    time at least now + 768ticks    ; 1    T = 3 clocks from now (or later, if T already is)
    set pins, 0 @t                  ; 1    start bit: queued, the pin falls at T
    set y, 7                        ; 1    8 data bits
bit:
    time + x                        ; 1    T moves one bit on
    out pins, 1 @t                  ; 1, or WAITS while the queue is full: next bit, at T
    jmp y--, bit                    ; 1
    time + x                        ; 1
    set pins, 1 @t                  ; 1, or WAITS while the queue is full: stop bit, at T
    time + x                        ; 1    the next byte may start here
.wrap                               ; 0    back to pull block, for free
```

Follow one byte:

1. `pull block` waits for the host. When a byte comes, it runs.
2. `time at least now + 768ticks` puts `T` 3 clocks ahead of `now`. Why 3? The next instruction runs one clock later, and a queued change needs to be there at least 2 clocks before its instant: the hardware takes it out of the queue in the clock before, to pick the right tap of the delay line.
3. `set pins, 0 @t` runs and the start bit enters the queue. The pin falls 2 clocks later, at `T`.
4. The loop: `time + x`, `out pins, 1 @t`, `jmp`. Three clocks to queue a bit that lasts 434. The program runs far ahead of the pin: after 4 bits the queue is full, and `out` waits until the oldest change leaves. The program isn't slow, it's early.
5. The stop bit, and a last `time + x` marks where the next byte can begin. If the host has already sent one, `T` is still ahead of `now`, `time at least` keeps it, and the next start bit follows with no gap.

[How a program runs](https://theotacconi.github.io/ticksplitter/uart_tx_run.html) shows exactly this on the model, with the real bit: every instruction in its clock, which ones wait and for how long, and the 4 places of the queue, each change numbered from the clock it enters to the tick it reaches the pin. Each change sits in the queue for about four bits.

### Thinking in time

So, writing a program, you don't ask "how many clocks does this loop take?". You ask one thing: **does every `@t` write enter the queue at least 2 clocks before its instant?** If it does, the edge lands on its tick, however many instructions ran in between.

Here the loop needs 3 clocks a bit, and a bit lasts 434: plenty of room. A write that comes too late still happens, at the next clock edge, and raises a `late` flag that the program and the host can read. The tests of every program fail if it goes up.

Times are just numbers you add. A bit is 434 clocks and 8 ticks, so each edge falls 8 ticks further into its clock than the one before: the instructions stay on the clock, the edges slide through it, and a byte never drifts.

To see any program clock by clock, with every stage, open [the pipeline page](https://theotacconi.github.io/ticksplitter/uart_tx_pipeline.html) or make your own with [scripts/timeline.py](scripts/timeline.py):

```
python3 scripts/timeline.py programs/uart/uart_tx.asm --tx 0b11010111 --html uart_tx.html
```

A receiver needs its input: `--edges "instant pin level; ..."` plays edges on its pins (instants in ticks), and the page shows the words it hands to the host.

## Try it

### In the browser

[theotacconi.github.io/ticksplitter](https://theotacconi.github.io/ticksplitter/) runs the same model in your browser, nothing to install. Write a program or open a file, give it its inputs (the host's words, the edges on its input pins), press **Run**, and step through it on the timeline. **Pipeline** shows the same run clock by clock, like the figure above.

### In Python, no hardware

The chip has a Python model that the Verilog matches, so you can run any program on your PC.

From the repository's root:

```python
import sys; sys.path += ["sim/model", "test/shared"]
from bench import Bench

bench = Bench(n_sm=1)
bench.load(0, open("programs/uart/uart_tx.asm").read())
bench.start()
bench.send(0, [0x55])           # one byte to send
bench.run(6000)                 # clocks
print(bench.ticks(0))           # every change of pin 0: (instant in ticks, level)
```

```
[(512, 1), (2048, 0), (113160, 1), (224272, 0), (335384, 1), ...]
```

After the start bit at 2048, every edge is 111112 ticks after the one before: 434.03 clocks, exactly.

### On an FPGA

The same Verilog runs on a Tang Nano 20K, with a Raspberry Pi Pico as the bridge from your PC. [board/README.md](board/README.md) has the setup, [fpga/tang_nano_20k/WIRING.md](fpga/tang_nano_20k/WIRING.md) every wire, and [board/DEMO.md](board/DEMO.md) the demos of the video.

### On the chip

On the Tiny Tapeout demo board, its RP2350 (or any SPI master) loads the program and exchanges data: [docs/info.md](docs/info.md) has the pins, the host commands and a first test.

## What it runs

24 protocols and a logic analyzer, each running on the chip's one state machine and tested on its pins against a reference device written from the protocol's specification: CAN, LIN, I2C, SPI, UART, USB low speed (a device a PC enumerates; host software answers its requests), USB Power Delivery (its BMC line: messages received, 4b5b data sent), 10BASE-T Ethernet (frames sent and received at 50 MHz in simulation; on the FPGA, a PC's port brings the link up on its link pulses), HDLC, Modbus, DALI, JTAG, SWD, 1-Wire, PS/2, I2S, WS2812B, NEC infrared, SENT, ISO 7816 smart cards, MIL-STD-1553B, SD cards, an MFM disk controller and a quadrature encoder. They are in [programs/](programs/README.md); a few of the tests also loop two programs into each other on a two-SM build.

Two protocols can also run at once on the one state machine: the line layer (the PAU) keeps one on its own bit clock while the program runs the other. [programs/bridge/](programs/bridge/) has a UART-to-SPI and an SPI-to-UART bridge, checked on the FPGA too.

A protocol the chip was not written for is just another program. After the design was frozen, 8 protocols were drawn at random and each given to a fresh AI agent told to use only the manual and the simulator; 7 of the 8 programs passed tests that had been sealed by hash before the agents started ([flex/heldout/round1/](flex/heldout/round1/results.md)).

An experiment goes the other way: [sim/learn/learn.py](sim/learn/learn.py) takes a recording of a line and tries to find its settings (bit time, line code, CRC polynomial, clock pin) and write a receiver. It works on the formats it was written on; in a blind round on recordings it had not seen, it learned 1 of 9 ([WRITEUP.md](WRITEUP.md), "Experimental: the learner").

## The chip

| | |
|---|---|
| Process | IHP 130 nm CMOS5L, Tiny Tapeout, 8 x 4 tiles (1.72 x 0.71 mm) |
| State machine | 1, with its own program memory (256 instructions) and FIFO memory |
| Time | ticks of 1/256 clock; 2 timed outputs and 2 timed inputs on any pin, and a reference line |
| Pins | 14: 8 bidirectional, 5 with separate input and output, 1 output only |
| Host interface | SPI, plus an interrupt line |
| Clock | 50 MHz, signed off in every corner, down to 1.08 V and 125 °C |
| Size | 47k standard cells and 2 SRAMs, about 16 mW |

## Read more

The documents written for people are this page, [ARCHITECTURE.md](ARCHITECTURE.md), [MANUAL.md](MANUAL.md) and [WRITEUP.md](WRITEUP.md); the rest of the repository is code, tests and the notes the agents work from. Questions and suggestions are welcome as issues.

- [ARCHITECTURE.md](ARCHITECTURE.md): how the chip works, block by block, with no chip design background needed.
- [MANUAL.md](MANUAL.md): how to write programs, with three examples step by step; [docs/reference.md](docs/reference.md) has every instruction and its encoding.
- [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md): the exact specification of the instruction set and the host interface.
- [WRITEUP.md](WRITEUP.md): how we built it and, mostly, how we checked it.
- [docs/info.md](docs/info.md): the datasheet.
- [board/DEMO.md](board/DEMO.md): the demos on the FPGA.

## Development

The model, the assembler and the programs run in plain Python. The program tests also need `sigrok-cli` (a package on Fedora and Ubuntu): its protocol decoders read the pins as an independent judge.

```
python3 -m unittest discover -s test/model      # instruction set, assembler, chip model
python3 programs/report.py                      # every program against its reference device
```

The Verilog tools (Yosys, Icarus Verilog, Verilator, SymbiYosys, nextpnr, cocotb) run in a container defined by `Containerfile`, so nothing is installed on your PC. It needs podman or docker.

```
scripts/dev.sh                                  # a shell inside the container
cd test && ../scripts/dev.sh make -B            # the Verilog through its pins (cocotb)
```

The tests draw their random data from fixed seeds. `TICKSPLITTER_SEED=<n>` mixes in a new one, for data no test was written with. [WRITEUP.md](WRITEUP.md) lists every kind of check, and [test/](test/) has them all.

## License

MIT: see [LICENSE](LICENSE).
