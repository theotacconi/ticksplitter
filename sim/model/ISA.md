# Ticksplitter ISA v1

The exact specification: the model (`chip.py`, `emu.py`) follows it and the RTL matches the model
clock for clock. It changes only by the user's decision, in one commit with `HOST.md`, the model
and the tests. For a guide to writing programs, with every encoding, see `MANUAL.md`.

## Principles

Ticksplitter rests on two ideas; everything else is the least that serves them.

1. **Time as data.** Every state machine (SM) executes one 16-bit instruction per clock (per
   issue slot, when several SMs share the core) from its own 256-word memory, with known stalls
   and no cache or shared bus. Instead of timing pins by
   instruction counts on the clock grid, pin changes carry the instant they must happen at, and
   input edges carry the instant they happened at, both in **ticks** (1/256 of a clock, 78.125 ps
   at 50 MHz). The SM schedules instants ahead of time; one issued too late still happens, at the
   next clock edge, and sets the sticky `late` flag. Every instruction takes one clock with known
   stalls, so a program's timing can be read off its text; the program tests fail on `late`.
2. **A parametric line layer.** Between the SM and the pins, the PAU does the parts of serial
   protocols an SM cannot do in software at speed: line codes, an external bit clock, bit
   stuffing, CRCs, clock recovery, monitoring a wired-AND bus. Each is a parameter, not a protocol,
   so a protocol of this family is a point in a small space: it can be written, checked, and found
   from a recording. In Ticksplitter its bit timing lives in ticks.

Around them: FIFOs to the host, pins shared by the SMs, a shared chip-wide timebase `now`, IRQ
flags between peer SMs, and the host interface (`HOST.md`).

# 1. Time

- **Tick**: 1/256 of a system clock period (78.125 ps at 50 MHz).
- **`now`**: the chip's time, a 32-bit unsigned count of ticks shared by all SMs. It starts at 0
  on chip reset, advances by 256 every clock (its low 8 bits are always 0), wraps every 2^24
  clocks (~335.5 ms at 50 MHz), and is not affected by per-SM `CTRL.RESET`.
- **Instants** are 32-bit tick counts compared modulo 2^32:
  - `a` is **before** `b` when `(b - a)` as a signed 32-bit integer is positive (bit 31 of
    `(b - a)` is 0 and `a != b`).
  - `a` is **after** `b` when `b` is before `a`.
  - `a` is **at or after** `b` when bit 31 of `(a - b)` is 0 (`0 <= (a - b) mod 2^32 < 2^31`).
  - Valid comparison window: +/- 2^31 ticks (~167.8 ms at 50 MHz). Longer waits are loops.
- **Unit `U`**: per-SM host register `UNIT` (0..15; reset 0). Durations in `X`, `Y`, `OSR` and
  `TIME` immediates are unsigned counts `d` scaled by `2^U` ticks (`d << U`). Since
  `65535 << 15 < 2^31`, any single scaled duration fits in the forward half of the 32-bit window.
- **SM time registers**:
  - `T` (32 bits): the **cursor**, the instant referred to by timed actions (`@t`, `wait until t`,
    `wait ... until t`, `wait ... after t`, `measure`). Reset to 0 on `CTRL.RESET`.
  - `S` (16 bits): the **step**, in units: a timed write or sample marked `@t+` advances `T` by
    `S << U` after it takes `T` (`time step`). Reset to 0 on `CTRL.RESET`.
  - `E` (32 bits): the instant of the last input event popped by `WAIT` (event mode). Reset to 0 on
    `CTRL.RESET`.
  - `H` (32 bits): the PAU half-bit duration in ticks (host `PAU_HALF_LO` / `PAU_HALF_HI`, also
    written by `time half`). Reset to 256 (1 clock) on chip reset; kept across `CTRL.RESET`.
- **`passed` flag** (per SM): sticky flag set when `now` is at or after `T` (bit 31 of `now - T`
  is 0), checked at the start of every clock the SM runs, and cleared whenever `T` is written (by
  `TIME` or by the host while the SM is stopped). Reset to 1 on `CTRL.RESET`. All "has `T` come"
  tests (`wait until t`, `wait ... until t`, `time at least now + d`, on-time checks, SM status 13)
  use `passed`, so a `T` left stale for longer than 167.8 ms still reads as past.

# 2. The state machine

## Instruction format and opcodes

Every instruction is 16 bits. Bits `[15:13]` are the opcode; there is no delay or side-set field.

```
 15  14  13 | 12  11  10   9   8   7   6   5   4   3   2   1   0
   opcode   |                     fields
```

| Opcode | Instruction | Purpose |
|---|---|---|
| `000` | JMP | conditional jump (8-bit target, 0..255) |
| `001` | TIME | cursor arithmetic, PAU half-bit `H`, interval measurement |
| `010` | IN | shift bits into ISR (optional `@t` on PINS) |
| `011` | OUT | shift bits out of OSR (optional `@t` on PINS / PINDIRS) |
| `100` | ALU | 16-bit register / pin / COND operations |
| `101` | WAIT | stall until `T`, an input event, or a condition level |
| `110` | CTRL | IRQ, PUSH / PULL, FLUSH, PAU action |
| `111` | SET | write 8-bit constant (optional `@t` on PINS / PINDIRS / PAU_CTL) |

Reserved encodings (including non-zero values in fields marked `0`) execute as a NOP: nothing
changes and PC advances.

## Operand codes

Shared by IN (source), OUT (destination), ALU (source, destination) and TIME register durations.
`-` is reserved: reads 0, a write is discarded.

| Code | Operand | IN src | OUT dest | ALU src | ALU dest | TIME `d` (`I=0`) |
|---|---|---|---|---|---|---|
| `000` | PINS | pins from `in_base`, or PAU RX | pins from `out_base`, or PAU TX | `gpio_in` | pin values | reserved (NOP) |
| `001` | PINDIRS | reserved (reads 0) | pindirs from `out_base` | pindirs | pindirs | reserved (NOP) |
| `010` | X | X | X | X | X | X |
| `011` | Y | Y | Y | Y | Y | Y |
| `100` | ISR | ISR | ISR (count = bits) | ISR | ISR (count = 0) | reserved (NOP) |
| `101` | OSR | OSR | reserved (discard) | OSR | OSR (count = 0) | OSR |
| `110` | NULL | zeros | discard | 0 | discard | 0 |
| `111` | special | STATUS | PC (indirect jump) | STATUS | COND | reserved (NOP) |

ALU PINS / PINDIRS are all 16 pin positions, bit `i` = pin `i` (no base). An ALU write leaves the
ISR empty and the OSR full (counts 0): `mov isr, null` drops a partial word, `mov isr, x` then
PUSH sends X. `STATUS` (read-only) is SM status `[7:0]` in bits `[7:0]` and PAU status `[7:0]` in
bits `[15:8]`, bit `i` = index `i` of the Conditions tables. `OUT PC` jumps to `value[7:0]`.

## JMP `000`

```
 15  14  13 | 12  11  10 |  9   8 |  7   6   5   4   3   2   1   0
  0   0   0 | C2  C1  C0 |  0   0 | A7  A6  A5  A4  A3  A2  A1  A0
```

Target = `A7..A0` (0..255): PC covers the full 256-word IMEM with no pages. Wrap (`wrap_top` to
`wrap_bottom`, `HOST.md`) applies when an instruction does not jump. The condition is evaluated on
the state at the start of the clock.

| Code | Condition | Jumps when |
|---|---|---|
| `000` | always | always |
| `001` | reserved | NOP |
| `010` | X-- | `X != 0`, then `X = X - 1` (wrapping) |
| `011` | Y-- | `Y != 0`, then `Y = Y - 1` (wrapping) |
| `100` | COND0 | programmable condition 0 is true |
| `101` | COND1 | programmable condition 1 is true |
| `110` | COND2 | programmable condition 2 is true |
| `111` | COND3 | programmable condition 3 is true |

## TIME `001`

Ops `000..101` and `111` (duration `d` in units, unsigned; `I = 1`: 9-bit immediate `d[8:0]`; `I = 0`:
`[8:3]` must be `000000` and `[2:0]` is an operand code `X`, `Y`, `OSR` or `NULL`):

```
 15  14  13 | 12  11  10 |  9  |  8   7   6   5   4   3 |  2   1   0
  0   0   1 |    Op      |  1  |               imm (9)               |
  0   0   1 |    Op      |  0  |  0   0   0   0   0   0 |  Src (3)   |
```

