# The chip on a board

A Raspberry Pi Pico (RP2040 or RP2350) is the SPI master: the PC sends it one line per SPI
transaction over USB and it answers with the MISO words. On the PC, `Board` has the same SPI
method as the model's `Chip`, so `sim/model/host.py` and the assembler drive the hardware
unchanged (Tang Nano 20K with 1 SM, as taped out, ID `0x1154`):

```python
from board import Board, Serial
from host import Host
from asm import assemble

host = Host(Board(Serial("/dev/ttyACM0")))
host.load(0, assemble(open("programs/uart/uart_tx.asm").read()))
host.start(0b01)
host.push(0, b"hello")
```

- `pico/main.py`: the Pico firmware, MicroPython. Its protocol is in its docstring.
- `board.py`: `Serial` (the Pico's USB port, standard library only, Linux and macOS), `Board`,
  and `Model`, the same bridge over the 1-SM Python model for running without hardware.
- `bringup.py`: the first checks of a board: ID (`0x1154`) and pads, every MOSI and MISO bit,
  program memory, HOST_IRQ, 100 words through the FIFOs, and `uart_duplex` looped back on
  bidirectional pad 0 (PAU TX -> pad 0 -> channel A PAU RX). Only the bridge's wires are needed.
- `loopback.py`: single-SM protocol checks through the chip's own bidirectional pads (below).
- `listen.py`: from a logic analyzer's recording (or `--record`) to a receiver on SM 0 (below).
- `peripherals.py`: the UART, autobaud, SPI, I2C and learning programs against the Pico's own
  peripherals (below).
- `bench_check.py`: the whole bench in one line per check, before a session uses the board: the
  FPGA rebuilt if stale and loaded, bringup, every wire, the peripherals, loopback, the I2C
  pull-ups (their rise time), a timed input on every pio pin from the chip's own pad and from the
  Pico's GP8-GP15 moved in one store, the Pico's IC_SDA_HOLD.
- `test_board.py`: bring-up, loopback, listen, bridge and explain on the 1-SM model.
- `explain.py`: what the learner saw and did with a recording, step by step (the widths
  measured, the leader, each frame's bits and time, the check, the timing, the machine code);
  no board needed: `python3 board/explain.py board/captures/nec_remote.sr`.
- `captures/`: logic analyzer recordings of the Tang Nano build, what the learner finds in each
  (`test/learn/test_captures.py`).
- The demos' tools (`cable.py`, `latency.py`, `margin.py`, `ethernet_link.py`, `usb_device.py`,
  `bridge.py`, `density.py`, `correction.py`, and `show.py` to run them in front of a camera):
  [DEMO.md](DEMO.md). `pin_skew.py` and `reference_edges.py` measure the bench itself: each pio
  pin's edge against pio 0's, and the timed input's error against the Pico's PIO edges.
- On the Tiny Tapeout demo board: [POWER_ON.md](POWER_ON.md) (the first power-on, from its
  RP2350: `rp2350/`) and [PMOD.md](PMOD.md) (the demos' parts on its Pmod).

## Wiring: Pico to Tang Nano 20K

Step by step, with drawings: [fpga/tang_nano_20k/WIRING.md](../fpga/tang_nano_20k/WIRING.md).

| Signal | Pico GPIO | Pico pin | FPGA pin | Header |
|---|---|---|---|---|
| SCLK | GP2 | 4 | 73 | J6 |
| MOSI | GP3 | 5 | 74 | J6 |
| MISO | GP4 | 6 | 75 | J6 |
| CS_N | GP5 | 7 | 76 | J5 |
| HOST_IRQ | GP6 | 9 | 86 | J5 |
| GND | GND | 3 or 8 | GND | J5 / J6 |

Both boards are 3.3 V and each takes power from its own USB cable: connect only the signals
and ground. Other pins: edit the constants at the top of `pico/main.py`.

## Setup

1. MicroPython on the Pico: hold BOOTSEL while plugging it in and copy the UF2 from
   micropython.org for your board (RPI_PICO, RPI_PICO2, or the W ones: RPI_PICO_W,
   RPI_PICO2_W) to the drive that appears.
2. The bridge: `mpremote cp board/pico/main.py :main.py + reset` (`pipx install mpremote`).
   It starts at every power-up.
3. The FPGA: `fpga/tang_nano_20k/build.sh load`, or `flash` to keep it across power cycles.
   `openFPGALoader` talks to the board's USB, so it runs on the PC, not in the container.
4. `python3 board/bringup.py` (the Pico's port, `/dev/ttyACM0` by default; your user needs
   access to it, on Fedora the `dialout` group).

```
$ python3 board/bringup.py
ok    id
ok    ref
ok    lines
ok    imem
ok    irq
ok    echo
ok    uart
```

`python3 board/bringup.py --model` runs the same checks on the model. SCLK defaults to 1 MHz;
the chip takes up to `clk` / 6 (`--hz`): 4.5 MHz on the FPGA's 27 MHz, 8.3 MHz on the chip.

## The programs on the board

`loopback.py` runs single-SM protocol checks on the board with no wires but the bridge's, each
looped back through the chip's own bidirectional pads: `uart_duplex` on pad 0 at 1.69 Mbaud and
115200 baud (PAU TX -> channel A PAU RX), `spi_master` in all 4 modes with `in_base = 0` reading
back MOSI on pad 0, `can_tx` on open-drain pad 2 monitoring its own stuffed CRC-15 frames on
channel A (no bit error, no ACK on a single-node bus), and timed pulse output on pad 0 measured
back on timed input channel A. A logic analyzer on the pio pins sees every line. The checks on
pins 0 and 1 fail while the demo's infrared receiver (it drives pin 0) and ring are wired.

```
$ python3 board/loopback.py
ok    duplex
ok    spi
ok    can
ok    edges
```

`--model` runs the same checks on the 1-SM model.

## Against the Pico's own peripherals

`peripherals.py` checks the programs on SM 0 against the Pico's UART, SPI and I2C, hardware
written by Raspberry Pi and driven by MicroPython (the commands are in `pico/main.py`):

- `uart_out`: `uart_tx` into the Pico's UART1, `uart_in`: the Pico's UART1 into `uart_rx`;
  128 bytes at 9600, 115200, 1 M and 3 M baud.
- `autobaud`: the Pico's UART1 into `uart_autobaud` on pio 5 at 115200 and 1 M baud.
- `spi`: the Pico's SPI1 controller, mode 0, into `spi_target`: transfers of 1 to 32 bytes
  at 250, 500 and 900 kHz, the answers from the TX FIFO in order.
- `i2c`: `i2c_master` (open drain) against the Pico's I2C1 target, a memory of 256 bytes
  (`machine.I2CTarget`, MicroPython 1.26 or later): bytes written, read back with a repeated
  START, an absent address NACKed; at 100 and 400 kHz.
- `i2c_target`: `i2c_target` (open drain) against the Pico's I2C1 controller at 100 and 400 kHz.
- `learn`: `edges.asm` records the Pico's UART1 on pio 5, `learn.py` infers the format, and the
  generated receiver runs on SM 0.

| Signal | Pico GPIO | Pico pin | | pio | FPGA pin | The chip's program |
|---|---|---|---|---|---|---|
| SPI1 SCK | GP10 | 14 | -> | 0 | 27 | `spi_target` |
| SPI1 MOSI | GP11 | 15 | -> | 1 | 28 | `spi_target` |
| CS_N | GP13 | 17 | -> | 2 | 29 | `spi_target` |
| SPI1 MISO | GP12 | 16 | <- | 3 | 30 | `spi_target` |
| UART1 RX | GP9 | 12 | <- | 4 | 31 | `uart_tx` |
| UART1 TX | GP8 | 11 | -> | 5 | 41 | `uart_rx`, `uart_autobaud`, `edges` |
| I2C1 SCL | GP15 | 20 | <-> | 6 | 42 | `i2c_master`, `i2c_target` |
| I2C1 SDA | GP14 | 19 | <-> | 7 | 48 | `i2c_master`, `i2c_target` |

SCL and SDA each need a pull-up of about 5 kohm to the Pico's 3V3(OUT), pin 36. After the
checks the Pico's pins are inputs again; `loopback.py` and `bringup.py` drive pins 0-5
themselves, so run them with the Pico's peripherals off (after `peripherals.py`, or after a
reset of the Pico).

`wires` comes first: each wire alone, both levels, the others at the opposite level, so a
wire in the wrong hole shows by name before any protocol does. With `--sigrok` a logic
analyzer, D0-D7 on pio 0-7, records the protocol checks and sigrok's decoders must read on
the wires what each of them sent: a third implementation of each protocol, beside the chip's
and the Pico's.

## From a recording to a receiver

`listen.py` takes a recording of a line, finds its format with
[sim/learn/learn.py](../sim/learn/learn.py), writes a Ticksplitter receiver for it, loads it on
SM 0 and prints every frame it receives:

1. Record the line with a logic analyzer in PulseView (any sigrok-supported analyzer, such as
   the 8-channel 24 MHz ones) and save the session as a `.sr` file. A few frames are enough;
   a CRC is believed from about 40 bits of evidence, e.g. 4 frames with a CRC-16. One frame
   the line corrupted in the recording is spared: the CRC is learned from the others.
2. Connect the line to a `pio` pin of the board (and the analyzer's ground to the board's).
3. Run listen.py with the recording's channel and the board's pin:
   `python3 board/listen.py remote.sr --channel D1 --pin 1 --lsb` (the IR receiver of
   [WIRING.md](../fpga/tang_nano_20k/WIRING.md) is on pio 1).

A NEC remote's recording, sampled at 1 MHz and played here on the model (`--model
--clock-hz 1e6`, which a board does not need), prints:

```
learned pulses: pulse distance, idle high, spaces of 562.5 / 1687.5 clocks (a long one is a 1), leader 9000 4500, sync -, no CRC
receiver on pin 0, UNIT 6 at 1 MHz
playing the recording
  32 bits  82 7d b7 48
  32 bits  0e f1 ee 11
  ...
```

Each line is a frame: the address, its complement, the command, its complement.

- `--kind` picks the family (pulses, frames, async, clocked); by default, of pulses and
  frames, the one that explains the recording with fewer frames, else async. `--kind async`
  also takes a line with breaks (LIN, DMX). A clocked line needs `--clock-channel` (and
  `--select-channel` / `--select-pin` if it has a select); its clock goes to pin `--pin` + 1.
- `--lsb` prints each byte's first bit as its LSB (UART, NEC, HDLC); the default is MSB first
  (SPI, CAN, DALI).
- `--clock-hz` is the board's clock, which the receiver counts: 27 MHz on the Tang Nano 20K,
  50 MHz on the chip.
- `--program` prints the receiver's source and stops; `--model` plays the recording on the
  1-SM Python model's pin instead of using the board (slow: keep the recording short).
- `--record SECONDS` records `--pin` with `programs/logic/edges.asm` (resolution
  `2^(--record-unit)` ticks, default 10 = 4 clocks), learns it, and replaces `edges.asm` on
  SM 0 with the generated receiver.

Frames the recording cut at its start or end are left out of the learning. The receiver
learns the line only: request-and-answer protocols need the hand-written programs in
[programs/](../programs/).
