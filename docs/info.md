<!---
Tiny Tapeout datasheet page for Ticksplitter. Rendered by the TT docs flow.
Exact rules: sim/model/ISA.md (instruction set) and sim/model/HOST.md (host interface).
-->

## How it works

Ticksplitter is a programmable I/O co-processor where time is data: a pin change carries the instant it must happen at, and an input edge comes with the instant it happened at, both in **ticks** of 1/256 of a clock (78 ps at 50 MHz). A host microcontroller loads a program of up to 256 instructions over SPI; the state machine (SM) then runs a serial protocol on up to 14 pins (8 bidirectional), placing and measuring edges between clock edges, with no software jitter.

- **Time:** the chip's clock `now` counts ticks. The SM keeps a cursor `T` (the instant its next timed action refers to), a step `S` and a unit `U` (durations scale by `2^U` ticks). `TIME` moves `T` (`time + x`, `time at least now + d`, `time event + y`); `@t` on a pin write or a sample makes it happen at `T`, `@t+` also advances `T` by `S`. A timed action must be issued 2 clocks ahead of its instant; one issued later happens at the next clock edge and sets the sticky `late` flag (`STATUS[6]`).
- **Timed outputs:** 2 edge placers, each a launch flip-flop and a 512-tap delay line, on any 2 pins (`OUT_TIMED`): a write `@t` changes the pin at `T` to a tick. Other pins change on the clock edge at or after `T`. Timed writes wait in a 4-deep queue.
- **Timed inputs:** 2 channels on any 2 pins (`TICK_PINS`), each a 226-tap delay line frozen twice a clock: every edge becomes `{instant, level}` in a 4-deep queue, 1.5 to 2.5 clocks after it happened, two edges a clock at most. `WAIT` pops an edge; its instant (`E`) and level are operands. A reference line fed by the clock measures the taps a half clock holds every 256 clocks (`REF_RISE` / `REF_FALL`), and every instant in and out is computed from it, so a tick stays a tick across voltage and temperature.
- **Datapath:** 16-bit X and Y registers, input and output shift registers (ISR / OSR) with autopush / autopull, an ALU (MOV, REV, AND, OR, XOR, XNOR, ADD, SUB).
- **Instructions:** JMP on four programmable conditions (any pin, IRQ flag, register bit, SM or PAU status), TIME, WAIT (until `T`, on a level, or for an edge, with a deadline), IN and OUT (also to the PC: jump tables), ALU, PUSH / PULL, IRQ and SET. One instruction a clock, with known stalls.
- **PAU (Protocol Acceleration Unit):** a serial transmitter and receiver between OUT / IN PINS and the pins, where a protocol is a point in a space of parameters: the half-bit time `H` in ticks, an external bit clock on the second timed input (the four SPI modes), the line code as a table of half-bit actions (NRZ, NRZI, Manchester, differential Manchester, biphase mark and space, Miller / MFM, ...), a second pin (complement or clock), programmable bit stuffing, a CRC of 1 to 32 bits, clock recovery from the measured edges, and a line monitor that stops the transmitter at the first bit another node overrides (CAN, LIN, 1-Wire arbitration).
- **FIFOs:** TX (host to SM) and RX (SM to host) FIFOs in one SRAM: 133 words each, or split up to 253 / 13 either way.

Example programs (UART, Modbus RTU, SPI, I2C, USB low speed, USB Power Delivery BMC, 10BASE-T TX and RX, CAN, LIN, DALI, HDLC, JTAG, SWD, 1-Wire, PS/2, I2S, WS2812B, NEC infrared, SENT, ISO 7816 smart cards, MIL-STD-1553B, SD card commands, an MFM disk controller, quadrature encoder, a logic analyzer, ...) are in `programs/`; `sim/model/asm.py` assembles them.

### SPI host interface