Op `110` (`measure`; `I` and `Src` are not used):

```
 15  14  13 | 12  11  10 |  9  |  8   7 |  6   5   4 |  3   |  2   1   0
  0   0   1 |  1   1   0 |  0  |  Ref   |  0   0   0 | Dest |  0   0   0
```

| Op | Syntax | Effect | `passed` |
|---|---|---|---|
| `000` | `time + d` | `T = T + (d << U)` | cleared |
| `001` | `time - d` | `T = T - (d << U)` | cleared |
| `010` | `time now + d` | `T = now + (d << U)` | cleared |
| `011` | `time event + d` | `T = E + (d << U)` | cleared |
| `100` | `time at least now + d` | if `passed` or `(now + (d << U))` is after `T`: `T = now + (d << U)` | cleared if `T` written, else kept |
| `101` | `time half d` | `H = d << U` (PAU half-bit; autobaud) | unchanged |
| `110` | `time x [, now]` / `time y [, now]` | `dest = clamp((ref - T) >> U, 0, 65535)` (`0` if `ref` is before `T`) | unchanged |
| `111` | `time step d` | `S = d` (the cadence of `@t+`) | unchanged |

For `measure` (`op = 110`): `Ref` = `00` selects `E`, `01` selects `now` (`10`, `11` reserved:
NOP); `Dest` = `0` writes `X`, `1` writes `Y`. `(ref - T)` is computed modulo 2^32 as a signed
32-bit integer: if negative (bit 31 = 1), `dest = 0`; else `(ref - T) >> U` (unsigned right shift,
truncating toward 0) clamped to `0..65535`. `OSR` as a `TIME` source (`I = 0`, `Src = 101`) reads
the current OSR value without shifting or pulling.

## IN `010` / OUT `011`

```
 15  14  13 | 12 | 11  10   9   8 |  7   6   5 |  4   |  3   2   1   0
  0   1   D | @t |  +  0   0   0 |  Operand   | Auto |    count
```

`D = 0` is IN, `D = 1` is OUT. `count` is 1..15 bits, `0 = 16`. `+` (`@t+`, valid only with
`@t = 1`) advances `T` by `S << U` once the write is queued or the sample taken (see `@t+`). Shift directions and thresholds:
`MISC` (`HOST.md`). In time order the bits of a `count`-bit value go from bit 0 up when shifting
right, from bit `count - 1` down when shifting left (this order applies to the PAU queues).

- **IN**: shifts `count` bits of the source into the ISR; `isr_count += count` (max 16).
  `IN PINS` reads the PAU RX queue instead of the pins while the PAU receiver is on (see PAU).
  - `@t = 1`: valid on `IN PINS` (when PAU RX is off; see Sampling `@t`). Ignored when PAU RX is
    on (and `+` with it: `T` is kept); reserved (NOP) on all other sources.
  - Auto (autopush): after the shift, if `isr_count >= push threshold`, pushes the ISR to the RX
    FIFO (ISR and count cleared); on a full RX FIFO it stalls until there is room, then pushes.
- **OUT**: shifts `count` bits out of the OSR into the destination; `osr_count += count` (max 16).
  `OUT PC` jumps to `value[7:0]` (0..255). `OUT PINS` feeds the PAU TX queue instead of the pins
  while the PAU transmitter is on.
  - `@t = 1`: valid on `OUT PINS` (when PAU TX is off) and `OUT PINDIRS` (see Timed writes).
    Ignored on `OUT PINS` when PAU TX is on (and `+` with it: `T` is kept); reserved (NOP) on all
    other destinations.
  - Auto (autopull): if `osr_count >= pull threshold` when the OUT issues, it stalls until the TX
    FIFO has a word, loads it into the OSR (count cleared) and issues again on the next clock.
    After the shift, if `osr_count >= pull threshold` and the TX FIFO has a word, the OSR is
    reloaded in the same clock, so a fed stream runs without gaps.

## ALU `100`

```
 15  14  13 | 12  11  10 |  9   8 |  7   6   5 |  4   3 |  2   1   0
  1   0   0 | O2  O1  O0 |  0   0 |  Dest (3)  |  0   0 |   Src (3)
```

`Dest` and `Src` are operand codes; the operation is `{O2, O1, O0}`. `D` is the destination's
value (`0` for `COND`). Writing `PINS` or `PINDIRS` is an untimed pin write and stalls until the
timed-write queue is empty (see Timed writes).

| Op | Operation | Result | Notes |
|---|---|---|---|
| `000` | MOV | `Src` | `mov null, null` is `nop` |
| `001` | REV | `Src` bit-reversed (16 bits) | |
| `010` | AND | `D & Src` | |
| `011` | OR | `D \| Src` | |
| `100` | XOR | `D ^ Src` | |
| `101` | XNOR | `~(D ^ Src)` | `xnor d, null` = NOT `d` |
| `110` | ADD | `D + Src` (16 bits, no carry) | |
| `111` | SUB | `D - Src` (16 bits, no borrow) | |

## WAIT `101`

Three kinds selected by `Kind [11:10]` (`11` reserved: NOP). Bit `[12]` is `U` (`until t`).

`Kind = 00` (`wait until t`; `[12]` and `[9:0]` must be 0):

```
 15  14  13 | 12 | 11  10 |  9   8   7   6   5   4   3   2   1   0
  1   0   1 |  0 |  0   0 |  0   0   0   0   0   0   0   0   0   0
```

`Kind = 01` (`wait event`; `U = 1` and `After = 1` together is reserved: NOP; `[6:0]` must be 0):

```
 15  14  13 | 12 | 11  10 |  9   8 |  7    |  6   5   4   3   2   1   0
  1   0   1 |  U |  0   1 |   Ch   | After |  0   0   0   0   0   0   0
```

`Kind = 10` (`wait condition`; `[9:8]` and `[6:2]` must be 0):

```
 15  14  13 | 12 | 11  10 |  9   8 |  7   |  6   5   4   3   2 |  1   0
  1   0   1 |  U |  1   0 |  0   0 | Pol  |  0   0   0   0   0 |  Slot
```

- **Wait until `T`** (`Kind = 00`, `wait until t`): stalls until `passed = 1`. Does not modify the
  timeout flag.
- **Wait event** (`Kind = 01`, `wait event <ch> [until t | after t]`):
  - `Ch [9:8]`: `00` channel A, `01` channel B, `10` any (earliest instant of A and B, A on a tie),
    `11` reserved (NOP).
  - When `U = 1` (`until t`), the timeout flag (SM status 3) is cleared on the first clock the
    WAIT issues.
  - When `After = 1` (`after t`), on every clock the WAIT evaluates, each watched channel's head
    whose instant is at or before `T` is popped and discarded, and in a clock that drops one the
    WAIT takes no event (so a WAIT behind `k` stale events takes `k` more clocks; with `any`, both
    heads may drop in one clock).
  - If an event is available on the watched channel(s), the oldest eligible event is popped (for
    `any`: the head of A or B with the earlier instant, A on a tie): `E` = its instant, SM status 9
    (event level) = its level, SM status 10 (event channel) = `0` for A, `1` for B, and the WAIT
    completes.
  - Otherwise, if `U = 1` and `passed = 1`, the WAIT completes and sets the timeout flag (`E`,
    event level and event channel are unchanged). Otherwise the SM stalls.
  - When both an eligible event is queued and `passed = 1` on the same clock, the event is taken
    and the timeout flag is not set.
  - While the PAU uses a channel, its events go to the PAU instead of the channel's queue:
    channel A while RX is on or TX is on with the monitor, channel B while `EXT = 1` and TX or RX
    is on.
- **Wait condition** (`Kind = 10`, level wait):
  - When `U = 1` (`until t`), clears the timeout flag on the first clock the WAIT issues, before
    the condition is read: a condition on the flag reads it as 0.
  - If programmable condition `Slot` (`COND0..COND3`) equals `Pol`, completes; else if `U = 1` and
    `passed = 1`, completes and sets the timeout flag; else stalls.

## Control `110`

```
 15  14  13 | 12  11  10   9   8 |  7   6 |  5   4   3   2   1   0
  1   1   0 |  0   0   0   0   0 |  Type  |     arguments (6)
```

