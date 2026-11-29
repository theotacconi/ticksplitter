# Wiring the Tang Nano 20K

How to connect the boards, step by step. Five groups of wires, each optional except the
first:

1. [The bridge](#1-the-bridge-pico-to-tang-nano): the Raspberry Pi Pico talks to the chip
   on the FPGA. Always needed.
2. [The logic analyzer](#2-the-logic-analyzer): records the chip's pins.
3. [The demo parts](#3-the-demo-parts): an infrared receiver and a ring of WS2812 LEDs.
4. [The timing demos](#4-the-timing-demos): two wires between the Pico and the chip, whose
   edges the chip times.
5. [A cable](#5-a-cable): a coaxial cable whose delay the chip measures.

Every wire of the demo video ([board/DEMO.md](../../board/DEMO.md)) is in
[one table](#every-wire-of-the-demo) at the end.

The drawings are made by `python3 fpga/tang_nano_20k/wiring.py`.

## Before you start

- **Unplug both USB cables while you wire.** Plug them back in only when every wire is in place.
- **Only 3.3 V on the FPGA's pins.** 5 V on any of them can damage the FPGA.
- **One ground for everything.** Every board and part shares its GND with the others; without
  it the signals have no reference and nothing works, or works by chance.
- **Leave the Tang Nano's LCD connector empty.** The chip's pins are shared with it.
- **Short jumpers**, 10-20 cm, especially for the five SPI wires.
- **Find the pins by number.** The Pico's pins are numbered 1 to 40 (pin 1 is next to the USB
  connector, on the left with the board seen from the top). The Tang Nano's header pins are
  named by the FPGA's pin number, printed next to each one on the board; Sipeed's pinout
  drawing of the Tang Nano 20K shows them too. Its two headers are J5 and J6.

## 1. The bridge: Pico to Tang Nano

Six wires. Each board takes power from its own USB cable: do not connect any power pin
between them, only the signals and ground.

![Pico to Tang Nano 20K](wiring_bridge.svg)

| Wire | Pico pin | Pico name | Tang Nano pin | Header | Way |
|---|---|---|---|---|---|
| SCLK, the clock | 4 | GP2 | 73 | J6 | Pico → Tang |
| MOSI, data to the chip | 5 | GP3 | 74 | J6 | Pico → Tang |
| MISO, data from the chip | 6 | GP4 | 75 | J6 | Tang → Pico |
| CS_N, chip select | 7 | GP5 | 76 | J5 | Pico → Tang |
| HOST_IRQ, the chip asks for attention | 9 | GP6 | 86 | J5 | Tang → Pico |
| GND | 3 (or 8, 38) | GND | any GND | J5 or J6 | — |

Then, with both USB cables plugged into the PC:

1. Load the FPGA: `fpga/tang_nano_20k/build.sh load`. LED 5 of the Tang Nano blinks slowly:
   the design is running.
2. Check the wires: `python3 board/bringup.py`. Every line says `ok`. A `FAIL` names the part
   that is wrong: `id` is MISO, SCLK or CS_N (or the FPGA not loaded), `lines` a loose MOSI or
   MISO wire, `irq` the HOST_IRQ wire.

The Pico's setup (MicroPython and its program) is in [board/README.md](../../board/README.md).

## 2. The logic analyzer

The chip's eight pins, `pio 0` to `pio 7`, are these Tang Nano pins:

| Chip pin | pio 0 | pio 1 | pio 2 | pio 3 | pio 4 | pio 5 | pio 6 | pio 7 |
|---|---|---|---|---|---|---|---|---|
| Tang Nano pin | 27 | 28 | 29 | 30 | 31 | 41 | 42 | 48 |
| Header | J6 | J6 | J6 | J6 | J6 | J5 | J5 | J5 |

Connect the analyzer's channel D0 to pio 0, D1 to pio 1 and so on, and **its GND to a GND pin**
of the Tang Nano. A part on a pin (such as the IR receiver) and the analyzer's probe can share
the pin: the probe only listens.

## 3. The demo parts

The LED ring on pio 0, the infrared receiver on pio 1. Both take power from the Pico, which
has a 3.3 V output and the USB's 5 V. The bridge stays wired as in step 1.

![The demo parts](wiring_demo.svg)

**Infrared receiver** (KY-022, three pins):

| Receiver pin | Goes to |
|---|---|
| `−` | Pico pin 38, GND |
| `+` | Pico pin 36, 3V3(OUT) |
| `S`, the signal | Tang Nano pin 28, pio 1 |

Power it from **3.3 V, never 5 V**: its signal comes out at its supply voltage, and 5 V on
pin 28 would damage the FPGA. Its LED blinks when it receives a remote's key.

**WS2812 ring** (pads 5V, GND, DI, DO; DO stays free):

| Ring pad | Goes to |
|---|---|
| 5V | Pico pin 40, VBUS (5 V from USB), through the 1N4007 diode |
| GND | Pico pin 38, GND |
| DI, data in | Tang Nano pin 27, pio 0, through the 330 Ω resistor |

- **The diode** has a stripe on one end: the stripe goes **towards the ring**. It lowers the
  ring's supply to about 4.3 V; at that voltage the LEDs read the FPGA's 3.3 V data reliably
  (at 5 V they need about 3.5 V). Turned the other way, the ring gets no power.
- **The resistor** goes either way round. It protects the first LED's input from ringing on
  the wire.
- **Keep the colours dim** in the programs: 12 LEDs at full white draw about 0.7 A, more than a
  USB port gives.

Wrong colours or flickering LEDs: a shorter DI wire, the ground shared, the diode's stripe.

## 4. The timing demos

Two wires, besides the bridge's: the chip drives one and times the other's edges.

![The timing demos](wiring_timing.svg)

| Wire | Tang Nano pin | Pico pin | Way | Used by |
|---|---|---|---|---|
| The edge | 29, pio 2 | 2, GP1 | Tang → Pico | `board/latency.py`, `board/margin.py` |
| The answer | 41, pio 5 | 11, GP8 | Pico → Tang | `board/latency.py`, `board/baud.py`, `board/cable.py` |

`latency.py` has the Pico copy GP1 to GP8 and times each answer. `margin.py` sends UART bytes
to GP1, UART0's receive pin, at bauds a little off. `baud.py` times the Pico's
UART on GP8. `cable.py` times GP8 twice, on pio 5 and through a cable on pio 4 (pin 31).

## 5. A cable

GP8 goes to a breadboard row, A. From A a short wire goes to pin 41 (pio 5), and two 100 Ω
resistors side by side go to a second row, B. B feeds the cable; the cable's far end goes to
pin 31 (pio 4) and nothing else. The chip sees each edge twice: on pin 41 at once, on pin 31
after the cable.

![A cable](wiring_cable.svg)

| From | To | What |
|---|---|---|
| Pico pin 11, GP8 | row A | the edge |
| row A | Tang Nano pin 41, pio 5 | a short wire: the edge as it leaves |
| row A | row B | two 100 Ω resistors side by side: 50 Ω |
| row B | the cable's centre conductor, near end | the edge into the cable |
| the cable's centre conductor, far end | Tang Nano pin 31, pio 4 | the edge after the cable |
| the cable's shield, both ends | GND | |

- **The resistors** match the cable: a coaxial cable such as RG58 is 50 Ω, and two 100 Ω side
  by side make 50 Ω. Without them the edge bounces back and forth along the cable (it rings),
  and the chip sees extra edges. A twisted pair takes 100 Ω, one resistor.
- **The far end stays open**: only pin 31 on it. The edge reflects there, comes back, and the
  resistor absorbs it.
- **The zero**: before the first measurement, put a short wire from row B to pin 31 in the
  cable's place and run `python3 board/cable.py zero`. It measures what the two pins' own
  paths differ by; every delay after it is past this zero.
- **Soldering**: the cable's centre conductor and its shield each to a jumper with a male pin,
  at both ends; tape or heat shrink over the joints so the shield cannot touch the centre.

## 6. A USB device

The chip becomes a low-speed USB device that the PC enumerates: `lsusb` lists it as
"Ticksplitter". Cut a USB-A cable (or use a USB-A plug breakout); inside are four wires.

| Wire | From | Through | To |
|---|---|---|---|
| D- | the cable's white wire | about 50 Ω (two 100 Ω side by side) | Tang Nano pin 42, pio 6 |
| D+ | the cable's green wire | about 50 Ω (two 100 Ω side by side) | Tang Nano pin 48, pio 7 |
| the pull-up | D-, on the cable's side | 1.5 kΩ (1 kΩ works too) | a Tang Nano 3V3 pin |
| the pull-down | D+, on the cable's side | 10 kΩ | GND |
| ground | the cable's black wire | | a GND pin |
| 5 V | the cable's red wire | | **nothing**: tape it off |

<img src="photo_usb_cable.jpg" alt="The cut USB cable of the demo: white, green and black wires joined to jumpers, the red one cut short" width="300">

- **1.5 kΩ on D-** is what tells the PC "a low-speed device is here". **10 kΩ on D+** holds D+
  low against the FPGA pin's own pull-up.
- **Each joint of a cut cable**: the conductor is often copper tinsel on a textile core, with
  textile filler beside it; cut the filler, twist the tinsel around a jumper's pin, heat-shrink.
  Cheap cables do not always keep the colors: a continuity tester settles which wire is which.
- **Start `python3 board/usb_device.py`, then plug the cable into the PC**, into a port of the
  PC itself, not a hub with a USB keyboard or mouse on it. The script prints each request as
  the PC sends it; then `lsusb -d 1209:0001 -v` shows the device, and `dmesg` the PC's view.
- `python3 board/usb_device.py --echo` (pyusb, as root or with a udev rule) also sends 12
  bytes from the PC through the chip and reads them back.

Nothing on the PC side: `dmesg` shows it. "Cannot enable. Maybe the USB cable is bad?": D- is
not pulled up to 3.3 V; `PINS_IN` bit 6 reads 0 with the cable in (1 without it, from the FPGA's
own weak pull-up), so the 1.5 kΩ does not reach a 3.3 V supply. "device descriptor read/64,
error -71": the wires, the ground. "-110" (timeout): the script was not running when the cable
went in; the kernel retries, and the retry finds it running. The first enumeration on this board
is in [board/captures/usb_enumeration.txt](../../board/captures/usb_enumeration.txt).

## 7. An Ethernet link

The chip sends 10BASE-T link pulses, and a PC's Ethernet port brings its link up on them:
`ethtool` reports 10 Mbit/s, half duplex. Cut an Ethernet cable, keeping its plug; inside are four
twisted pairs. Only the board's 50 Ω pairs of section 6 stay: take out the USB wires, the 1.5 kΩ
and the 10 kΩ.

| Wire | Through | To |
|---|---|---|
| white-green (TD+) | about 50 Ω (two 100 Ω side by side) | Tang Nano pin 42, pio 6 |
| green (TD-) | about 50 Ω (two 100 Ω side by side) | Tang Nano pin 48, pio 7 |
| every other wire | | **nothing**: cut short, insulated |

<img src="photo_ethernet_cable.jpg" alt="The cut Ethernet cable of the demo: white-green and green soldered to two jumpers" width="420">

- **No ground**: the PC's port is transformer coupled. Idle, the program holds both pins low, so
  no current flows through the transformer.
- **Start `python3 board/ethernet_link.py`, then plug the cable into a free Ethernet port of the
  PC** (not the one carrying the network). The script watches the PC's wired ports and prints
  when one reports carrier, with its speed and duplex; `dmesg` shows "Link is Up - 10Mbps/Half".
- **No link**: try the orange pair (white-orange and orange) in the same places. A port without
  automatic MDI-X receives on only one of the two, depending on how the plug is wired.
- **Still no link: try another port, of another make.** On this board the laptop's Realtek ports
  linked in the afternoon and stopped linking hours later, even after a reboot; a USB Ethernet
  adapter (ASIX AX88179A) on the same cable linked at once, and is the one in the video.
- **Patch cable wires are stranded**: twisted onto a jumper's pin they lose contact; solder them.

## Every wire of the demo

The bridge, the demo parts, the timing wires and the cable, as in the demo video. Ground is one
net: every GND below may be any GND pin of the Pico or the Tang Nano, or a breadboard's ground
rail joined to them.

| From | Through | To | Group |
|---|---|---|---|
| Pico pin 4, GP2 | | Tang Nano 73 (J6) | bridge: SCLK |
| Pico pin 5, GP3 | | Tang Nano 74 (J6) | bridge: MOSI |
| Tang Nano 75 (J6) | | Pico pin 6, GP4 | bridge: MISO |
| Pico pin 7, GP5 | | Tang Nano 76 (J5) | bridge: CS_N |
| Tang Nano 86 (J5) | | Pico pin 9, GP6 | bridge: HOST_IRQ |
| Pico pin 3, GND | | Tang Nano GND | bridge: ground |
| Pico pin 36, 3V3(OUT) | | IR receiver `+` | IR receiver: 3.3 V, never 5 V |
| Pico pin 38, GND | | IR receiver `−` | IR receiver |
| IR receiver `S` | | Tang Nano 28 (J6), pio 1 | IR receiver: the line |
| Pico pin 40, VBUS | 1N4007, stripe towards the ring | ring 5V | ring |
| Pico pin 38, GND | | ring GND | ring |
| Tang Nano 27 (J6), pio 0 | 330 Ω | ring DI | ring: the data |
| Tang Nano 29 (J6), pio 2 | | Pico pin 2, GP1 | latency, margin |
| Pico pin 11, GP8 | | row A | latency, cable |
| row A | | Tang Nano 41 (J5), pio 5 | latency, cable: channel A |
| row A | 2 × 100 Ω side by side | row B | cable |
| row B | the cable, 3.89 m of RG58 | Tang Nano 31 (J6), pio 4 | cable: channel B |
| the cable's shield, both ends | | GND | cable |

Without the cable, latency and margin need only the bridge and the two timing wires; the remote
needs only the bridge and the demo parts.

## Checklist

- [ ] Both USB cables unplugged while wiring.
- [ ] Six bridge wires, ground included; no power pin between the Pico and the Tang Nano.
- [ ] LCD connector empty.
- [ ] Nothing at 5 V on a Tang Nano pin: the IR receiver on 3.3 V, the ring's 5 V only to
      the ring.
- [ ] The diode's stripe towards the ring.
- [ ] A breadboard's power rails can be split in the middle: bridge the halves you use.
- [ ] The analyzer's GND on a GND pin.
- [ ] The cable through 50 Ω, its far end only on pin 31, its shield on GND at both ends.
- [ ] Ethernet: one pair through 50 Ω each, no ground, nothing else of section 6 left in.
- [ ] USB: 1.5 kΩ D- to the Tang Nano's 3V3, 10 kΩ D+ to GND, the 5 V wire not connected, the script started before plugging.
- [ ] `build.sh load`, LED 5 blinking, then `bringup.py` all `ok`.
