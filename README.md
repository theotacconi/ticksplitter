# Ticksplitter

**Ticksplitter** is a small open-source chip that speaks serial protocols for you: UART, SPI, I2C, CAN, USB, 1-Wire and many more, including ones it was never designed for. Its twist is that **time is data**. A pin change carries the instant it must happen at, and an input edge comes with the instant it happened at, both in **ticks** of 1/256 of a clock: 78 ps at 50 MHz.

It is built on the IHP 130 nm CMOS5L process through [Tiny Tapeout](https://tinytapeout.com).

**See it work:** a [5-minute video](https://youtu.be/clk2Zd6cd1s) of the design on an FPGA (which measures input edges in ticks; its outputs land on its clock) decoding an infrared remote, measuring a cable's 21 ns delay steady to 0.02 ns, catching two flip-flops inside a Raspberry Pi Pico, finding how far off a UART can be, becoming a USB device that a PC enumerates, and bringing a PC's Ethernet link up through a cut cable and two resistors. Each demo is explained in [board/DEMO.md](board/DEMO.md).

> [!NOTE]
> **How this was made.** The idea and the first, hand-drawn design are human; the chip then took shape over many design discussions with AI models, and AI agents wrote all of the code. Humans set the direction and decided what to change. Nothing is trusted because an AI wrote it: every part is checked by an independent judge (a runnable specification, reference devices written from the protocol standards, third-party decoders, formal proofs, gate-level simulation and an FPGA on the bench). [WRITEUP.md](WRITEUP.md) tells how.

## The problem

A digital chip does everything on the edges of its clock. At 50 MHz the edges are 20 ns apart, so a pin can only change on a 20 ns grid, and an input is only looked at every 20 ns.

![A change wanted between two clock edges: a clocked pin waits for the next edge, Ticksplitter's pin changes on time](docs/figures/clock_grid.svg)

Most of the time that's fine. But 115200 baud from 50 MHz is **434.03 clocks** a bit. A pin on the grid either holds every bit for 434 clocks, and the frame drifts, or alternates between 434 and 435, and every edge jitters by up to a clock. On the input side, a pulse can only be measured in whole clocks, so a UART receiver has to look at the line many times a bit just to find its edges.

## The idea

A logic gate is not instant: a buffer copies its input to its output about 70 ps later. Put a few hundred buffers in a row and tap the output of each one, and an edge entering the chain reaches tap $k$ after $k$ buffer delays. That's a **delay line**, made only of ordinary digital gates.

![An edge running down a chain of 16 buffers, one tap every 68 ps](docs/figures/delay_line.svg)

Ticksplitter uses it both ways:

- **Out:** a flip-flop launches the new level on the clock edge just before the wanted instant, and a selector picks the tap that delays it by the rest. The pin changes at its instant, to a tick (a tick is the resolution; on silicon each edge also carries the lines' error, a tap or two: [WRITEUP.md](WRITEUP.md), Limits).
- **In:** the input pin runs down a delay line, and on the clock edge the whole line is frozen. Counting how far the edge got tells how long before the clock it arrived.
- **Calibration:** a buffer's delay changes with the chip, the voltage and the temperature. A third line, fed by the chip's own clock, counts every 256 clocks how many taps a clock holds, and every instant in and out is computed with that count.

Around this sits a tiny processor for pins, in the family of the Raspberry Pi's PIO: a **state machine** that runs a short program, plus a **line layer** (the PAU) for line codes, bit stuffing and CRCs. The difference is the unit of time: programs don't count clocks, they say *when*.

[ARCHITECTURE.md](ARCHITECTURE.md) explains every part, from a single buffer to the whole chip.

## A program

A UART transmitter, 8 data bits and 1 stop bit. `x` holds the bit time in units of 2 ticks: 55556 units are 434.03 clocks, 115200 baud from 50 MHz within 8 ppm.

```
    set pins, 1                     ; the line idles high
    set pindirs, 1                  ; the pin is an output
.wrap_target
    pull block                      ; wait for a byte from the host
    time at least now + 768ticks    ; after idle: 3 clocks ahead; back to back: keep T
    set pins, 0 @t                  ; start bit, at T
    set y, 7                        ; 8 data bits to go
bit:
    time + x                        ; T moves one bit on
    out pins, 1 @t                  ; next bit to the pin, at T
    jmp y--, bit                    ; loop over the bits
    time + x
    set pins, 1 @t                  ; stop bit
    time + x                        ; the earliest start of the next byte
.wrap                               ; back to the pull
```

`T` is a cursor on the chip's timeline. `time + x` moves it one bit on, and `@t` makes a pin change happen exactly at it. Nothing counts clocks: the loop only has to issue each change in time, and the chip places it. The full file is [programs/uart/uart_tx.asm](programs/uart/uart_tx.asm).

## Try it

### In Python, no hardware

The chip has a Python model that the Verilog matches clock for clock, so you can run any program on your PC. From the repository's root:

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

It also goes the other way. Give [sim/learn/learn.py](sim/learn/learn.py) a recording of a line it has never seen, and it finds the line's settings (bit time, line code, CRC polynomial, clock pin, pulse widths) and writes a receiver for it.

## The chip

| | |
|---|---|
| Process | IHP 130 nm CMOS5L, Tiny Tapeout, 8 x 4 tiles (1.72 x 0.71 mm) |
| State machine | 1, with its own program memory (256 instructions) and FIFO memory |
| Time | ticks of 1/256 clock; 2 timed outputs and 2 timed inputs on any pin, and a reference line |
| Pins | 14: 8 bidirectional, 5 with separate input and output, 1 output only |
| Host interface | SPI, plus an interrupt line |
| Clock | 50 MHz, signed off in every corner, down to 1.08 V and 125 °C |
| Size | 46k standard cells and 2 SRAMs, about 15 mW |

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