| Type | Instruction | Arguments `[5:0]` |
|---|---|---|
| `00` | IRQ | `[5]` Clear, `[4]` Wait, `[3]` Peer, `[2:0]` Index (0..7) |
| `01` | PUSH / PULL | `[5]` Dir, `[4]` Block, `[3]` IfCond, `[2:0]` `000` |
| `10` | FLUSH | `[5:3]` `000`, `[2]` events B, `[1]` events A, `[0]` timed writes |
| `11` | PAU action | `[5:4]` Action, `[3:0]` Count |

- **IRQ**: `Clear = 1` clears the flag, `0` sets it; `Wait = 1` then stalls until the flag is
  cleared; `Peer = 1` selects the peer SM's flag bank.
- **PUSH / PULL**: `Dir = 0` PUSH (ISR to RX FIFO, ISR and count cleared), `1` PULL (TX FIFO to
  OSR, count cleared). `Block = 1` stalls on a full RX / empty TX FIFO. Non-blocking: PUSH on a
  full FIFO drops the word (ISR still cleared); PULL on an empty FIFO copies X into the OSR.
  `IfCond = 1`: PUSH only when `isr_count >= push threshold`, PULL only when
  `osr_count >= pull threshold`.
- **FLUSH**: discards all entries currently queued in the selected queues (timed-write queue if
  bit 0 = 1; channel A event queue if bit 1 = 1; channel B event queue if bit 2 = 1). A timed
  write already launched at the previous clock edge is not affected. `FLUSH` does not clear the
  sticky `late` or `overrun` flags.
- **PAU action** (see PAU): `00` CRC reset, `01` CRC append, `10` TX abort, `11` CRC feed
  (`Count` 1..15, `0 = 16`; the other actions require `Count = 0`, else reserved NOP).

## SET `111`

```
 15  14  13 | 12 | 11 | 10   9   8 |  7   6   5   4   3   2   1   0
  1   1   1 | @t |  + |  Dest (3)  |           Value (8)
```

| Code | Destination | `@t` | Effect |
|---|---|---|---|
| `000` | PINS | allowed | pins `set_base`.. (`set_count` bits) = `Value[set_count-1:0]` |
| `001` | PINDIRS | allowed | pindirs `set_base`.. (`set_count` bits) = `Value[set_count-1:0]` |
| `010` | X | must be 0 | `X = Value` (zero-extended to 16 bits) |
| `011` | Y | must be 0 | `Y = Value` (zero-extended to 16 bits) |
| `100` | PAU_CTL | allowed | PAU control: `[0]` TX, `[1]` RX, `[2]` stuffing, `[3]` CRC, `[4]` monitor (`[7:5]` ignored); with `@t` and TX turning on, first bit starts at `T` |
| `101..111` | reserved | - | NOP |

`@t = 1` with `Dest` = `X` or `Y` is reserved (NOP). `+` (`@t+`) requires `@t = 1` (else reserved:
NOP) and advances `T` by `S << U` after the write takes `T` (see `@t+`); on `PAU_CTL` it does so
whether or not the write turns TX on.

## Conditions

`JMP COND0..COND3` and `WAIT` (condition mode) read four programmable conditions, each 8 bits:

```
 7   | 6   5   4 | 3   2   1   0
 Inv |    Src    |     Index
```

The condition is the selected signal, inverted when `Inv = 1`.

| Src | Signal | Index |
|---|---|---|
| `000` | GPIO pin (`gpio_in`) | pin 0..15 |
| `001` | pin `(in_base + Index) mod 16` | 0..15 |
| `010` | IRQ flag | 0..7 (8..15 read flag `Index - 8`) |
| `011` | peer IRQ flag | 0..7 (8..15 read flag `Index - 8`) |
| `100` | bit of X | 0..15 |
| `101` | bit of Y | 0..15 |
| `110` | SM status | below |
| `111` | PAU status | below |

| Index | SM status | PAU status |
|---|---|---|
| 0 | `X == 0` | TX idle: queue empty, CRC sent, last bit sent, pins released if TX is off |
| 1 | `Y == 0` | RX idle: no channel A edge for 2 bit times (`4H` ticks) |
| 2 | `X == Y` | TX queue has room for 16 bits (it is empty) |
| 3 | timeout flag | RX queue not empty |
| 4 | OSR empty (`osr_count >= pull threshold`) | `CRC == CRC_RES` |
| 5 | ISR full (`isr_count >= push threshold`) | 0 |
| 6 | TX FIFO empty | stuff error (sticky) |
| 7 | RX FIFO full | RX overrun (sticky) |
| 8 | a pin changed: `gpio_in` differs from the previous clock's | line state 0: pins `in_base + 1`, `in_base` are 0, 0 |
| 9 | event level (level of last popped event) | line state 1: 0, 1 |
| 10 | event channel (`0` = A, `1` = B) | line state 2: 1, 0 |
| 11 | `late` (sticky until `CTRL.RESET`) | line state 3: 1, 1 |
| 12 | `overrun` (sticky until `CTRL.RESET`) | bit error (sticky): a monitored TX bit read back different |
| 13 | `passed` (`now >= T`, sticky until `T` written) | 0 |
| 14..15 | 0 | 0 |

**Registers.** Each SM has `COND_CFG` (written by the host) and `COND` (read by `JMP` and `WAIT`),
4 x 8 bits each. Both are written one condition at a time with the same 16-bit word:

```
 15 .. 10 | 9   8  | 7 .. 0
 ignored  |  Slot  | condition
```

- The host writes `COND_CFG`. `CTRL.RESET` copies `COND_CFG` into `COND`; a host write alone does
  not change `COND`.
- The program writes `COND` with `ALU dest COND` (computed with `D = 0`). The new condition
  applies from the next clock.
- Chip reset values (`COND_CFG` and `COND`):

| Slot | Reset value | Condition |
|---|---|---|
| COND0 | `0x60` | `X == 0` |
| COND1 | `0x61` | `Y == 0` |
| COND2 | `0x00` | GPIO pin 0 |
| COND3 | `0xE4` | not OSR empty |

# 3. Pins in time

## Timed writes and their queue

`SET PINS @t`, `SET PINDIRS @t`, `OUT PINS @t` (PAU TX off) and `OUT PINDIRS @t` schedule pin
writes at instant `T` through the SM's 4-entry FIFO **timed-write queue**.

- **Queue full**: if the queue already holds 4 entries when a timed write issues, the SM stalls
  (re-evaluating next clock without consuming OSR bits or testing on-time/late).
- **On time**: a timed write issued in clock `now` is **on time** when `passed = 0` and `T` is at
  least 2 clocks ahead (`(T - now)` signed `>= 512`). It enters the queue with its target instant
  `T`, latch (`PINS` or `PINDIRS`), mask and value.
  - On a pin driven by one of the SM's **timed outputs** (`PINS` write only), the output changes at
    `T` exactly: launched at rising clock edge `T & ~255` with delay `T[7:0]` ticks.
  - On any other pin (and for all `PINDIRS` writes), the latch updates at the first rising clock
    edge at or after `T`, `s(T) = (T + 255) & ~255` (rounded up: never early).
- **Late**: a timed write that is not on time (`passed = 1` or `(T - now) < 512`), or a queued
  entry whose instant has already passed (or conflicts with an earlier entry in the same clock on
  the same timed output) when it reaches the head of the queue, sets the sticky **`late`** flag
  (SM status 11, host `STATUS[6]`):
  - If the queue is empty when a late write issues, it applies at the next rising clock edge
    (`now + 256`).
  - If earlier entries remain in the queue, it is queued behind them and applies at the first
    rising clock edge strictly after the preceding entry's clock.
