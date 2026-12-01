# The demos' external parts on the Tiny Tapeout demo board

The chip's pins 0-7 are `uio[0..7]`, on the demo board's bidirectional Pmod. Tiny Tapeout's
Pmods carry bits 0-3 on Pmod pins 1-4 and bits 4-7 on pins 7-10; pins 5 and 11 are GND, 6 and
12 are 3V3. Check it against the demo board's silkscreen before the first wire: this file was
written before the silicon, from the FPGA demo (`fpga/tang_nano_20k/WIRING.md`), where every
part below was tested with the same programs.

```
 Pmod (uio)   pin 1  2  3  4  5    6           pin 7  8  9  10  11   12
              uio 0  1  2  3  GND  3V3         uio 4  5  6  7   GND  3V3
```

| Demo | Program | Chip pin | Pmod pin | Part | Tested on |
|---|---|---|---|---|---|
| WS2812 ring | `ws2812.asm` | uio 0, DI | 1 | 330 Ω in series; the ring's supply from 5 V through a 1N4007 (stripe towards the ring: about 4.3 V, where the LEDs read 3.3 V data), GND shared | FPGA |
| IR receiver | `nec_rx.asm` | uio 1 | 2 | none (a KY-022 module: 3V3, GND, its output) | FPGA |
| I2C | `i2c_master.asm`, `i2c_target.asm` | uio 6 SCL, uio 7 SDA | 9, 10 | about 4.7 kΩ from each to 3V3 | FPGA, against a Pico |
| Cable delay | `skew.asm` | uio 5 (A), uio 4 (B) | 8, 7 | one edge to uio 5 directly and, through 50 Ω (two 100 Ω side by side), into the cable, whose far end goes to uio 4 alone; the shield to GND at both ends | FPGA |
| USB low speed | `usb_dev.asm` | uio 6 D-, uio 7 D+ | 9, 10 | about 50 Ω in series in each; 1.5 kΩ from D- to 3V3; GND to the cable's black wire; the cable's red 5 V wire to nothing | FPGA, a PC enumerated it |
| 10BASE-T link | `eth_tx.asm` | uio 6 TD+, uio 7 TD- | 9, 10 | about 50 Ω in series in each; no ground (the PC's port is transformer coupled) | FPGA, a PC brought its link up |

USB, the cable's side:

```
 USB-A plug                         Pmod
 white  D- ──────┬──── 50 Ω ──────  pin 9   (uio 6)
                 └──── 1.5 kΩ ────  pin 12  (3V3)
 green  D+ ─────────── 50 Ω ──────  pin 10  (uio 7)
 black  GND ──────────────────────  pin 11  (GND)
 red    5 V    not connected
```

- On the FPGA, D+ also needed 10 kΩ to GND against the FPGA pin's own weak pull-up. Fit it on
  the demo board only if `PINS_IN` bit 7 reads 1 with the USB cable out.
- Only one of the USB, Ethernet and I2C demos at a time: they share uio 6 and 7.
- Every pin is 3.3 V: nothing at 5 V goes to the Pmod. The IR module runs from 3V3 for this
  reason: its output is at its supply.
