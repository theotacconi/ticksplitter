# Task: aud, a Renesas AUD branch-trace output

Role: the transmitter, a target that reports branch destinations on its Advanced User Debugger
port.

## Pins

- pin 0: AUDCK, output.
- pin 1: nAUDSYNC, output.
- pins 2, 3, 4, 5: AUDATA0, AUDATA1, AUDATA2, AUDATA3, outputs.

## Host interface

Each message is three words: the number of address nibbles to send (1, 2, 4 or 8), then the
32-bit destination address, high word first. The program sends nothing to the host.

## Format

The receiver samples nAUDSYNC and AUDATA[3:0] on AUDCK's rising edges.

- A message is one cycle with nAUDSYNC high and AUDATA = the command nibble (0x8 for 1 nibble,
  0x9 for 2, 0xA for 4, 0xB for 8), then the address's low nibbles, least significant first, one
  per cycle with nAUDSYNC low. The receiver keeps the previous address's other bits.
- In every other cycle, nAUDSYNC high and AUDATA = 0x3 (idle). A message ends when nAUDSYNC
  is high again.

## Timing

The decoder imposes no rate and there is no common one: Renesas parts derive AUDCK from their
own clocks. This card fixes 10 MHz.

- AUDCK runs continuously from the program's start, every period within 1 % of 100 ns, high and
  low each at least 40 ns.
- nAUDSYNC and AUDATA settle at least 10 ns before each rising edge of AUDCK and hold at least
  10 ns after it.
- Messages queued back to back follow each other with no idle cycle between them.

## Judges

sigrok's `aud` decoder: its destination address annotations must be, in order, the addresses the
host's messages produce (the previous address with its low nibbles replaced). The timing above
is checked on the pins.