- **Same-clock writes**: all consecutive queue head entries whose instant falls in the upcoming
  clock `[now + 256, now + 512)` pop together in FIFO order. Writes to different pins (or `PINS`
  and `PINDIRS`) at the same instant `T` pop together, each taking effect as above (a timed
  output's level at `T`, a `PINDIRS` write at the first clock edge at or after it). Two writes to the same pin at
  the exact same instant `T` coalesce with the later write winning. Two writes to the same timed
  output at different instants within the same clock cannot both fire in that clock: the second
  remains at the head, sets `late`, and applies at the next rising clock edge.
- **Strict timing** (`MISC[2] = 1`, `HOST.md`): a pin changes at its instant or not at all. A
  timed write that is not on time when it issues is dropped (not queued, not applied) and sets
  `late`; so is a queued entry that is late at the head of the queue (behind a later instant) or
  conflicts there with an earlier entry on its timed output, and a `SET PAU_CTL @t` that would
  start TX late (the whole write: `PAU_CTL` keeps its value). The program tests `late` (SM status 11) to give up the transaction.
  Timed samples (`IN PINS @t`) keep their rules: an input is read late, never invented.
- **Untimed writes** (`SET PINS/PINDIRS`, `OUT PINS/PINDIRS`, `ALU PINS/PINDIRS` without `@t`):
  if the timed-write queue is non-empty, the SM stalls until the queue is empty (the last queued
  entry has been launched), then applies the write at the next rising clock edge (`now + 256`).

## `@t+`: writing on a cadence

A timed write or sample marked `@t+` takes `T` as `@t` does, then sets `T = T + (S << U)` in the
same clock, as `time + s` would (`passed` cleared). One instruction then places one edge and
moves the cursor to the next: a bit stream whose edges fall on a fixed cadence (`time step` once,
then `out pins, 1 @t+` per bit) costs one instruction per edge, as a delay field did, but exact
to a tick. A write that stalls (queue full, untimed rules) advances `T` only when it issues. An
`in pins @t+` advances `T` when its sample is taken.

## Timed outputs

The chip has 2 edge placers, owned by the SMs (Multiple state machines): an SM's timed output 0
is the first placer it owns, output 1 the second. Each SM's `OUT_TIMED` host register names the
pin driven by each of its timed outputs (`pin0` with enable, `pin1` with enable; reset off).

- Each timed output is one launch flip-flop followed by a tapped delay line: the flip-flop takes
  the new level at rising edge `T & ~255`, and the line delays it by `n` taps chosen from
  `f = T[7:0]`:

  ```
  G = ((REF_RISE + REF_FALL + 768) * gain + 2^13) >> 14
  n = min((f * G + 2^10) >> 11, 511)
  ```

  `REF_RISE + REF_FALL + 768` is the reference taps a clock holds, in Q8.8 (Timed inputs), and
  `gain = TICK_CFG[15:6]` (`HOST.md`, reset 770) the placer taps per reference tap, times 512: the
  placers' taps drive no latches and are faster than the reference line's (by 1.50 to 1.59 across
  the corners and two routed layouts of the Tiny Tapeout chip; the gain trims it per chip).
  `G` changes with the factors `R` (from 32 clocks after a window ends), of the window's `REF` and
  the gain during its last clock (a host write in that clock lands after it); before the first
  window ends,
  `G = 3525`, of the reset `REF` and gain. The line takes `n >> 4` groups of 16 coarse taps, then
  `(4 * (n & 15) + 2) / 5` taps of a fine line, whose taps (each drives a mux) are 5/4 of a coarse
  one. Every edge is glitch-free (one flip-flop drives the pin) and a timed output changes at most
  once per clock. A line keeps its taps through the clock after a placed edge (`n > 0`), unless
  that clock has a timed edge of its own: the edge may still be in the line (its taps and the
  line's fixed latency can exceed a clock). A change of the pin in that clock other than a timed
  edge (an untimed write, a PAU change on the clock) leaves through the same taps. The model places the edge at `T`; silicon adds the same fixed latency
  (flip-flop, line entry, pad) to every edge, a little more for one polarity than the other, and
  tap mismatch.
- A timed output drives its pin within the SM's `PIN_MASK` (for timed `PINS` writes and PAU TX).
  On an open-drain bidirectional pin (`HOST.md`, `GPIO`), the delayed output feeds the open-drain
  gate so falling and release edges are placed to a tick while `dirs = 1`.
- At most one timed output should be enabled on any given pin; if two target the same pin, the
  highest-numbered SM (and within an SM, output 1 over output 0) wins.

## Sampling `@t`

`IN PINS, n @t` (with PAU RX off) samples the pins as they were at the first rising clock edge at
or after `T`, `s(T) = (T + 255) & ~255`. Because every input passes a 2-clock synchronizer, that
sample appears on `gpio_in` at clock `target = s(T) + 512`.

- If `passed = 0`, or `passed = 1` and `now` is `s(T)` or `s(T) + 256`: the SM stalls until
  `now == target`, then shifts `n` bits of `gpio_in` from `in_base`.
- If `passed = 1` and `now == target`: shifts `gpio_in` immediately (on time).
- Otherwise (`now` is already past `target`, including a `T` stale past 167.8 ms): sets the sticky
  `late` flag and shifts the current `gpio_in` immediately.
- If `Auto = 1` (autopush) and the RX FIFO is full when the sample is due, the SM stalls until
  there is room (if that delays past `target`, `late` is set).

## Timed inputs

The chip has 2 timed input lines plus a shared reference line fed by the system clock. An SM's
channels **A** and **B** take the first and the second line it owns (Multiple state machines).
Each SM's `TICK_PINS` register selects the pin watched by A and B (0..15) and enables each
channel (reset off). A disabled channel, or one without a line, produces no events.

- **Two-bank capture**: each channel freezes its delay line twice a clock (`src/tick_in.v`):
  - Bank 0 (low half): `(256n - 128, 256n]`, frozen at rising edge `close = 256n`.
  - Bank 1 (high half): `(256n, 256n + 128]`, frozen at falling edge `close = 256n + 128`.
  Each half-clock records at most one edge (an odd number of edges records the newest edge and the
  end-of-half level; an even number of edges — a pulse shorter than half a clock, < 10 ns at
  50 MHz — is not seen). Up to 2 edges per clock can be captured.
- **Event queue and overrun**: each channel queues `{instant, level}` 4 deep. When both halves of
  a clock produce an edge, both enter the queue in chronological order (bank 0 then bank 1). If
  the queue is full when a new edge arrives, the new edge is dropped and the SM's sticky
  **`overrun`** flag (SM status 12, host `STATUS[7]`) is set.
- **Latency rule**: an edge at instant `e` becomes visible in the channel's queue (and to PAU RX)
  at the start of clock `c(e)`:

  ```
  h(e) = first half-clock boundary (multiple of 128 ticks) at or after e
  c(e) = (first rising clock edge >= h(e) + 128) + 256 ticks
  ```

  This is 1.5 to 2.5 clocks after `e`: an edge in the first half of clock `n`, `(256n, 256n + 128]`,
  is visible at clock `n + 2`; an edge in the second half, `(256n + 128, 256n + 256]`, is visible
  at clock `n + 3`. Equivalently, at the start of clock `now`, every edge with instant
  `e <= now - 384` has been delivered.
- **Measurement arithmetic** (the model and the RTL agree bit for bit):
  - The bank's code `k` (`src/tick_in.v`) counts the taps the edge travelled before the bank
    froze: an edge `d` ticks before `close` (the clock edge that froze the bank) has
    `k = floor(d / TAP) - 1`, `TAP` the tap delay in ticks. An edge that has not reached the
    first tap (`d < TAP`) is seen by the next half, `128` ticks further along its line. The model
    uses an ideal line (`TAP` a parameter, the same in the RTL line model); silicon differs by
    tap mismatch, which the raw mode exposes.
  - The **reference line** takes the clock's own edges: every clock it measures a rising edge
    and a falling edge exactly `128` ticks old, codes `kr_rise`, `kr_fall`. Each sums 256 clocks;
    at the end of every 256-clock window (of the clock starting at `now mod 2^16 == 0xFF00`) the sums
    become `REF_RISE`, `REF_FALL` (Q8.8 codes, `HOST.md`; chip reset `0x9100`, 145 taps). From
    32 clocks after a window ends, each polarity uses the factor
    `R = min(floor(2^26 / (REF + 384)), 4095)` of its new `REF` (`384` is 1.5 in Q8.8; the
    clamp only bites below 16000, a line far too fast to calibrate); before the first
    window ends, the factors of the reset `REF`.
  - An event is converted when delivered (clock `c(e)`), with the factor of its level (`1`:
    rising, `REF_RISE`; `0`: falling, `REF_FALL`):

    ```
    offset  = min(((2k + 3) * R + 2^11) >> 12, 128)
    instant = close - offset
    ```

    (`offset` is `(k + 1.5) * 128 / (REF / 256 + 1.5)` rounded: the edge's travel in taps over the
    taps a half clock holds.)
- **Raw mode** (`TICK_CFG[0] = 1`, chip register): events bypass fine-time calibration and store
  `instant = {23'b0, bank, k[7:0]}` (`bank = 0` low half, `1` high half) for silicon
  characterization; `REF_RISE` and `REF_FALL` (`HOST.md`) report the averaged reference codes.

# 4. The line layer

## PAU (Protocol Acceleration Unit)

A serial transmitter and receiver between `OUT` / `IN PINS` and the pins, with its own bit timing
in ticks, line code, bit stuffing and CRC. The program feeds and drains bits and does the framing;
the PAU keeps the line timing exact. Each part is a parameter, not a protocol: the table below is
the whole space, and a serial protocol of the family is one point in it.

| Dimension | Parameters |
|---|---|
| bit clock | the PAU's own (`H` ticks per half-bit), or an external clock on channel B (`EXT`; `CPOL`, `CPHA`) |
| symbols | the code table (`PAU_CODE`): what the line does in each half of a bit |
| second pin | not driven, the complement of the line, or the bit clock (`PIN2`) |
| polarity | `INV` |
| stuffing | `STUFF_LEN`, `STUFF_MODE` |
| integrity | the CRC (`CRC_CFG`, `CRC_POLY`, `CRC_RES`) |
| bus access | push-pull, or open drain (`HOST.md` `GPIO`) with the line monitor |

USB: NRZI, complement, stuffing `00` after 6, CRC-16 `0x8005`. CAN: NRZ, stuffing `10` after 5,
CRC-15 `0x4599`, monitor. HDLC: NRZI, stuffing `00` after 5, CRC-16 `0x1021`. 10BASE-T: Manchester,
complement, CRC-32 (`H = 640` ticks at 50 MHz). SD card commands: NRZ, bit clock, CRC-7 `0x09`.
Floppy disk: MFM (Miller).

```
 OUT PINS -> TX queue (16 bits) -> stuffing -> encoder -> pin out_base (out_base + 1: PIN2)
              CRC append ----^                             (via timed output if configured)
 IN PINS  <- RX queue (16 bits) <- destuffing <- decoder <- channel A events (EXT clk: channel B)
                 CRC: the data bits on the wire, a bit at a time (TX as sent, before
                      stuffing; RX as decoded, after destuffing)
```

### Configuration

Protocol parameters, written by the host:

| Register | Field | Meaning |
|---|---|---|
| `PAU_MODE` | `[1:0]` `PIN2` | pin `(out_base + 1) mod 16` while TX drives: `00` not driven, `01` complement of the line, `10` bit clock (own clock only); `11` reserved |
| | `[2]` `INV` | invert the line (TX pin and RX input; not a clock) |
| | `[3]` `ALIGN` | RX, transition codes: a frame's first edge is mid-bit (1), else a bit boundary (0) |
| | `[4]` `EXT` | bit timing from channel B events (an external clock; see Bit timing) |
| | `[5]` `CPOL` | bit clock's idle level |
| | `[6]` `CPHA` | bit clock's phase (see Bit timing) |
| | `[7]` `STUFF_MODE` | `0` after `LEN` 1s insert a 0, `1` after `LEN` equal bits insert the complement |
| | `[11:8]` `STUFF_LEN` | run length before a stuffed bit, 1..15 (`0 = 16`) |
| `PAU_CODE` | 16 bits | the line code table (below); reset `0x00FA` (NRZ) |
| `PAU_CFG` | `[1:0]` `RUN` | transition codes: longest run of half-bits at one level is `RUN + 2` (2..5); reset 0 |
| `PAU_HALF_LO/HI` | 32 bits | half-bit duration `H` in ticks (reset `256`, 1 clock; also written by `time half`) |
| `CRC_CFG` | `[4:0]` | CRC width - 1 (1..32 bits) |
| | `[5]` | initial value all ones (0: all zeros) |
| | `[6]` | CRC append sends the complement |
| `CRC_POLY` | 32 bits | polynomial without the `x^width` term (`CRC_POLY_LO` / `HI`) |
| `CRC_RES` | 32 bits | value of a correct received frame, for `CRC == CRC_RES` (`CRC_RES_LO` / `HI`) |

`CRC_POLY`, `CRC_RES` and the CRC (`CRC_LO` / `CRC_HI`) are MSB-aligned: a CRC of width `w` sits
in bits `31 .. 32 - w`, the coefficient of `x^(w-1)` in bit 31 (the assembler's `.crc` shifts
right-aligned values). Bits below the width are ignored in `CRC_POLY` and `CRC_RES`. Every width
uses the same step: the bit leaving is bit 31. A parity is a 1-bit CRC with polynomial 1.

### Line code

A bit on the line is two half-bits. At the start of each half the line takes an action that
`PAU_CODE` gives for that half, the bit `b` and the bit `p` before it (`0` after TX or RX turns on;
stuffed bits count): field `e = 4 * half + 2 * b + p` is bits `[2e + 1 : 2e]`.

| Action | The line (before `INV`) |
|---|---|
| `00` | holds |
| `01` | toggles |
| `10` | goes to 0 |
| `11` | goes to 1 |

A **level code** holds in every second half: the line changes only at bit boundaries. Any other is
a **transition code**.

| Code | First half | Second half | `PAU_CODE` |
|---|---|---|---|
| `nrz` | `b` | holds | `0x00FA` |
| `nrzi` | toggles when `b = 0` | holds | `0x0005` |
| `manchester` (IEEE 802.3) | `~b` | `b` | `0xFAAF` |
| `bmc` (biphase mark, FM1) | toggles | toggles when `b = 1` | `0x5055` |
| `fm0` (biphase space) | toggles | toggles when `b = 0` | `0x0555` |
| `diff_manchester` | toggles when `b = 0` | toggles | `0x5505` |
| `miller` (MFM) | toggles when `b = p = 0` | toggles when `b = 1` | `0x5001` |

### Bit timing

- **Own clock** (`EXT = 0`): a half-bit lasts `H` ticks, a bit `2H` ticks (`H >= 256`; a new `H`
  written by `time half` or host `PAU_HALF` applies from the next half-bit that starts in a later
  clock: the PAU reads `H` as at the clock start). With `PIN2 = clock`,
  pin `(out_base + 1) mod 16` is the bit clock: `CPOL` while no bit is sent, `CPOL ^ CPHA` in a
  bit's first half and its complement in the second (the mid-bit edge is the sampling edge).
- **External clock** (`EXT = 1`, level codes only): channel B's timed input supplies the bit clock
  (`INV` does not apply to channel B). Its sampling edge is rising when `CPOL == CPHA`, falling
  otherwise; the other edge is its shift edge (the SPI modes).
  - **RX**: on each sampling edge `(e_b, lvl_b)` delivered on channel B, the receiver takes channel
    A's level at instant `e_b` (the level of channel A's last event at or before `e_b`, with `INV`
    applied) and decodes one bit as a level code.
  - **TX**: a bit starts at `c(e_b) + 512` (2 clocks after the clock in which channel B delivers
    the shift edge, matching the timed-output lead time) and ends when the next sampling edge
    arrives, where the monitor compares; between bits the line holds. With `CPHA = 0`, a bit queued
    while no bit is under way starts 2 clocks after the clock it is queued in (and the next bit
    starts 2 clocks after the clock in which the sampling edge ending the previous bit arrives).
  - `H` still times the RX idle status (`4H` ticks without a channel A edge).

The program controls the PAU with `time half`, `SET PAU_CTL` and the PAU actions:

- **`PAU_CTL`**:
  - `[0]` TX on: `OUT PINS` feeds the TX queue and the PAU drives pin `out_base` (and
    `(out_base + 1) mod 16` with `PIN2`) over `gpio_out`, using the SM's timed outputs when
    configured on those pins. Turning TX on (`0 -> 1`) initializes the encoder from the pin's
    current level with `p = 0`:
    - With `@t`: the first half-bit starts at `T` (if `T` is not on time — `passed = 1` or
      `(T - now) < 512` — sets sticky `late` and starts at `now + 512`).
    - Without `@t`: the first half-bit starts at `now + 512` (2 clocks after the start of the
      clock in which `SET PAU_CTL` issues).
    Turning TX off drains: queued bits are still sent and the pins return to `gpio_out` at the end
    of the last one (turning TX on again before draining completes continues the stream; `@t` is
    ignored while already transmitting or draining).
  - `[1]` RX on: requires channel A enabled on the RX pin (`TICK_PINS`). Turning RX on clears the
    RX queue, the decoder (`p = 0`) and the sticky RX errors, initializes the line level from the
    pin's current level, and arms the decoder (see Receiver).
  - `[2]` stuffing: TX bits queued while on are stuffed (a stuffed bit owed after the last of them
    is still sent); RX removes stuffed bits while on.
  - `[3]` CRC: TX bits queued while on feed the CRC when the transmitter starts them; RX bits feed
    it as they are decoded while on and the PAU TX does not drive (TX on or draining), so the CRC
    takes at most one bit per clock.
  - `[4]` monitor: TX bits queued while on (and stuffed bits after them) are compared at the end of
    their first half (`t_start + H`, or at the sampling edge `e_b` with `EXT = 1`) against channel
    A's level at that instant (evaluated once `now - 384 >= t_mon`, with `INV` applied). On a
    difference the PAU sets sticky `bit error` (PAU status 12) and goes quiet: the pins return to
    `gpio_out` at once and the queued bits, and any bit queued while the error is set, are
    discarded (`OUT PINS` and `CRC append` still go to the PAU, not to the pins). Turning TX on
    clears `bit error`.
- **CRC reset**: `CRC = initial value`; sticky RX errors (`stuff error`, `RX overrun`) clear.
- **CRC append**: while the TX queue holds bits it stalls (re-issuing every clock); once the
  transmitter has started the last of them, every data bit has fed the CRC and the transmitter
  sends it next, before bits queued after the append: `width` bits, MSB first, complemented if
  configured, stuffed and monitored as `PAU_CTL` was at the append. Each bit is `CRC[31]`, and
  feeding the CRC its own top bit shifts it so the CRC reads 0 once sent. Until the last CRC bit
  has started, a CRC reset, feed or append stalls.
- **TX abort**: discards the TX queue and the bit in progress; the pins return to `gpio_out` at the
  next clock edge and TX is off.
- **CRC feed** `Count`: feeds the CRC with the last `Count` bits shifted into the ISR, oldest first
  (shift right: bit `16 - Count` up to bit `15`; shift left: bit `Count - 1` down to bit `0`),
  whatever `PAU_CTL[3]`, one bit per clock (stalling `Count` clocks), after the line bit of each
  clock.

### Transmitter

`OUT PINS` with TX on appends `count` bits to the 16-bit TX queue in time order; while the queue
has no room for them it stalls. Each queued bit keeps the stuffing, CRC and monitor flags of
`PAU_CTL` when it was queued.

The transmitter maintains one 32-bit phase accumulator `tx_t` (initialized at TX on). With own
clock (`EXT = 0`), half-bit `n` starts at `tx_t = t_0 + n * H` (exact accumulation, `tx_t += H`
each half-bit). Each half-bit edge is scheduled 2 clocks ahead (during the clock whose next clock
`[now + 256, now + 512)` contains `tx_t`): on a pin configured in `OUT_TIMED` the edge is placed at
`tx_t` exactly; on any other pin it updates at `s(tx_t) = (tx_t + 255) & ~255` (rounded up: never
early). At each bit start the transmitter takes the next queued bit, or a stuffed bit, and applies
its first-half action at `tx_t` and its second-half action at `tx_t + H`. With an empty queue the
line holds its level and `tx_t` advances by `H` (the next bit starts on the next half-bit).

Stuffing counts the stuffed-while-queued data bits sent (and stuffed bits, in mode `1`); after
`STUFF_LEN` qualifying bits the transmitter sends one stuffed bit, in its own bit time, and
restarts the count. A bit queued with stuffing off restarts the count.

### Receiver

With RX on (`EXT = 0`), the receiver consumes channel A's events and samples the line using one
32-bit phase accumulator `rx_t` (no divider). At clock `now`, channel A has delivered all edges
with instant `e <= horizon`, where `horizon = now - 384`.

- The line level at an instant `t` of the clock's window (`horizon - 256 < t <= horizon`) is the
  level of channel A's last event at or before `t` (with `INV` applied). The PAU keeps no older
  history: an earlier `t` (a monitored bit or a sample left behind while the SM was stopped) reads
  the level channel A had at the previous clock's horizon.
- **Sampling instants**:
  - **Level codes**: after any edge at `e`, re-anchor `rx_t = e + H` (bit centre); with no edge,
    sample at `rx_t` and advance `rx_t += 2H`. Each sample is one bit.
  - **Transition codes**: after RX on or frame end, the decoder is armed and waits for the first
    edge at `e` (a bit boundary, or with `ALIGN = 1` mid-bit, where the level before `e` is the
    first bit's first half). On every edge at `e`, first take all pending samples strictly before
    `e` (`rx_t < e`, advancing `rx_t += H` each), then update the level and re-anchor
    `rx_t = e + H / 2` (integer floor `H >> 1`). With no edge, sample whenever `rx_t <= horizon`
    and advance `rx_t += H`.
  - Thus an interval between edges counts as the nearest whole number of half-bits (a tie rounds to
    the fewer). More than `RUN + 2` consecutive half-bits at one level end the frame: the decoder
    drops any bit whose second half has not come and re-arms for the next edge. A bit is decoded
    when its second half is sampled.
- **Decoding**: a bit is decoded as the `b` whose `PAU_CODE` actions (with previous decoded bit `p`)
  take the line from the level the previous bit ended at to the levels sampled in its halves (level
  code: to the sample); `1` when both match. In a transition code, halves matching neither bit (a
  code violation) end the frame as above; a level code decodes `0`. The first bit after an `ALIGN`
  start ends no previous bit: its previous level is its first half's.
- **Sync words** are the program's: take decoded bits one at a time and compare the ISR with the
  sync word (`in pins, 1`, `mov x, isr`, `and x, osr`, `jmp cond`, with CRC on and reset after each
  bit), 4 instructions per bit (supported for `2H >= 4 * 256`, i.e., `H >= 512`).
- **Destuffing and RX queue**: with stuffing on, drops the bit following `STUFF_LEN` qualifying
  bits; if that bit is not the expected stuffed value, sets sticky `stuff error` and keeps it.
  Either way it restarts the count, as in TX. Decoded bits feed the CRC (CRC on, PAU TX not
  driving) and enter the 16-bit RX queue; a bit arriving at a full queue is dropped and sets sticky
  `RX overrun`. `IN PINS` with RX on takes `count` bits from the queue (oldest first in time
  order); while fewer are queued it stalls.
- **RX idle** (PAU status 1): true when no channel A edge has occurred within the last `4H` ticks
  (`horizon - last_edge >= 4H`, or since RX turned on).

# 5. Around them

## FIFOs

Each SM has a TX FIFO (host to SM) and an RX FIFO (SM to host), kept in order along this path. The
SM's data SRAM (256 x 16, one port: one read or write per clock, a read's word available a clock
later) holds a ring for each FIFO: the TX ring `8n` words (addresses `0 .. 8n - 1`), the RX ring
the other `256 - 8n`, with `n = FIFO_SPLIT` (`HOST.md`; 1..31, `0 = 16`) as it was at the SM's last
`CTRL.RESET` (16 after chip reset). The TX FIFO holds `8n + 5` words, the RX FIFO `261 - 8n`: 133
each by default, up to 253 one way with 13 the other.

```
TX: host -> IN register -> SRAM ring -> front (4) -> PULL
RX: PUSH -> front (4) -> SRAM ring -> OUT register -> host
```

- `PULL`, `PUSH`, autopull and autopush see the 4-word fronts only. SM status bits and host
  registers count the whole FIFO; RX FIFO full is the RX FIFO holding `261 - 8n` words.
- **Host `TX_PUSH`** puts its word into the IN register if free (by the state at the start of its
  clock; the word lands at its end), else drops it.
- **Host `RX_POP`** takes the OUT register's word before the SMs and the moves of its clock; reads
  0 when empty.
- **At the end of each clock**:
  1. Words read from the SRAM in the clock before land in the TX front and the OUT register.
  2. The SRAM port serves one request: TX refill (ring to TX front, which has room), TX store (IN
     to ring), RX store (oldest RX front word to ring), RX fetch (ring to empty OUT register). The
     search starts after the request served last, in that order: each pending request is served
     within 4 clocks, and a lone request every clock.
  Every word follows this one path without bypasses: host to TX front in >= 3 clocks, PUSH to OUT
  register in >= 2 clocks (up to 9 with every request pending).
- An SPI word lasts at least 96 clocks, so the host always finds a free IN register and a ready OUT
  register.

## Multiple state machines

- **One core, several SMs.** The number of SMs is a build parameter (`HOST.md` `ID`: 1, 2 or 4).
  The SMs share one core: each has its own registers, PC, `T`, timed-write queue, FIFOs and host
  registers, and they take turns at the decoder and the ALU.
- **Issue slots.** Clock `n` is slot `now[9:8]` (`n mod 4`). An SM issues (step 2.2 of Timing
  within a clock: an instruction or a stall's re-evaluation; with it the `passed` update of 2.1
  and the conditions of 2.4) only in the slots it holds (`SHARE[3:0]`, `HOST.md`); the slot's
  holder is the highest-numbered SM that claims it, and a slot nobody holds issues nothing. In
  its other clocks an enabled SM is frozen but for what keeps time: its timed-write queue head
  pops (2.1), its channels deliver events (1.2) and its PAU runs (2.3). At reset SM 0 holds
  every slot. An instruction takes one of its SM's slots, so with 2 slots of 4 a program runs at
  half the rate; instants, leads (a timed write is on time 2 clocks ahead) and the PAU's timing
  stay in ticks and do not change. "Each clock" in the descriptions of instructions means
  "each slot of the SM".
- **Leads with fewer slots.** A timed write issued `k` instructions after `T` was set is
  `k` slots later: a program that writes 2 clocks ahead with every slot is late with 2 of 4.
  `cert.py` bounds `T - now` at every timed write for an SM holding 1, 2 or 4 evenly spaced
  slots (2: slots 0 and 2, or 1 and 3); `.certify N` in a program makes the assembler refuse it,
  at the line, unless the bound is at least 512 ticks with `N` slots.
- **Shared resources.** The chip has 2 timed input lines, 2 edge placers and 1 PAU, plus 1
  reference line, each owned by one SM (`SHARE[8:4]`; the highest-numbered claimant owns it; at
  reset SM 0 owns them all). An SM's channel A takes the first line it owns and B the second;
  its timed output 0 the first placer it owns and output 1 the second. A channel without a line
  delivers no events; a timed output without a placer is an ordinary pin (`@t` writes round up
  to the clock, as on any other pin); for an SM without the PAU, `SET PAU_CTL` and the `CTRL`
  PAU group are NOPs, the PAU stays off, and its state (PAU status but the line state 8..11,
  `CRC`) reads 0. The PAU's state and a line's queued events stay with the resource: change
  `SHARE` with the SMs concerned stopped, then `CTRL.RESET` the new owners.
- **Peer**: SM `i` and SM `i XOR 1` are peers when both exist (0 and 1). Peer IRQ flags are the
  peer's own flags; an SM without a peer reads them as 0 and its writes to them are lost. An SM
  reads its peer's flags as at the start of the clock, and its writes to them land at the end.
- **Shared timebase**: all SMs share `now`. Two SMs that schedule timed writes at the same instant
  `T` change their pins together to a tick, whatever slots they issue in.
- **Pin positions**: the ISA has 16 pins, 0..15. An implementation connects each to pads (`HOST.md`,
  Pins). A pin without an input pad reads 0; one without an output pad drives nothing; on an
  output-only pad the direction latch and open drain have no effect.
- **Pins**: SMs share one 16-bit output latch and one 16-bit direction latch. An SM changes only
  pins in its `PIN_MASK`; when several SMs change the same pin in the same clock, the
  highest-numbered SM wins. An active PAU TX drives its pins over the latch, also within `PIN_MASK`
  and with the same priority. Timed outputs drive their configured pins over the clock-edge latch
  for that clock with the same priority.
- **Pin groups**: `IN` / `OUT` `PINS` and `PINDIRS`, and `SET` use consecutive pins upward from
  their base and stop at pin 15 (bits beyond 15 are not written and read 0). Single pins
  (`in_base + Index` in conditions, `out_base + 1` and `in_base + 1` of the PAU) wrap mod 16.
- **Open drain** (chip, `HOST.md` `GPIO`; bidirectional pads only): a pin in the open-drain mask
  never drives high: it is pulled low when its direction bit is 1 and its output value is 0, and
  floats otherwise.
- **Start**: the host enables, resets or single-steps any set of SMs with one write (`HOST.md`
  `CTRL`), so SMs can start on the same clock. A `STEP` runs the SM in its next slot.

## Timing within a clock

Every clock `n` (`now = 256 * n`), in this order (`emu.py` and `chip.py` follow it; the RTL must
match it clock for clock and instant for instant):

1. **Inputs, events and host access.**
   1. `gpio_in` is the pins as they were two clocks before (rising edge `256 * (n - 2)`): every
      digital input passes a 2-flip-flop synchronizer (host SPI pins too).
   2. Timed input channels deliver every edge with `c(e) == now` (edges from `(now - 640, now - 384]`,
      in chronological order, calibrated against `REF_RISE` / `REF_FALL` or raw per `TICK_CFG[0]`):
      - For a channel the PAU uses (Timed inputs), edges go to the PAU.
      - Otherwise, edges enter the channel's 4-deep event queue (dropping new edges and setting
        sticky `overrun` if full).
      - The reference line measures the clock's own edges (`REF_RISE` / `REF_FALL` change at the
        end of a window's last clock).
   3. A host access (an SPI word, `HOST.md`) takes one clock in parallel with the SMs: reads take
      the state at the start of the clock (before step 2); `RX_POP` pops before the SMs and step 4;
      host writes land at the end of the clock, after the SMs' writes (host wins) and after step 4.
