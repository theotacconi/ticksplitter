# sdcard_sd: notes

## How the program works

`solution.asm`, 101 instructions, one SM; every setting is in its directives (`.unit 8`, so a unit is
one clock; set pins 0..1, out/in pin 1, channel A on CMD, channel B on CLK, `.pau code=nrz ext cpol=1 cpha=1`,
`.crc width=7 poly=0x09`, both shifts left).

- **CLK** is made by the SM with timed writes `set pins @t+` and step `S = 100` clocks: a 2 us
  half period, so 250 kHz at 50 MHz. Each loop pass places one fall and one rise. CLK sits high
  while idle and stops between commands while the SM waits on `pull`. No timed outputs are used,
  so every edge lands on a clock edge and the placer hazards can't happen.
- **CMD out**: the PAU transmitter, NRZ, with its bit clock taken from our own CLK pin (channel
  B, `EXT`). Sampling is on the rising edge, and `CPHA = 1` starts each bit on the falling edge.
  A bit starts exactly 4 clocks (80 ns) after the fall and holds 96 clocks before the rise, so
  the host changes CMD only while CLK is low, at least 50 ns from either edge. The program
  builds `0 1 index` in the ISR and queues those 8 bits, then sends the 32 argument bits one per
  CLK cycle. `pau crc_append` follows bit 39; it stalls until that bit starts, before fall 40.
  The end bit `1` goes next.
- **CMD direction**: the pin is driven only from the start bit's clock edge (a timed
  `set pindirs @t` placed on the same edge as the PAU's start bit) until the middle of the end
  bit's high phase. Then the PAU stops driving and the direction is released, with no change of
  level.
- **CMD in**: after the end bit, PAU RX is turned on (`EXT`: on each rising CLK edge it takes
  channel A's level at that instant). It hunts for the start bit over 66 rising edges after the
  end bit (rise 48 to rise 113), one bit per loop pass. On a 0 it receives 47 or 135 more bits
  with autopush (16-bit words, MSB first). For 136 bits, `in null, 8 auto` pads and pushes the
  9th word. With no start bit it pushes 0xFFFF.
- The **response length** is dispatched with `out pc, 2` on bits 9..8 of the first word, into
  a jump table at addresses 0..3. Length 3 is undefined; the program treats it as "no
  response".
- **Gaps**: 80 CLK cycles with CMD released before the first command. After every command or
  response, 10 cycles go by before the next start bit (N_RC/N_CC ≥ 8). Commands that follow
  each other keep the CLK cadence (`time at least now + 4`).
- **Channel events** always go to the PAU: RX is on outside commands, and during a command TX
  with the monitor keeps channel A (CMD) and channel B (CLK) at the PAU. So the 4-deep event
  queues never overrun. The monitor also checks every bit we send against the line.
- All three host words are pulled before CLK starts, so a slow host only stops CLK between
  commands.

## What I tested (`test_sd.py`)

The bench uses one SM and a pull-up on CMD. The card model I wrote samples on rising edges and
checks the transmission bit, CRC7 and end bit. It answers CMD2/9 (R2), CMD3 (R6), CMD8 (R7),
CMD13/55 (R1) and ACMD41 (R3), and nothing else. It changes CMD 20..60 ns after a fall, with
N_CR random in 2..64 or fixed at 2 or at 64. It also flags the host driving CMD while the card
drives it, the host turning CMD on except on its start bit, and the host releasing CMD outside
the end bit's high phase.

The commands run were an identification sequence plus random commands and arguments,
including ones the card doesn't answer (0xFFFF). Host word rates were 1 word/clock, 100 and
3000 clocks/word. These checks passed on 12 seeds:

- the pushed words equal the card's bits (or 0xFFFF);
- the card saw every command, with good CRCs;
- no `late`, no event overrun, `Chip.hazards` empty, no contention;
- CLK half periods ≥ 1 us;
- every host CMD change is while CLK is low and ≥ 640 ticks from CLK edges;
- the first start bit comes after rise 80.

I also ran sigrok's `sdcard_sd` on a VCD of the pins: it reads every host command with the
right index and argument, in order.

## Unsure / limits

- **The decoder and R2**: the installed `sdcard_sd` decoder reads the response to CMD2/CMD9 as
  a 48-bit R1. It then parses the rest of the 136-bit R2 as tokens. If the CID/CSD body holds a
  `0 1` pattern, it reports fake "host" commands and can swallow the next real command. The
  bits on the line are right: the pushed words match, and with an R2 body free of zeros the
  decoder reads every command. No host program can avoid this.
- I assumed a 50 MHz system clock for the ns limits: 250 kHz, 80 ns setup after the fall.
- The hunt window is 66 rising edges after the end bit, a little over N_CR's 64 cycles, to
  cover either way of counting them. A card answering 65 or 66 cycles late would be taken, not
  reported as 0xFFFF.
- A card that answers a command sent with response length 0 would collide with the next
  command. The host trusts the length it is given.
