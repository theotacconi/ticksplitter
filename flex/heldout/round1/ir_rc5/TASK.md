# Task: ir_rc5, an RC-5 infrared remote control transmitter

Role: the transmitter (the remote control).

## Pins

- pin 0: the line an IR receiver module would output for this transmission: idle high, low while
  the carrier is on. This is what sigrok's decoder reads (its default, active low). Like a
  receiver module's output, it has a pull-up.
- pin 1: the IR LED drive: high while the LED is on. While pin 0 is low, a 36 kHz carrier with
  a duty cycle of 25 % to 33 %; while pin 0 is high, low.

## Host interface

One word per frame: bit 11 the toggle bit, bits 10..6 the address (0..31), bits 5..0 the command
(0..63), standard RC-5 (both start bits 1). The program sends nothing to the host.

## Timing (Philips RC-5)

- A frame is 14 bits, Manchester coded, most significant first after the two start bits and the
  toggle bit: a 1 is half a bit without carrier then half a bit with it, a 0 the reverse.
- A bit is 64 carrier periods (1.7778 ms): each half bit 32 periods (888.9 us). Every interval
  between edges of pin 0 within 1 % of 888.9 us or of 1777.8 us.
- The carrier: every period of pin 1 within 1 % of 27.778 us (36 kHz), high 25 % to 33 % of it;
  a burst's first rising edge within 1 us after pin 0 falls, its last falling edge before pin 0
  rises, 32 or 64 pulses per burst.
- Frames queued back to back start 113.778 ms apart (4096 carrier periods), within 1 %. A frame
  that arrives later starts with no fixed delay.

## Judges

sigrok's `ir_rc5` decoder (active low, standard): for each frame its Address, Command and Toggle
annotations must equal the host's word. The timing above is checked on the pins.