2. **Each enabled SM** (and any stopped SM executing a `CTRL.STEP`), in parallel (reading peer IRQ
   flags and pin latches as at the start of the clock); steps 2.2, 2.4 and the `passed` update
   only in the SM's slots (Multiple state machines):
   1. **`passed` and timed-write queue head.** If `now` is at or after `T` (bit 31 of `now - T` is
      0), set `passed = 1`. Inspect the timed-write queue head: pop all consecutive entries whose
      scheduled instant falls in the upcoming clock `[now + 256, now + 512)` (stopping before any
      second entry targeting the same timed output at a different instant, which sets `late` and
      waits for the next clock), and schedule them for step 3:
      - Timed-output `PINS` writes arm their edge placer to launch at `now + 256` with delay
        `T[7:0]` (exact edge at `T`).
      - Non-timed `PINS` writes and `PINDIRS` writes with `T[7:0] == 0` apply to the pin latch at
        `now + 256`; those with `T[7:0] != 0` apply at `now + 512` (rounded up: never early).
      - Any head entry already past `now + 256` (e.g. non-monotonic `T` or a late write queued
        behind earlier entries) sets `late` and applies at `now + 256`.
   2. **Instruction.** A stalled SM re-evaluates its stall; otherwise the instruction at `PC`
      issues, seeing the updated `passed`, the event queues from step 1, the PAU state and
      conditions from the start of the clock, and the pin latches from the start of the clock.
      A timed write that is on time enters the queue; a late write with an empty queue schedules
      for `now + 256` and sets `late`; an untimed pin write stalls if the queue is non-empty, else
      schedules for `now + 256`. `PC` advances (wrapping `wrap_top -> wrap_bottom`) unless stalled
      or jumped.
   3. **PAU.**
      - TX advances `tx_t`, scheduling any half-bit edges in `[now + 256, now + 512)` (on timed
        outputs at `tx_t`, else rounded up to `s(tx_t)`), feeding the CRC as each bit starts. With
        `EXT = 1`, shift edges delivered on channel B in step 1 schedule the next bit at
        `now + 512`.
      - RX processes channel A (and, for `EXT = 1`, channel B) events delivered in step 1 and
        advances `rx_t` up to `horizon = now - 384`, decoding bits into destuffing, CRC and the RX
        queue. It takes at most one sample per clock (with `H >= 256` that is every sample; a
        level-code sample before an edge defers one due at `horizon` itself to the next clock).
      - Monitor checks any monitored TX bit whose comparison instant `t_mon` satisfies
        `t_mon <= now - 384` against channel A's level at `t_mon`, setting `bit error` and
        releasing pins on mismatch: at most one bit per clock.
      - A stopped SM's PAU holds `rx_t`, `t_mon` and its queues; after a restart they catch up
        with the horizon one sample and one monitored bit per clock.
      - Any `CRC feed` in progress feeds one bit after the line bit.
   4. **Conditions state.** Record `gpio_in` for SM status 8 ("a pin changed") of the next clock;
      commit peer IRQ writes and `COND` updates for the next clock.