SPI mode 0, MSB first, sampled by the system clock: SCLK high and low phases of at least 3 `clk` cycles (SCLK <= `clk` / 6, 8.3 MHz at 50 MHz), and MOSI stable at least 2 `clk` cycles (40 ns) before SCLK rises, which a mode 0 master that changes it as SCLK falls gives. CS_N falls at least 5 `clk` cycles (100 ns at 50 MHz) before the first SCLK edge and stays high at least 2 between transactions.

A transaction is CS_N low, a 16-bit header `{Op[15:13], SM[12:11], 0[10:6], Addr[5:0]}`, any number of 16-bit data words, CS_N high. Addresses increment within a burst. MISO carries the read data during the data words of reads and the SM's STATUS register otherwise (during the header: the STATUS of the previous transaction's SM). The SM field is 0 on this chip.

| Op | Command | Each data word |
|----|---------|----------------|
| 000 | NOP | ignored |
| 010 | REG_WR | register `Addr` <= word |
| 011 | REG_RD | MISO = register `Addr` |
| 100 | TX_PUSH | TX FIFO <= word (dropped when full) |
| 101 | RX_POP | MISO = RX FIFO head, popped (0 when empty); `Addr` = words to pop, 1..63 (0 = 64) |
| 110 | IMEM_WR | the first word is an address A (0..255), then instruction A <= word, A + 1, ... (SM stopped, no STEP under way) |
| 111 | IMEM_RD | the first word is an address A, then MISO = instruction A, A + 1, ... (SM stopped, no STEP under way) |

Registers 0x00-0x1F and 0x30-0x3B belong to the SM (configuration, line code, PC, X, Y, CRC, FIFO levels, IRQ flags, the split of the FIFO memory, the time unit, the timed pins, `H`, `T` and `E`); 0x20-0x2F are chip registers: CTRL (0x20: [3:0] enable, [7:4] reset, [11:8] single step, one bit per SM), GPIO (open-drain mask), pin state, ID (0x26, reads 0x1154), the pads of each pin, TICK_CFG, REF_RISE / REF_FALL, NOW (the chip's time) and PIN_INV (output polarity).

### Pins

The instruction set has 16 pin positions; pin k is `uio[k]`, pin 8 + k is `uo_out[k]` (output) and `ui_in[k]` (input):

| Pin | Output | Input | Kind |
|-----|--------|-------|------|
| 0-7 | `uio_out[k]` | `uio_in[k]` | bidirectional, direction per pin, open drain |
| 8, 9 | - | - | used by the host interface |
| 10 | `uo_out[2]` | - | output only |
| 11-15 | `uo_out[3..7]` | `ui_in[3..7]` | output and input on separate pads |

- Values come from the SM's pin latches, a timed output or the PAU transmitter, each pin from one flip-flop (or a placer's delay line after one). Open-drain pins drive low or float, for I2C, 1-Wire and SWD with external pull-ups: pins 0-7 only, as are bidirectional buses and the PAU line monitor.
- Timed inputs and outputs work on any pin with an input or output pad; a timed input reads the pad before the synchronizer.
- `uo_out[1]` HOST_IRQ is high while the SM requests attention: an IRQ flag, RX FIFO not empty or TX FIFO at most 64 words, as IRQ_MASK selects.
- Every input also passes a 2-flip-flop synchronizer for untimed reads: the SM sees pins 2 clocks late.

### Clock

`clk` is 50 MHz (info.yaml), signed off at 20 ns, setup and hold, in every corner, from the slow one (1.08 V, 125 C: 1.26 ns of setup slack) to the fast one. At typical conditions (1.2 V, 25 C) the paths allow about 60 MHz. A tick is 1/256 of the clock period at any clock the delay lines span: the placers' 512 taps span a clock down to about 50 MHz on fast silicon (34 MHz typical), the inputs' 226 taps half a clock down to 38 MHz (25 MHz typical). The example programs give their times for 50 MHz, and the reference line measures the delay lines against the clock actually applied.

