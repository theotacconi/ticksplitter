# Task: sdcard_sd, an SD card host on the CMD line (SD mode)

Role: the host (the card's reader), which sends every command; the card answers on the same
wire.

## Pins

- pin 0: CLK, output.
- pin 1: CMD, bidirectional, with a pull-up (about 10 kohm). The host drives it only from a
  command's start bit through its end bit, then releases it.

## Host interface

Each command is three words: the first holds the command index in bits 5..0 and the response
length in bits 9..8 (0: none, 1: 48 bits, 2: 136 bits); the second and third are the 32-bit
argument, high word first.

The program builds the 48-bit command token (start bit 0, transmission bit 1, index, argument,
CRC7 with polynomial x^7 + x^3 + 1, end bit 1). If a response is expected, it receives it and
pushes all its bits, from the start bit on, packed most significant first into 16-bit words: 3
words for 48 bits, 9 for 136 (the last word's low 8 bits 0). If no start bit comes within 64
clock cycles after the command's end bit (N_CR's maximum), it pushes one word 0xFFFF instead.

## Timing (SD Physical Layer Simplified Specification, identification mode)

- CLK from 100 kHz to 400 kHz, each half period at least 1 us. CLK may stop between commands.
- Before the first command, at least 74 CLK cycles with CMD high.
- The host changes CMD only while CLK is low, at least 50 ns away from either CLK edge; the card
  samples CMD on CLK's rising edges.
- The card changes CMD 20 to 60 ns after a falling edge of CLK (the hidden test's card; it
  starts its response 2 to 64 cycles after the command's end bit, N_CR); the host samples it on
  rising edges.
- At least 8 CLK cycles from a response's end bit, or from the end bit of a command with no
  response, to the next command's start bit (N_RC, N_CC).

## Judges

sigrok's `sdcard_sd` decoder (CMD and CLK): each command it reads must have the host's index and
argument, and the hidden test's card, a model written from the specification that checks each
command's CRC7 and answers CMD0, 2, 3, 8, 9, 13, 55 and ACMD41, must see every command; the
words pushed must equal the card's responses bit for bit, or 0xFFFF where it gave none.
