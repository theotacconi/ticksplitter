# Task: em4305, an RFID reader sending EM4305 commands

Role: the reader, which sends commands to an EM4205/EM4305 tag by stopping its 125 kHz field.

## Pins

- pin 0: the reader's antenna drive: a 125 kHz square wave while the field is on, low while it
  is off (a field stop).

## Host interface

Each command is three words. The first: bits 2..0 the command code (1 Login, 2 Write word,
5 Disable, 6 Protect), bits 7..4 the word address (Write word only, 0..15). The second and third:
the 32-bit data (the password for Login), high word first. The program sends nothing to the host.

## Format (EM4205/EM4305 datasheet, reader to tag)

- Each command starts with a first field stop: the field off for 55 RF periods (an RF period is
  8 us); then its bits, one every 32 RF periods (RF/32).
- A 1 is the field on for 32 periods. A 0 is the field on for 16 periods, then off for 16.
- The bits, in order: a 0; the 3-bit command code, most significant first, and its even parity;
  for Write word, the address's 4 bits least significant first, two 0 bits and the even parity of
  those 6; four rows of the data's 8 bits, most significant byte first and each byte most
  significant bit first, each followed by its even parity; the column parity, 8 bits (the XOR of
  the four bytes, most significant first); a final 0. That is 57 bits for Write word, 50 for the
  others.
- Before each command's first field stop and after its last bit, the field stays on for at least
  320 RF periods (2.56 ms): the tag's power, and the decoder ends a command after 300 periods of
  field with no stop.

## Timing

- Every half period of the carrier within 1 % of 4 us.
- Each field stop and each on-time of a 0 within 1 RF period of its length.

## Judges

sigrok's `em4305` decoder (coil frequency 125 kHz): for each command, its command name, address
(Write word), the four Data rows and every parity annotation (all OK) must match the host's
words; the timing above is checked on the pin.