3. **Pin latches and timed outputs.** At rising edge `now + 256`:
   - Latch writes due at `now + 256` (untimed writes, late writes, timed writes with `T[7:0] == 0`,
     and deferred `T[7:0] != 0` non-timed writes from clock `n - 1`) commit to the shared output
     and direction latches in SM index order (highest SM wins), and within each SM in program
     order.
   - Armed timed outputs (from timed writes and PAU TX) launch at rising edge `now + 256` with
     their calibrated delay `T[7:0]`, placing each pad edge at `T` during clock `n + 1`.
   - Active PAU TX pins override the output latch; open drain applies on bidirectional pads.
4. **FIFO data paths** (every SM, enabled or not): SRAM reads from clock `n - 1` land in the TX
   front and OUT register; each SRAM port serves one request in round-robin order (see FIFOs).
5. **Advance time**: `now = (now + 256) mod 2^32`.

An SM with `CTRL.EN = 0` is frozen (except during a 1-clock `CTRL.STEP`): `PC`, `T`, `E`, `passed`,
timed-write queue, event queues, PAU and stalls keep their state; its FIFO SRAM still moves words
and the host can still use its FIFOs and registers. `now` and the reference line always run.

## Per-SM configuration (host)

Written over SPI (`HOST.md`): `WRAP`, `PINBASE`, `PIN_MASK`, `MISC` (shift directions, push / pull
thresholds, `0 = 16`), `COND_CFG`, `PAU_MODE`, `PAU_CODE`, `PAU_CFG`, `PAU_HALF_LO/HI`, `CRC_CFG`,
`CRC_POLY`, `CRC_RES`, `FIFO_SPLIT`, `UNIT`, `TICK_PINS`, `OUT_TIMED`. While the SM is stopped the
host can also write `PC`, `X`, `Y`, `ISR`, `OSR`, `COUNTS`, `T_LO` and `T_HI`.

