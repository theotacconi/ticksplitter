**Ticksplitter** is a small, fully open-source chip that speaks serial protocols for you: UART, SPI, I2C, CAN, USB, 1-Wire and many more, including ones it was not designed for. What sets it apart is that **time is data**: a pin change carries the instant it must happen at, and an input edge comes with the instant it happened at, both to a **tick**, 1/256 of a clock (78 ps at 50 MHz). It is built on the **IHP 130 nm CMOS5L** process through Tiny Tapeout.

**See it work:** a [3-minute video](https://youtu.be/UU71XmxPEPQ) of the design on an FPGA decoding an infrared remote, measuring a cable's 21 ns delay steady to 0.02 ns, catching two flip-flops inside a Raspberry Pi Pico and finding how far off a UART can be. Each demo is explained in [board/DEMO.md](board/DEMO.md).

## Why

A microcontroller that needs a protocol it has no peripheral for has to *bit-bang* it: toggle pins from software, with delay loops in between. The CPU then spends its time waiting, and any interrupt shifts the timing by a few microseconds, which is enough to break the protocol.

A **PIO** (Programmable Input/Output, made popular by the Raspberry Pi RP2040) is a tiny helper processor that does only this: move bits between pins and memory, with timing exact to the clock cycle. Exact to the clock cycle is also its limit. A UART at 115200 baud from a 50 MHz clock needs 434.03 clocks a bit: a PIO counts 434 and drifts, or dithers between 434 and 435 and jitters. An edge can only fall on a clock edge, 20 ns apart; an input is only seen at the next clock, so a receiver samples a line many times a bit to find its edges.

Ticksplitter keeps the PIO's model, a short program plus a few settings, and changes the unit of time:

- **Out:** a program schedules a pin change at an instant, and the chip places the edge there through a tapped delay line, to a tick. The 115200 baud UART places every edge where it belongs, with no drift and no jitter.
- **In:** two delay lines frozen twice a clock measure where each input edge fell, to a tick. The program gets the edge's instant, not a sample: it measures a bit's width instead of hunting for it.
- **Calibration:** a reference line fed by the chip's own clock measures how many taps a clock holds, every 256 clocks, so ticks stay ticks across voltage and temperature.

The delay lines are standard cells: no analog parts, no PLL.

## The idea in two layers

| Layer | Decides | What it is |
|-------|---------|------------|
| **State machine (SM)** | *when* things happen | A tiny processor that runs a program of up to 256 instructions, one a clock. A cursor `T` holds the instant the next pin change or sample refers to; `time + x` moves it, `set pins, 0 @t` happens at it. Every stall is known, so a program's timing can be read off its text; an action issued too late sets a `late` flag. |
| **PAU** (Protocol Acceleration Unit) | *how a bit looks on the wire* | An optional helper between the SM and the pins that does what software cannot do fast enough: line codes (NRZ, NRZI, Manchester, Miller, ...), bit stuffing, CRCs, recovering the clock from the data, an external bit clock, watching a shared bus for collisions. Each one is a setting, not a protocol, and its bit time is in ticks. |

A protocol is then a point in a small space of settings, plus a program for the rest. USB low speed, for example, is NRZI on two complementary pins, bit stuffing and a CRC-16 on the PAU, and a short program that frames the packets.

## Architecture

![architecture](docs/architecture.svg)

Data flows in a straight line, one way in each direction:

- **Sending:** the host writes words over SPI into the **TX FIFO** (a queue). The SM pulls a word into its **OSR** (output shift register) and writes its bits to the pins at the instants it chooses, directly or through the PAU.
- **Receiving:** bits from the pins, the PAU or the measured instants of input edges shift into the **ISR** (input shift register). When it is full, the SM pushes the word into the **RX FIFO**, where the host reads it.

The parts of the state machine ([ARCHITECTURE.md](ARCHITECTURE.md) explains each one, with a drawing):

| Block | Role |
|-------|------|
| Program memory | 256 instructions, loaded by the host |
| Time | the chip's clock `now` in ticks; the SM's cursor `T`, a step `S` and a unit `U` that scales durations |
| Timed writes | a 4-deep queue of pin changes waiting for their instant |
| Timed outputs | 2 edge placers: a flip-flop and a 512-tap delay line each, so a pin changes at its instant to a tick |
| Timed inputs | 2 channels, each a delay line read twice a clock: every edge on the pin becomes an instant and a level in a 4-deep queue |
| X, Y and the ALU | two 16-bit registers for counters and simple math (add, subtract, and, or, xor, reverse bits) |
| Conditions | four tests a jump can use: a pin, a flag, a register bit, an SM status (FIFOs, whether `T` has come, the last edge's level) or a PAU status |
| IRQ flags | 8 signals to the host |
| FIFOs | 133 words each way, so the host can send and read in bursts; the host can move the split, up to 253 one way (a long frame to send or to receive) |
| Pin control | 16 pin positions; each pin is an input, an output, or open drain (for buses like I2C) |

## A program

A UART transmitter, 8 data bits, 1 stop bit. `x` holds the bit time in units of 2 ticks: 55556 units are 434.03 clocks, 115200 baud from 50 MHz within 8 ppm.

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

Nothing in it counts clocks: each edge is placed at its instant, and the loop only has to issue it in time. The full file is [programs/uart/uart_tx.asm](programs/uart/uart_tx.asm).

## What it runs

24 protocols and a logic analyzer, each tested on its pins against a reference device written from the protocol's specification: CAN, LIN, I2C, SPI, UART, USB low speed, USB Power Delivery, 10BASE-T Ethernet (transmit and receive), HDLC, Modbus, DALI, JTAG, SWD, 1-Wire, PS/2, I2S, WS2812B, NEC infrared, SENT, ISO 7816 smart cards, MIL-STD-1553B, SD cards, an MFM disk controller and a quadrature encoder. See [programs/README.md](programs/README.md).

[sim/learn/learn.py](sim/learn/learn.py) goes the other way: from a one-way recording of a line it finds the line's settings and writes a Ticksplitter receiver for them. It knows four families of line formats:

- asynchronous serial: bit time, parity, stop bits, and on request the breaks LIN and DMX frames start with; it also writes the transmitter;
- self-clocked frames: the line code, bit stuffing, sync bits and the CRC, whose polynomial it computes from the frames instead of looking it up in a table. The receiver hands each frame to the host with one extra word saying whether its CRC is right;
- lines with a clock pin: the clock, its SPI mode, the select pin and the CRC;
- pulse-width codes: which pulse carries the bits, their two widths and the leader.

It is tested on UART, LIN, USB, CAN, HDLC, DALI, MFM, biphase mark, SPI, SD card commands, PS/2, WS2812B, and on infrared and 433 MHz codes (NEC, Philips RC-5, Sony SIRC, an air conditioner remote, EV1527, a weather sensor): it learns each from a recording, and its receiver takes new frames. It learns the line, not the conversation: request-and-answer protocols on a shared wire (I2C, SWD, 1-Wire, ISO 7816) and the formats outside the four families (I2S, SENT, MIL-STD-1553B, 4B5B) need the hand-written programs above. A CRC is believed from the evidence a recording holds, and a short one can hold another by chance: record a dozen frames.

## The chip

| | |
|---|---|
| Process | IHP 130 nm CMOS5L, Tiny Tapeout, 8 x 4 tiles (1.72 x 0.71 mm) |
| State machines | 1, with its own program memory and FIFO memory (two SRAMs); the model runs 1, 2 or 4 |
| Time | ticks of 1/256 clock; 2 timed outputs and 2 timed inputs, any of the 16 pin positions, and a reference line |
| Pins | 14 usable: 8 bidirectional, 6 input + output on separate pads |
| Host interface | SPI, plus an interrupt line |
| Clock | 50 MHz, signed off in every corner, down to 1.08 V and 125 C (0.98 ns of slack there) |
| Size | 46k standard cells and 2 SRAMs, 15 mW |

The same Verilog runs on a Tang Nano 20K FPGA board (`fpga/tang_nano_20k/`), with the delay lines built from the FPGA's carry chain: one SM, as on the chip, at the board's 27 MHz. `board/` drives it from a PC through a Raspberry Pi Pico and checks it against the Pico's own UART, SPI and I2C.

## Documentation

- [ARCHITECTURE.md](ARCHITECTURE.md): how the chip works, block by block, for readers new to chip design.
- [docs/info.md](docs/info.md): datasheet: pins, host commands, how to test the chip.
- [sim/model/ISA.md](sim/model/ISA.md): the instruction set, time and the PAU, exactly.
- [sim/model/HOST.md](sim/model/HOST.md): the SPI commands and registers.
- [programs/](programs/): example programs, one folder per protocol.

`sim/model/` is the specification you can run: a Python model of the chip (`chip.py`), the assembler (`asm.py`) and a host driver (`host.py`). The Verilog in `src/` matches it clock for clock, and the instants of every edge to the tick.

Ticksplitter grew out of [openPIO](https://github.com/theotacconi/openPIO), a cycle-exact PIO with the same line layer (tag `openpio-v3`); [KNOWLEDGE.md](KNOWLEDGE.md) keeps what it taught.

> [!NOTE]
> This project is developed with great assistance from AI: lots of Q&A on the architectural choices and agents implementing the code. Humans steer the ideas and the vision.

## Development

All tools (Yosys, Icarus Verilog, Verilator, SymbiYosys, nextpnr, openFPGALoader, cocotb) run in a container defined by `Containerfile`; nothing is installed on the host. Requires podman or docker.

```
scripts/dev.sh                                    # shell inside the container
scripts/dev.sh python3 test/lockstep/sm_fuzz.py   # run one command
```

The model and the programs run in plain Python; the program tests also need `sigrok-cli` (the `sigrok-cli` package on Fedora and Ubuntu), whose protocol decoders read the pins as an independent judge:

```
python3 -m pytest -q test/model                         # instruction set, assembler, chip model
(cd test/shared && python3 test_devices.py)            # reference devices against known traces
python3 programs/report.py                             # every program; rewrites programs/README.md
```

The tests draw their random data from fixed seeds, so every run checks the same data. `OPENPIO_SEED=<n>` mixes every seed with n, for data no test was written with (`test/shared/seeds.py`): `OPENPIO_SEED=7 python3 programs/report.py`.

The Verilog is checked three ways: stepped against the model every clock, random programs and host traffic included (`test/lockstep/`), driven through its pins by cocotb (`test/test.py`), and with formal proofs (`test/formal/`).

```
cd test
../scripts/dev.sh make -B                                 # Verilog; waveforms in tb.fst
../scripts/dev.sh make -B IMEM=sram PDK_ROOT=<pdk dir>    # with the chip's SRAM models
../scripts/dev.sh make -B GATES=yes PDK_ROOT=<pdk dir>    # the hardened netlist
```

On the chip the memories are IHP SRAM macros (`src/imem_sram.v`, `src/fifo_ram_sram.v`) and the delay lines are chains of standard cells (`src/tick_line_cells.v`); `src/imem.v`, `src/fifo_ram.v` and `src/tick_line.v` are their models, used by the default tests. `IMEM=sram` and `GATES=yes` need the IHP-Open-PDK models under `<pdk dir>`, inside the repository so the container sees them; `GATES=yes` also needs `test/gate_level_netlist.v`, from the `tt_submission` artifact of a `gds` run.

## License

MIT: see [LICENSE](LICENSE).