Traced through the routed layout's delays, every placed instant lands within 0.13 ns (fast corner), 0.19 ns (typical) or 0.20 ns (slow) of where it should, after a fixed latency per pin and polarity (`test/timing/placer_ps.py`); the placers' gain (`TICK_CFG[15:6]`) can be trimmed per chip. Measured edges, simulated on the same layout, read with an error of 0.07 to 0.09 ns rms over the corners, most of it set by where they fall in the clock; in raw mode (`TICK_CFG[0]`) the chip hands over each edge's tap code, and a table the host builds from the codes takes that to 0.03 to 0.05 ns rms (`MANUAL.md`, Input edges).

## How to test

You need an SPI master on `ui_in[2:0]` / `uo_out[0]`: the RP2350 of the demo board, another microcontroller or a USB-SPI adapter. `sim/model/host.py` is a reference driver; `board/` runs it from a PC through a Raspberry Pi Pico, with first checks in `board/bringup.py`.

**First power-on, from the demo board's RP2350** (`board/POWER_ON.md`): copy `board/rp2350/` to it and run `power_on.py`. It checks, each step ok or FAIL: the ID (0x1154), the registers' reset values, the program memory from two addresses, the reference line's reading, then the self-test on every bidirectional pin (nothing on the uio Pmod): the chip places an edge at every fraction of a clock on a pad and times it back on the same pad. `test/silicon/compare.py` sets each result against the predictions sealed before tapeout (`test/silicon/predictions.json`).

By hand:

1. Reset the design (`rst_n` low, then high).
2. Write the program with IMEM_WR (header 0xC000, then the start address), then its configuration with REG_WR. `asm.py` produces both from one source file.
3. Write CTRL: reset and enable the SM together.
4. Exchange data with TX_PUSH and RX_POP; poll STATUS or use HOST_IRQ.
5. Clear the enable bit before loading a new program.

Reset clears every register, not the memories: the instruction memory keeps whatever it held (nothing defined at power-up) and the FIFOs restart empty. When the design is deselected it is powered down, so after selecting it again, reset it and load the program again.

Echo loop (`pull block`, `mov isr, osr`, `push block`): every TX word comes back on RX.

```
0xC000  0x0000 0xC070 0x8085 0xC050   IMEM_WR from address 0: the three instructions
0x4001  0x0200                        REG_WR WRAP: wrap_top = 2
0x4020  0x0011                        REG_WR CTRL: reset and enable the SM
0x8000  0x1234                        TX_PUSH
0xA001  0x0000                        RX_POP of 1 word: MISO returns 0x1234
```

If the delay lines disappoint, write 0 to the placers' gain (`TICK_CFG[15:6]`): every edge then leaves on its clock's edge and the chip works as a clocked one.

The chip's model runs in a browser, with the examples below: https://theotacconi.github.io/ticksplitter/

To see time as data, load `programs/uart/uart_tx.asm` on pin 0 and push bytes: each edge falls 434.03 clocks after the one before, measured with a logic analyzer over many bytes, with no drift against the clock.

To see time measured, load `programs/skew/skew.asm` and feed pins 5 and 4 (`uio[5]`, `uio[4]`) from one edge, pin 4 through the path to time (a cable, a device): each word returned carries the delay of one edge in ticks (the program's header has the format); subtract the reading with both pins wired alike. `board/DEMO.md` shows this and three other demos on the FPGA build, with every wire in `fpga/tang_nano_20k/WIRING.md`.

## External hardware

- An SPI master to load and run programs.
- Pull-up resistors (e.g. 4.7 kOhm) on any `uio` pin used as an open-drain bus (I2C, 1-Wire, SWD). A slowly rising line can cross the input threshold more than once, and a timed input records every crossing: keep pull-ups strong and wires short.
- Pins 11-15 read `ui_in[3..7]`. On the demo board these also reach the RP2350 and the input DIP switches: its firmware leaves them undriven, the switches stay off, and external signals come in through the input Pmod.
- Whatever the chosen protocol talks to: a UART adapter, SPI / I2C peripherals, a USB low-speed device, 10BASE-T magnetics, a CAN or LIN transceiver, ...
