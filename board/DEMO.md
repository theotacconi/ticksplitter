# The demo, explained

The video: [youtu.be/clk2Zd6cd1s](https://youtu.be/clk2Zd6cd1s) (4 min 44 s).

Ticksplitter is a small programmable engine for signals: it reads them, writes them and
measures them, and it does all three in **ticks of 1/256 of its clock**. Its programs don't
say "wait 3 clock cycles", they say "put this edge at that instant", down to the tick.

In the video it runs on a **Tang Nano 20K** FPGA at 27 MHz, the same design that goes to
silicon on Tiny Tapeout. A clock cycle there is 37 ns, so a tick is **145 ps**.

One difference matters for what follows. The FPGA build **measures** input edges in ticks, with
delay lines made of the FPGA's carry chains, but it does not **place** output edges between
clocks: its output stage passes the clock's edge. Output placement in ticks is the chip's, shown
in gate-level simulation of the hardened design, not on this board.

A **Raspberry Pi Pico 2 W** plays two roles. It is the **host**: the PC talks to the Pico over
USB, and the Pico talks to the chip over SPI, loading its programs and reading what it
measured. In three of the six demos it is also the **device the chip tests**.

Everything is live. `board/show.py` runs each demo on the board and streams what the chip
measures to a page, while a webcam films the board. The video puts the two side by side,
replayed in sync: what you read on the right is what the chip measured at that instant on the
left. Nothing is staged.

## 1. An infrared remote

**What happens.** You press a key on a cheap infrared remote. The infrared receiver turns the
light into a signal on Tang Nano pin 28. The chip decodes the key, and the 12 LEDs of the ring
change: digits light that many LEDs, arrows turn and dim them, `*`, `#` and `OK` change the
colour.

**What it shows.** The chip reads one protocol and writes another, both defined by **time**,
with small programs and nothing else.

**The protocol in.** A remote doesn't send "the key 5". It sends bursts of infrared light, and
the information is in **how long** the gaps between them are. In the NEC protocol a frame
starts with a 9 ms burst and a 4.5 ms gap; then 32 bits follow, each a 0.56 ms burst and a gap
of 0.56 ms for a `0` or 1.69 ms for a `1`. The 32 bits are an address, its inverse, a command
and its inverse: if a bit flipped on the way, the inverse doesn't match and the frame is
thrown away.

So, to decode it, the chip has to measure the time between edges. That's what
`programs/nec/nec_rx.asm` does: it waits for each edge, timestamps it, and compares the time
since the previous one against a threshold. A `0` or a `1`, edge after edge.

**The protocol out.** A WS2812 LED reads its colour from a single wire at 800 kHz: every bit
lasts 1.25 µs, and the bit's value is **how long** the line stays high, 0.4 µs for a `0` or
0.8 µs for a `1`. Each LED takes 24 bits (green, red, blue) and passes the rest down the
chain. `programs/ws2812/ws2812.asm` places each edge at its instant: the whole ring is
288 bits, 0.36 ms.

**One state machine for both.** The chip has a single state machine, the processor that runs
these programs. So after each key the host swaps the ring's program in, sends the colours, and
swaps the receiver back. The LEDs take 0.36 ms of that; loading the programs over SPI from
Python takes the rest, about 70 ms. A key pressed in those 70 ms is lost. In the take 75 keys
arrived, every frame's check right.

## 2. A cable, and heat

**What happens.** The Pico sends edges down a wire. The wire splits: one branch goes straight to
Tang Nano pin 41, the other goes through 3.89 m of coaxial cable to pin 31. The chip timestamps
every edge on both pins and computes the difference. Meanwhile a hair dryer warms the board.

**What it shows.** With a clock of 37 ns, the chip measures a delay of **21.11 ns**, steady
within **0.02 ns**, while the board warms up.

**How can a 37 ns clock measure 0.02 ns?** With a **delay line**. Each timed input feeds a
chain of tiny delays, the taps, about 0.1 ns each. An edge runs down the chain, and when the
clock ticks the whole chain is frozen: counting how far the edge got tells how long before the
tick it arrived. That's the time inside a clock cycle, in taps. One edge gives about a tap of
precision; averaging thousands of them, arriving at every phase of the clock, gives far
better.

**The zero.** Pins 41 and 31 don't have identical paths inside the FPGA. Before the cable goes
in, a short wire takes its place and `board/cable.py zero` measures that difference. Every
delay after it is past this zero, so what's left is the cable.

**The speed of light in a cable.** 3.89 m in 21.11 ns is 0.61 times the speed of light. Signals
in a coaxial cable travel slower than in vacuum because of the insulation around the centre
conductor. 0.61 is a little below the 0.66 usually quoted for RG58. An earlier session gave the
same cable 21.06 ns, within 0.1 ns over three runs and with the cable turned round: the
difference is most likely the cable's, not the measurement's.

**The heat.** Taps are transistors, and warm transistors are slower. As the board warms, each
tap takes longer, and fewer fit in a clock cycle. The chip keeps a **reference line**, a delay
line fed by its own clock, that counts all the time how many taps one clock holds. In the
video it falls from **350 to 320** (−8.6 %): a thermometer, without degrees. Meanwhile the
cable's delay doesn't move: 21.109 ns before the heat, 21.114 ns during, 21.096 ns after.

**What it doesn't show.** The chip converts taps to time with the reference line, so a slower
line still gives the right time: that's the *correction*. You might think the steady delay
proves it, but it doesn't, at least not on its own. The cable's edges come from the Pico's
clock, so they land at every phase of the chip's clock, and over all phases even a wrong scale
averages out of the mean. We tried to prove the correction directly (`board/correction.py`):
raw tap counts, converted with the live reference and with one frozen at the start. The two
conversions parted as the scale predicts (0.85 ns), but on the FPGA the live one didn't hold
either. Most likely its taps are uneven, and warmer, the edges land on different ones. So the video claims what it
measured: the measurement stays steady while the board heats up.

## 3. How long a Pico takes to answer

**What happens.** The chip raises Tang Nano pin 29, wired to the Pico's GP1. On the Pico, a PIO
state machine (the Pico's own small engine for signals) copies GP1 to GP8 on every cycle of its
clock, with a one-instruction program: `mov pins, pins`. GP8 comes back to the chip on pin 41.
The chip timestamps its own edge (it reads its own pin) and the answer, thousands of times, and
draws a histogram.

**What it shows.** Timing a device from outside, edge by edge, the chip sees details of how
it works inside, a few nanoseconds wide.

**What "details inside the Pico" means.** Two things shape the answer, and the histogram shows
both:

- **The synchronizer.** An input pin can change at any instant, also right when the Pico's
  clock samples it. A flip-flop caught mid-change can hang between `0` and `1` for a while
  (it's called *metastability*). So every input of the Pico goes through two flip-flops in a
  row before anything reads it: by the second one, the value has settled. That safety costs two
  cycles of its 150 MHz clock, 13.3 ns. The Pico can bypass it: in the video, with the
  synchronizer bypassed, the answer comes **14.6 ns sooner** (34.9 ns, then 20.3 ns). The
  chip measured, from outside, two flip-flops inside the Pico.
- **The PIO's clock.** The copy happens once per PIO cycle. An edge that arrives just after a
  copy waits a whole cycle for the next. The two boards' clocks are unrelated, so the edges
  arrive at every phase of the Pico's clock, and the answers spread over **one PIO cycle**.
  At 150 MHz that's 6.7 ns wide; slow the PIO to 30 MHz and the spread grows to 34.4 ns, about
  one of its 33.3 ns cycles.

The tall spikes in the histograms are most likely not the Pico's but the FPGA's: the taps of
its delay lines are not all the same length, so some instants collect more answers than
others.

## 4. How far off a UART can be

**What happens.** The chip sends bytes to the Pico's UART (its serial port, on GP1) at
921600 baud, then a little faster and a little slower, 256 bytes at each speed, and counts the
bytes the Pico reads wrong.

**What it shows.** The chip makes signals whose timing it sets in fine steps, to find how much
error another device tolerates.

**Why a UART tolerates error at all.** A UART has no clock wire. The receiver sees the start of
a byte (the *start bit*, a falling edge), then samples each bit in its middle by its own clock,
trusting both sides to run at the same speed. If the sender is a bit fast or slow, the samples
drift towards the bit edges. After 9.5 bits (the last sample, in the stop bit) they fall off
the bit, and the byte is wrong.

**The steps.** The chip's bit is a number of ticks, so the sweep sets the baud in fine steps; it
goes from −7 % to +7 % in steps of 0.25 %. On the FPGA each edge then lands on the 37 ns clock,
up to one clock (3.4 % of a bit) from its place; at the receiver's last sample, 9.5 bits after the
start, that is 0.36 % of the baud. So the window's ends are known to about 0.4 %, not finer.

**The result.** The Pico reads every byte from **−5.40 % to +3.83 %** of its baud. Two details:

- The Pico doesn't run at 921600 either. Its UART divides a 48 MHz clock, and the nearest it
  gets is 923077 baud. The window above is relative to that real baud.
- The window is not centred. If the Pico sampled each bit exactly in its middle, it would
  tolerate as much fast as slow. The offset says it samples about **0.07 bit late**, about one
  of the 16 ticks its UART counts per bit: it finds the start bit's edge up to a tick late. A
  faster sender ends the stop bit before that late sample, so the fast side gives way first,
  and gently: only the bytes whose start it found late fail.

## 5. A PC's USB port

The chip becomes a **low-speed USB device**: a cut USB cable goes from a port of the PC to two
pins of the Tang Nano (wiring: [WIRING.md, section 6](../fpga/tang_nano_20k/WIRING.md)), and
`python3 board/usb_device.py` loads `usb_dev.asm` on the one SM. Plug the cable in and Linux
enumerates it like any device: the script prints each request as it arrives, and
`lsusb -d 1209:0001 -v` shows "Ticksplitter", "Low-speed USB device on one state machine".

The split is the one USB itself suggests. Everything with a deadline happens in the chip: NRZI,
bit stuffing, the CRC16 of each data packet, and the ACK, NAK or data answer within 7.5 bit times
of the PC's packet (at 27 MHz a bit is exactly 18 clocks). What can wait milliseconds happens on
the PC through the Pico: parsing the control requests and choosing the descriptors, which the
chip NAKs the PC for until they are loaded. The first enumeration is in
[captures/usb_enumeration.txt](captures/usb_enumeration.txt).

In the video the page shows three things in sync with the webcam: each control request as the
chip receives it, timed from the first; the PC kernel's own lines about the new device
(`journalctl -k`); and what `lsusb` then reports. `board/show.py` runs it as its `usb` demo.

## 6. A PC's Ethernet port

The same idea with Ethernet: `python3 board/ethernet_link.py` loads `eth_tx.asm`, which, idle,
sends a 10BASE-T link pulse every 16 ms; one pair of a cut Ethernet cable goes to two pins of the
Tang Nano through 50 Ω each ([WIRING.md, section 7](../fpga/tang_nano_20k/WIRING.md)). A PC's port
reports the link up at 10 Mbit/s, half duplex, and down within a second of the program stopping
([captures/ethernet_link.txt](captures/ethernet_link.txt)). Sending frames needs the chip's 50 MHz:
at 27 MHz a bit is 2.7 clocks, under what the PAU needs.

A link pulse is 100 ns: 2.7 clocks at 27 MHz. The FPGA build places no output edge between
clocks (its `tick_out` is a pass-through), so here the pulse is 2 or 3 clocks long; the PC
accepts it. On the chip the same program puts both edges where it says, to the tick. In the video `board/show.py`'s `ethernet` demo turns the pulses on for 12 s and off for 8,
three times, and the page shows them beside the carrier the PC's port reports (from
`/sys/class/net`, its speed from `ethtool`). The port there is a USB Ethernet adapter (ASIX
AX88179A): the laptop's own Realtek ports, which linked in the afternoon, no longer did by the
evening. The link came up within 1.7 s of the first pulse and went down within 0.3 s of the
last, every time. Before the USB and Ethernet demos the video shows each cable, photographed.

## After the video

Two more, measured on 2026-12-02 and 03 with the same board, the Pico on the peripherals wiring
and a logic analyzer on pio 0 to 7; each a script that prints its numbers and a log.

**Two protocols at once.** The chip has one state machine, but its line layer (the PAU) keeps
its own bit clock: `programs/bridge/spi_uart.asm` follows the Pico's SPI clock while the PAU sends
each byte as a UART frame, and `uart_spi.asm` receives UART frames on the PAU while the program
is an SPI master. `python3 board/bridge.py`: the Pico's SPI controller in, its UART out, at 250 to
889 kHz and 115200 baud to 3 Mbaud; the Pico's UART in, the SPI read by the analyzer with sigrok's
decoder. Every byte through, 12 trials of 12 ([captures/bridge.txt](captures/bridge.txt)).

**The input corrected from the host.** The FPGA's carry-chain taps are uneven: read with the
chip's own conversion, the input's error depends on where in the clock the edge falls, 25 ticks
peak to peak (3.6 ns). `python3 board/density.py` puts the chip in raw mode, where it reports
each edge's tap code, and builds a table from how often each code comes up over edges at every
phase (the Pico's PIO): the code density test. On edges not used to build it, the error went to
13 to 14 ticks peak to peak and its spread from 1.23 to 0.61 ns. What is left is one code, tap
74 of every line, 13 to 16 ticks wide: a table cannot split a code
([captures/density.txt](captures/density.txt), figure
[docs/figures/density_inl.svg](../docs/figures/density_inl.svg)). It is how the silicon's lines
will be calibrated too: raw codes and a table on the host, no new hardware.

## The numbers

| Demo | Measured |
|---|---|
| Remote | 75 keys in the take, every frame's check right |
| Cable | 21.11 ns for 3.89 m of RG58 (0.61 c), within 0.02 ns while the delay lines slowed 8.6 % |
| Latency | 34.9 ns; 20.3 ns with the synchronizer bypassed; spread 34.4 ns at a 30 MHz PIO |
| UART margin | −5.40 % to +3.83 % of the real baud (923077), sampling 0.07 bit late |
| USB | enumerated by Linux in 0.35 s: 9 control requests, address 11, configuration 1, "Ticksplitter" in `lsusb`; the same on each replug |
| Ethernet | a PC's 10BASE-T link up within 1.7 s of the first link pulse, down within 0.3 s of the last; three times out of three |
| Bridges | UART to SPI and SPI to UART on one SM: 12 trials of 12, every byte, up to 3 Mbaud |
| Code density | input INL 25 to 14 ticks peak to peak, single-shot spread 1.23 to 0.61 ns |

## Run it yourself

**Parts.** A Tang Nano 20K, a Raspberry Pi Pico 2 W, an infrared receiver
module (KY-022) and an NEC remote, a ring of 12 WS2812 LEDs, a 1N4007 diode, a
330 Ω resistor, two 100 Ω resistors, about 4 m of RG58 coaxial cable with a male jumper pin
soldered to the centre conductor and to the shield at each end, a breadboard and jumper wires.

**Wiring.** Every wire, with drawings: [fpga/tang_nano_20k/WIRING.md](../fpga/tang_nano_20k/WIRING.md).
Its last table lists every wire of this demo in one place.

**Software.** From the repository's root, with both boards on USB:

1. MicroPython on the Pico, then the bridge: `mpremote cp board/pico/main.py :main.py + reset`
   ([board/README.md](README.md), Setup).
2. The chip on the FPGA: `fpga/tang_nano_20k/build.sh load`.
3. Check the bridge: `python3 board/bringup.py`, every line `ok`.
4. The cable's zero, with a short wire in the cable's place: `python3 board/cable.py zero`.
   Then the cable back in.
5. The show: `python3 board/show.py --cable-m 3.89`, and open http://localhost:8000 in Chrome.
   Keys `1` to `4` start the demos (cable, latency, margin, remote), `0` stops, `r` turns the webcam's picture, `[` and `]`
   focus it.

Each demo also runs on its own, printing its numbers: `board/cable.py measure`,
`board/latency.py`, `board/margin.py`.
