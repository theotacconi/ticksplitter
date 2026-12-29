<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/logo/title-dark.svg">
    <img src="docs/logo/title-light.svg" alt="Ticksplitter" width="440">
  </picture>
</p>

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

A buffer is a small logic gate that just copies its input to its output. The useful thing (at least for the scope of this project) about buffers is that they add a little delay, on the order of tens of picoseconds. Put a few hundred buffers in a row and tap the output of each one. An edge entering the chain reaches tap *k* after *k* buffer delays.

That's a **delay line**, made only of ordinary buffers.

![An edge enters a row of buffers; the same edge appears at tap 1, tap 2 and tap 3, each one buffer delay later](docs/figures/readme_taps.svg)

Ticksplitter uses delay lines to split the clock, and defines its own unit of time:

**1 tick** = **1/256 of a clock**

In this way we go from ns resolution to ps resolution:

| | normal chip, in clocks | Ticksplitter, in ticks |
|---|---|---|
| `0000000000000001` | 1 clock = 20 ns | 1 tick = 78.125 ps |

A program sets how many ticks after a clock edge an output changes, and reads how many ticks before a clock edge an input changed.

![Out: an output set to change 144 ticks after a rising clock edge. In: an input edge read as 179 ticks before the next rising clock edge](docs/figures/readme_ticks.svg)

[ARCHITECTURE.md](ARCHITECTURE.md) explains every part, from a single buffer to the whole chip.

## A program

Programming a Ticksplitter requires to separate 2 kinds of times:

- **Instructions** Execute on a clock edges.
- **Pin changes** Execute on ticks.

Coding a protocol does not require to wait on an instruction to make a pin change, but requires to `schedule` the change.

```
out [PIN], [VALUE] [TIME in ticks]
```

The out instructions allows to schedule changes.

The hardware pushes this change in a queue of 4, together with its instant, automatically makes it happen on the selected tick and removes it from the queue.

Whenever the queue is full the `out` instruction will wait for a free spot.

![Five out instructions: the first four fill the 4-slot queue on clocks 0 to 3; the fifth waits until slot 1 fires on pin 0 at tick 1640, then enters the queue on clock 7](docs/figures/readme_queue.svg)

It's important to remark that the advantage of ticksplitter is `precision`, not speed. If the clock is 50Mhz the total throughput (number of instructions per second) will be the same, what changes is the precision at which each change happens.

A guide to the instruction set and how to write programs is in [manual](MANUAL.md)

## Try it

### In the browser

One of the best ways to write Ticksplitter programs is to `visualize` them, which is the aim of the web [debugger](https://theotacconi.github.io/ticksplitter/pipeline.html?example=uart_tx).

### In Python, no hardware

The chip has a cycle-accurate Python model that matches the Verilog, so you can run any program on your PC and open the same timeline view:

```bash
python3 scripts/timeline.py programs/uart/uart_tx.asm --tx 0x55 --html uart_tx.html
```

### On an FPGA

The same Verilog runs on a Tang Nano 20K, with a Raspberry Pi Pico bridging it to your PC. See [board/README.md](board/README.md) for setup, [fpga/tang_nano_20k/WIRING.md](fpga/tang_nano_20k/WIRING.md) for wiring, and [board/DEMO.md](board/DEMO.md) for the demos from the video.

### On the chip

On the Tiny Tapeout demo board, its RP2350 (or any SPI master) loads programs and exchanges data with the chip. Pins, host commands and a first test are in [docs/info.md](docs/info.md).

## What it runs

24 protocols and a logic analyzer, all running on the chip's single state machine and tested against independent reference devices (full list and test report in [programs/](programs/README.md)):

- **Everyday:** UART, SPI, I2C, 1-Wire, I2S, PS/2, WS2812B, NEC infrared, quadrature encoder.
- **Automotive & industrial:** CAN, LIN, Modbus, DALI, SENT, HDLC, MIL-STD-1553B.
- **High-speed, debug & storage:** USB low speed (enumerates on a PC), USB Power Delivery (BMC), 10BASE-T Ethernet (brings up a PC link on the FPGA), SD cards, ISO 7816 smart cards, JTAG, SWD, MFM disk controller.

The chip has only one state machine, so it normally runs one protocol at a time. It also includes a small serial block (the PAU) that can send or receive a bit stream in the background, which lets a single program bridge two buses live: for example, receiving UART bytes in the PAU while driving SPI on other pins ([programs/bridge/](programs/bridge/)).

To check that the design wasn't just tuned for those 24 protocols, we ran a blind test on 8 randomly drawn ones after the hardware was frozen, and 7 passed using only the manual ([results](flex/heldout/round1/results.md)). We also tried the reverse problem, inferring a protocol and generating its receiver from a raw line capture ([sim/learn/learn.py](sim/learn/learn.py)). Both experiments and their limits are covered in [WRITEUP.md](WRITEUP.md).

## The chip

| | |
|---|---|
| Process | IHP 130 nm CMOS5L, Tiny Tapeout, 8 x 4 tiles (1.72 x 0.71 mm) |
| Core | 1 state machine, 256-instruction program RAM, shared TX/RX FIFO |
| Time | 1/256 clock ticks (78 ps at 50 MHz); 2 timed outputs, 2 timed inputs, 1 reference line |
| Pins | 14: 8 bidirectional, 5 with separate in/out, 1 output only |
| Host interface | SPI + interrupt line |
| Clock | 50 MHz, signed off across all corners down to 1.08 V and 125 °C |
| Size & power | 47k standard cells and 2 SRAMs, ~16 mW |

## Read more

The documentation is split in two. The first few guides are written for humans: to be read like a short book to build the mental model. 

When you want to write code or need exact opcodes, registers and syntax, point an AI at the reference specs and let it handle the heavy lifting.

**For humans:**
- [ARCHITECTURE.md](ARCHITECTURE.md): how the chip works, from a single gate to the whole design.
- [MANUAL.md](MANUAL.md): how to think in time and write programs, with examples.
- [WRITEUP.md](WRITEUP.md): how we built it, how we verified it, and what failed.
- [board/DEMO.md](board/DEMO.md): the FPGA demos from the video.

**Reference specs (good context for an AI):**
- [docs/reference.md](docs/reference.md): every instruction and its encoding.
- [sim/model/ISA.md](sim/model/ISA.md) and [sim/model/HOST.md](sim/model/HOST.md): exact instruction set and SPI host specs.
- [docs/info.md](docs/info.md): datasheet, pinout and host commands.

Questions and suggestions are welcome as issues.

## Development

**Python model and protocol tests** run in plain Python. The protocol tests also use `sigrok-cli` as an independent decoder:

```bash
python3 -m unittest discover -s test/model      # instruction set, assembler, chip model
python3 programs/report.py                      # every program against its reference device
```

**Verilog and hardware tools** (Yosys, Icarus Verilog, Verilator, SymbiYosys, nextpnr, cocotb) run in a container defined by `Containerfile` (needs `podman` or `docker`):

```bash
scripts/dev.sh                                  # open a shell inside the container
cd test && ../scripts/dev.sh make -B            # test the Verilog through its pins (cocotb)
```

Set `TICKSPLITTER_SEED=<n>` to randomize test data. More on the test suite in [WRITEUP.md](WRITEUP.md) and [test/](test/).

## License

MIT: see [LICENSE](LICENSE).
