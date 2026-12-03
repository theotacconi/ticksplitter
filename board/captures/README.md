# Captures

Logic analyzer recordings made on 2026-11-07 and 08 with `sigrok-cli` and a Saleae Logic clone
(`fx2lafw`, 8 channels), when the Tang Nano 20K ran Ticksplitter's predecessor, openPIO (8x4 RTL,
dae4071; its programs counted clocks with CLKDIV). Each one is a sigrok session file, as
PulseView saves it. They are the learner's inputs: `test/learn/test_captures.py` checks what it
finds in each one, without a board, and it reads only the line, so which chip drove it does not
change the result. The logs (`.txt`) are of the Ticksplitter build.

The chip's clock is 27 MHz. The bridge is wired as in [README.md](../README.md), and pio 0 is
FPGA pin 27, pio 1 pin 28.

| File | Line | Analyzer | What the chip did | Learned |
|---|---|---|---|---|
| `uart_115200.sr` | pio 0 | D0, 4 MHz, 2.5 s | `uart_tx.asm` on SM 0, CLKDIV 29 + 76/256, `openPIO says hello\r\n` 10 times | async serial 8N1, 234.40 clocks a bit (115200 baud) |
| `hdlc_9600.sr` | pio 0 | D0, 1 MHz | `hdlc_tx.asm` on SM 0 and `hdlc_rx.asm` on SM 1, the same pin, CLKDIV 351 + 144/256; six frames, all received with the right CRC | NRZI, 1406.38 clocks a half-bit, stuffing after 5 ones, sync 01111110, CRC-16 0x1021, init ones, xorout ones |
| `bridge_spi.sr` | the Pico's SPI | D0 SCLK (GP2), D1 MOSI (GP3), D2 CS_N (GP5), 12 MHz, 0.2 s | `bringup.py`, all ok; 55 transactions at 1 MHz | data D1 on clock D0, mode 0, 12 samples a bit, frames while D2 is 0 |
| `nec_remote.sr` | KY-022 output on pio 0 | D0, 1 MHz, 30 s | `nec_rx.asm` on SM 0, CLKDIV 27: ten keys, address 0, commands 45 46 47 16 0d 1c 08 5a 19 1c, a repeat code after each and more on the key held | pulse distance, idle high, leader 9.06 ms + 4.39 ms, spaces 541 / 1635 us, CRC-8 0x01 (each byte's complement); 13 repeat codes ignored |
| `midea_ac_remote.sr` | KY-022 output on pio 0 | D0, 1 MHz, 20 s (2026-11-08) | nothing: a Comfee RG57H4 air conditioner remote, seven presses | pulse distance, idle high, leader 4.4 ms + 4.3 ms, spaces 520 / 1592 us; each press two frames of 48 bits 5.2 ms apart, the second inverted; spikes of 1 us in a few marks merged; no CRC (the last byte is 0x100 minus the sum of the others, LSB first) |
| `ws2812_random.sr` | pio 1, the ring's DI before the 330 ohm | D0, 24 MHz, 1 s | `ws2812.asm` on SM 0, CLKDIV 3 + 96/256, 12 LEDs of random colours (`random.Random(5)`, each 0..23) every 40 ms; sigrok's WS281x decoder reads the colours sent | pulse width, idle low, marks of 9 / 21 samples (375 / 875 ns), a long one a 1, no CRC |
| `ws2812_comet.sr` | pio 1, as above | D0, 24 MHz, 1 s | the same, a comet of 4 LEDs going round (DEMO.md), a step every 40 ms; 23 frames, 12 kinds, rotations of each other | pulse width as above, no CRC: rotations of a frame are no evidence (before 2026-11-07, a CRC-15 0x203 that fits every rotation) |

## Commands

The UART:

```
python3 board/listen.py board/captures/uart_115200.sr --channel D0 --clock-hz 27e6 --program
```

The HDLC frames:

```
python3 board/listen.py board/captures/hdlc_9600.sr --channel D0 --kind frames --program
```

The bridge's SPI:

```
python3 board/listen.py board/captures/bridge_spi.sr --channel D1 --clock-channel D0 \
    --select-channel D2 --select-pin 2 --clock-hz 12e6 --program
```

The remote. Without `--program`, the learned receiver is loaded on the board. On 2026-11-07 it
received keys 45 46 47 40 16, all with the right complements.

```
python3 board/listen.py board/captures/nec_remote.sr --channel D0 --pin 0 --lsb --program
```

The air conditioner remote:

```
python3 board/listen.py board/captures/midea_ac_remote.sr --channel D0 --pin 0 --lsb --program
```

The ring:

```
python3 board/listen.py board/captures/ws2812_random.sr --channel D0 --clock-hz 24e6 --program
```

`ethernet_link.txt` is a log too: a PC's Ethernet port bringing a 10BASE-T link up on the board's
link pulses, and down when they stop (`board/ethernet_link.py`, [board/DEMO.md](../DEMO.md), section 6).

`usb_enumeration.txt` is not a recording but a log: a PC enumerating the board as a low-speed USB
device on 2026-11-29 (`board/usb_device.py`, [board/DEMO.md](../DEMO.md), section 5), with what the
script printed, the kernel's lines and `lsusb -v`.

`bridge.txt` is a log of `board/bridge.py` (2026-12-02): `programs/bridge` on the board, two
protocols on one SM. SPI to UART, the Pico's SPI controller in and its UART out, at 250 to 889 kHz
and 115200 baud to 3 Mbaud; UART to SPI, the Pico's UART in and the SPI read by the analyzer with
sigrok's decoder. Every byte through, 12 trials of 12.

`density.txt` is a log of `board/density.py` (2026-12-03): the timed input's linearity corrected on
the host by code density, with the chip in raw mode and the Pico's PIO as the edges. On half the
bursts not used to build the table, the INL went from 25 ticks peak to peak (3.6 ns) to 13 to 14
(1.8 to 2.1 ns) and the single-shot spread from 8.5 to 4.2 ticks (1.2 ns to 0.6 ns). What is left
sits at one code, tap 74 of every line, 13 to 16 ticks wide: one code no table can split. The
figure is `docs/figures/density_inl.svg`.