## Constraints

- **`TICK_PINS` and `OUT_TIMED` change with the SM stopped.** A channel moved to another pin while
  it runs can make an event of the switch, or lose or misplace one in flight; a placer moved can
  misplace a queued edge. The model does not model either. Write them with `CTRL.EN = 0` and start
  the SM 4 clocks or more later: a channel then delivers no event of the change (events are taken
  only while the SM runs).
- **IMEM writes require `CTRL.EN = 0`.** The host must clear `CTRL.EN` (with no `STEP` under way)
  before rewriting any IMEM word and may set it again only after the last write. The hardware
  fetches one clock ahead (synchronous IMEM read); rewriting IMEM while running or while stalled
  without `CTRL.RESET` is undefined.
- **PAU half-bit `H >= 256` ticks** (at least 1 clock per half-bit) whenever PAU TX or RX is
  enabled. Sync-word hunting in software (`4` instructions/bit) requires `H >= 512`.
- **Timed outputs**: at most one transition per clock on any given timed output pin; at most one
  timed output enabled per pin.
- **PAU RX and monitor**: channel A (`TICK_PINS`) must be enabled on the receive pin; with
  `EXT = 1`, channel B must be enabled on the external clock pin.
- **Raw mode** (`TICK_CFG[0] = 1`) is for characterizing the delay lines: its events carry tap
  codes, not instants, so what the PAU and the timed-input operands make of them is undefined.

