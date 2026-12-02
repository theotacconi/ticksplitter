# Task: dmx512, a DMX512 transmitter

Role: the transmitter (the controller of a DMX512 universe).

## Pins

- pin 0: the transmitter's data line before its RS-485 driver: idle high (mark).

## Host interface

A packet is pushed as: one word, the number of slots N (1 to 512); one word, the start code
(0 to 255); then N words, the slots' values (0 to 255), in order. The program sends nothing to
the host. Packets are sent in the order pushed.

## Timing (ANSI E1.11-2008, transmitter)

- Each packet: a BREAK (low) of 92 us to 1 s, a MARK AFTER BREAK (high) of 12 us to 1 s, then
  the start code and the N slots.
- Each slot is 11 bits at 250 kbit/s: a start bit (low), 8 data bits least significant first,
  2 stop bits (high). Every bit time within 2 % of 4 us (3.92 to 4.08 us).
- Between slots, a mark of 0 to 1 s.
- From the start of one BREAK to the start of the next, at least 1204 us.
- When no packet is pending, the line stays high.

## Judges

sigrok's `dmx512` decoder: after each Break, its Start code and Channel 1..N data must equal the
host's packet. The timing above is checked on the pin.
