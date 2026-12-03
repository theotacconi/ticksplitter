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

The program runs ahead of real time, pushing scheduled edges into a 4-entry hardware queue (if the queue is full, the next `@t` instruction automatically stalls until a slot frees up).

Each `@t` instruction goes through a three-stage pipeline, one clock each, so it must be issued **at least 2 clocks (512 ticks) before `T`** so the delay line has time to arm and fire the edge at its exact tick.

- **EX**: the instruction runs and puts `(pin, value, T)` in the queue.
- **ARM**: in the clock before `T`, the queue hands the write to the timed output, which turns the ticks after the clock edge into a delay-line tap.
- **OUT**: the rising clock edge launches the new level into the delay line; the pin changes that many ticks later.

Here is a complete 115200 baud UART transmitter (8 data bits, 1 stop bit) at 50 MHz. The directives at the top configure the state machine before it starts, including initializing `x` to one bit time (`55556` units of 2 ticks = **111112 ticks**, or 434.03125 clocks, within 8 ppm of 115200 baud):

| Clock | Instruction | Description |
|---|---|---|
| — | `.program uart_tx` | Program name |
| — | `.unit 1` | Duration unit = 2¹ = 2 ticks |
| — | `.x 55556` | Initialize `x` = 111112 ticks (1 bit at 115200 baud) |
| — | `.set_pins 0 1` | `set pins` drives pin 0 (1 pin wide) |
| — | `.out_pins 0` | `out pins` starts at pin 0 |
| — | `.timed_out 0` | Attach a delay line (timed output) to pin 0 |
| 0 | `set pins, 1` | Line idles high (happens after 2 clocks, at **clock 2, tick 0**) |
| 1 | `set pindirs, 1` | Pin 0 is an output |
| — | `.wrap_target` | Start of main loop |
| 2–4 | `pull block` | Wait for a byte from the host (into OSR) |
| 5 | `time at least now + 768ticks` | `T = max(T, now + 3 clocks)` → **clock 8, tick 0** |
| 6 | `set pins, 0 @t` | Schedule start bit (`0`) at `T` → happens after 2 clocks, at **clock 8, tick 0** |
| 7 | `set y, 7` | 8 data bits to send (`y` counts 7..0) |
| — | `bit:` | Data-bit loop label |
| 8 | `time + x` | Advance `T` by 1 bit time → **clock 442, tick 8** (start bit `0` fires at clock 8, tick 0) |
| 9 | `out pins, 1 @t` | Schedule data bit 0 at `T` → happens at **clock 442, tick 8** |
| 10 | `jmp y--, bit` | Loop over all 8 bits (bits 1–7 fire at clocks 876+16, 1310+24, …, 3480+64 ticks; stalls when the 4-entry queue is full) |
| 1745 | `time + x` | After the loop, advance `T` to the stop bit → **clock 3914, tick 72** |
| 1746–2177 | `set pins, 1 @t` | Wait for a free queue slot, then schedule stop bit (`1`) at `T` → happens at **clock 3914, tick 72** |
| 2178 | `time + x` | Advance `T` to where the next byte can start → **clock 4348, tick 80** |
| — | `.wrap` | Jump back to `pull block` |

Sending one byte `0b11010111` (remember that sending starts from LSB first, so right to left) draws this timeline:

![Timeline of uart_tx.asm sending 0b11010111 (0xD7): cursor T markers every 111112 ticks and pin 0 waveform (start 0, data 11101011 LSB-first, stop 1)](docs/figures/readme_uart_tx.svg)

To see every instruction executing clock by clock (1 clock = 256 ticks) alongside its `EX → queue → ARM → OUT` pipeline stages and the exact data bits leaving the pin, open [the pipeline page](https://theotacconi.github.io/ticksplitter/uart_tx_pipeline.html) in your browser ([docs/uart_tx_pipeline.html](docs/uart_tx_pipeline.html) in the repository), or generate the interactive HTML (pipeline + timeline + SVG export) for any `.asm` program with [scripts/timeline.py](scripts/timeline.py):

```
python3 scripts/timeline.py programs/uart/uart_tx.asm --tx 0b11010111 --html docs/uart_tx_pipeline.html --svg uart_tx.svg
```

A receiver needs its input: `--edges "instant pin level; ..."` plays edges on its pins, instants in ticks (`--edges @file` reads them one per line), and the page shows the words it hands to the host.

## Try it

### In the browser

[theotacconi.github.io/ticksplitter](https://theotacconi.github.io/ticksplitter/) runs the same model in your browser, nothing to install: write a program or open a file, give it the host's words and the edges on its input pins, and see every pin change at its tick. **Pipeline** opens the same run clock by clock, the page `timeline.py` makes.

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
- [MANUAL.md](MANUAL.md): the programmer's manual: writing programs by hand, every instruction and its encoding.
- [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md): the exact specification of the instruction set and the host interface.
- [WRITEUP.md](WRITEUP.md): how it was designed and, mostly, how it was checked.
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