# 6. Examples

All examples assume a 50 MHz system clock (1 clock = 20 ns = 256 ticks; 1 tick = 78.125 ps).

### UART 8N1 transmitter (115200 baud)

`U = 4` (16 ticks = 1.25 ns/unit), `X = 6944` (8680.0 ns = 434 clocks/bit, 64 ppm), OSR shift
right, `out_base = set_base` = TX pin (configured as timed output 0), `set_count = 1`.

```
        set pindirs, 1
        set pins, 1             ; idle high
loop:   pull block
        time at least now + 64  ; after idle gap: 4 clocks ahead; back-to-back: keep T
        set pins, 0 @t          ; start bit (>= 3 clocks ahead -> on time)
        set y, 7
bit:    time + x
        out pins, 1 @t          ; 8 data bits, LSB first
        jmp y--, bit
        time + x
        set pins, 1 @t          ; stop bit
        time + x                ; earliest start of next frame
        jmp loop
```

- *Deadlines & queue*: after an idle gap (even > 167 ms, since `passed` stays 1), `time at least now + 64`
  sets `T = now + 4` clocks; `set pins, 0 @t` issues 1 clock later with 3 clocks lead (`>= 2`). The
  bit loop is 3 clocks vs 434 clocks/bit; when the 4-entry queue fills, `out` stalls and wakes with
  ~1736 clocks lead. Back-to-back bytes keep `T` with zero drift.

### UART 8N1 receiver (115200 baud)

`U = 4` (1.25 ns/unit), `X = 6944` (1 bit = 434 clocks), `Y = 3472` (half bit = 217 clocks),
channel A on RX pin, ISR shift right, push threshold = 8, `COND0` = event level (SM status 9),
`COND1` = `!ISR full` (SM status 5, `Inv = 1`).

```
idle:   wait event a            ; wait indefinitely for an edge (no 167 ms wrap)
        jmp cond0, idle         ; ignore rising edges
        time event + y          ; middle of start bit (e + 0.5 bit)
bit:    time + x                ; middle of next data bit
        in pins, 1 @t           ; sample bit centre
        flush a                 ; drop data edge so queue never overruns
        jmp cond1, bit          ; loop until 8 bits shifted (ISR full)
        push block              ; push byte, clear isr_count
        time + x                ; middle of stop bit (e + 9.5 bit)
        wait until t            ; wait past bit-7 -> stop edge (217 clocks prior)
        flush a                 ; drop stop-bit edge cleanly
        jmp idle
```

- *Deadlines & queue*: `in pins, 1 @t` is ~646 clocks ahead on bit 0 and ~430 clocks ahead on bits
  1..7. Flushing channel A once per bit keeps queue depth `<= 1` (preventing `overrun` on `0x55`).
  Waiting until mid-stop-bit then flushing drops any bit-7-to-stop edge 217 clocks before the next
  start bit without using `after t`, so idle gaps longer than 167 ms never wrap.

### WS2812 bit loop (800 kHz)

`U = 7` (128 ticks = 10 ns/unit): `T0H = 40` (400 ns), `T1H = 80` (800 ns), period `= 125`
(1250 ns = 62.5 clocks, exact). OSR shift left, pull threshold = 8 (1 byte/word), `COND0` =
`X == 0` (reset default), `set_base` = LED pin (timed output 0), `set_count = 1`.

```
        set pindirs, 1
        set pins, 0
bit:    out x, 1 auto           ; autopull next byte; X = bit (0 or 1)
        time at least now + 6   ; 60 ns (3 clocks) ahead after idle/reset, else keep T
        set pins, 1 @t          ; rising edge at T (2 clocks lead -> on time)
        jmp cond0, zero
        time + 80
        set pins, 0 @t          ; 1-bit: fall at T + 800 ns
        time + 45               ; next bit at T + 1250 ns
        jmp bit
zero:   time + 40
        set pins, 0 @t          ; 0-bit: fall at T + 400 ns
        time + 85               ; next bit at T + 1250 ns
        jmp bit
```

- *Deadlines & queue*: after reset or a > 50 us LED latch gap (even > 167 ms), `time at least now + 6`
  places `T` 3 clocks ahead so `set pins, 1 @t` has exact 2-clock lead. Falling edge is scheduled
  18 or 38 clocks ahead; the 4-entry queue buffers 2 bits (125 clocks), stalling smoothly with > 120
  clocks lead on steady-state writes.

### Continuous N-period interval measurement

Channel A on input pin, `OSR` preloaded with `N - 1`, `COND0` = `!event level` (SM status 9,
`Inv = 1`). Choose `U` so `N` periods fit in 16 bits (e.g. `U = 0` for single-period measurement
up to 5.12 us at 78.125 ps resolution, or `U = 11` for 1000 periods of 100 kHz = 10 ms at 160 ns
resolution with sub-tap edge error).

```
r0:     wait event a            ; first rising edge
        jmp cond0, r0           ; skip falling edges
        time event + 0          ; T = instant of rising edge 0
next:   mov y, osr              ; Y = N - 1
r1:     wait event a            ; next edge
        jmp cond0, r1           ; skip falling edge
        jmp y--, r1             ; count N rising edges
        time x                  ; X = (E - T) >> U (clamped 0..65535)
        mov isr, x
        push block              ; send interval to host
        time event + 0          ; T = E (seamless start of next window)
        jmp next
```

- *Deadlines & queue*: inner loop takes 2 clocks per falling edge and 3 clocks per rising edge (5
  clocks/period); window boundary takes 9 clocks on the Nth rising edge. No edges are missed and
  channel A's 4-deep queue never overruns for half-periods `>= 9` clocks.
