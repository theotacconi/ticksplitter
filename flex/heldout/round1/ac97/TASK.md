# Task: ac97, an AC '97 controller for codec register access

Role: the controller (the digital controller of AC '97 2.3), which starts every frame; the codec
answers on its own wire.

## Pins

- pin 0: BIT_CLK, input: 12.288 MHz from the codec.
- pin 1: SYNC, output.
- pin 2: SDATA_OUT, output.
- pin 3: SDATA_IN, input, from the codec.
- pin 4: RESET#, output.

## Host interface

Each request is one or two words. The first: bit 15 is 1 for a read and 0 for a write, bits
6..0 the register address (even, 0x00 to 0x7E). A write's second word is the 16-bit data. For
each read the program pushes one word, the register's value the codec returns.

## Format and timing (Intel AC '97 2.3)

- At its start the program holds RESET# low for at least 1 us, then high. The codec starts
  BIT_CLK 2 to 20 us later (the hidden test's codec: 12.288 MHz within 50 ppm, phase at random).
- A frame is 256 BIT_CLK cycles: slot 0 (the tag, 16 bits) and slots 1 to 12 (20 bits each);
  frames follow each other without a gap from the first one on. SYNC is high for 16 cycles and
  low for 240: it rises one cycle before the frame's first bit (slot 0's bit 15) and falls one
  cycle before slot 0's last bit. The controller changes SYNC and SDATA_OUT on BIT_CLK's rising
  edges; the codec samples them on falling edges, and drives SDATA_IN's frame on the same cycles
  as SDATA_OUT's, changing it on rising edges.
- SYNC and SDATA_OUT settle at least 10 ns before each falling edge of BIT_CLK and hold at least
  10 ns after it.
- The tag: bit 15 valid frame, bit 14 slot 1 valid, bit 13 slot 2 valid, the rest 0. Slot 1
  (command address): bit 19 1 for a read, bits 18..12 the register address, the rest 0. Slot 2
  (command data): the data in bits 19..4, the rest 0. Slots 3 to 12: 0. Bits go most
  significant first.
- A write is one frame with tag bits 15, 14 and 13 set; a read one frame with bits 15 and 14 set
  and slot 2 zero. The codec answers a read in the next frame's SDATA_IN: tag bits 14 and 13
  set, slot 1 bits 18..12 the address, slot 2 bits 19..4 the data.
- The program sends no request until the codec reports ready (SDATA_IN tag bit 15), and one
  request per frame at most.

## Judges

sigrok's `ac97` decoder (SYNC, BIT_CLK, SDATA_OUT, SDATA_IN): its output command annotations
(READ or WRITE, ADDR, DATA) must be the host's requests in order; the hidden test's codec, a
model written from the specification, must see each one; the words pushed must equal the values
it returned. The frame timing above is checked on the pins.
