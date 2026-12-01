# Ticksplitter: write-up

*How the chip works is in [ARCHITECTURE.md](ARCHITECTURE.md), with pictures; the exact rules
in [MANUAL.md](MANUAL.md), [sim/model/ISA.md](sim/model/ISA.md) and
[sim/model/HOST.md](sim/model/HOST.md). This page says what is new, how it was built and,
mostly, how it was checked, with the commands to check it again.*

## For judges, in five minutes

| Claim | Where it is checked | Its judge | Check it |
|---|---|---|---|
| Edges are placed and measured in ticks of 1/256 of a clock, in standard cells | the delay lines on the hardened netlist with each corner's routed delays, and on four chips with random mismatch: every edge within about a tap of the fit | OpenSTA's delays; the fit uses no knowledge of the design | Through the pins |
| 24 protocols and a logic analyzer are programs, each on the chip's one state machine | 153 tests, [programs/README.md](programs/README.md) | devices written from the protocols' specifications; sigrok's decoders for 17 | `python3 programs/report.py` |
| The chip is a USB device | a host written from the USB specification enumerates `usb_dev.asm`: descriptors, address, strings, configuration, a vendor round trip; and on the board, a PC | the USB rules; on the board, the PC's own USB stack | `python3 -m unittest programs/usb/test_usb.py` |
| The RTL is the model | every program test and random programs run with the RTL beside the model, compared every clock; the harnesses are mutation-tested; they reach 93 % of the RTL's lines and 96 % of its branches | the documents the model implements | The RTL against the model |
| A program cannot touch a pin outside its mask; the FIFOs lose nothing | proved by k-induction for every program and input | SymbiYosys | Formal proofs |
| It is buildable | the official Tiny Tapeout flow, its precheck and its gate-level test pass: setup +1.06 ns in the slow corner, hold +0.095 ns in the fast one | Tiny Tapeout's own flow | `gds.yaml` |

What it does not claim is under [Limits](#limits-and-open-questions): what only silicon can tell
(the lines' real taps, the clock's jitter, the pads), and how it will be measured
([On silicon, first](#on-silicon-first)).

## In one paragraph

Ticksplitter is a programmable I/O chip for serial protocols, in the family of the RP2040's PIO,
with one change: **time is data**. A program does not time a pin by counting clocks; it computes
the instant the pin must change, in ticks of 1/256 of a clock (78 ps at 50 MHz), and the chip
places the edge there through a tapped delay line. An input edge is not sampled on the next clock;
a delay line frozen twice a clock measures where it fell, and the program receives its instant.
The delay lines are ordinary standard cells, calibrated every 256 clocks against the chip's own
clock by a third line. Around this sits a parametric line layer (the PAU: line codes, bit
stuffing, CRCs, clock recovery, bus monitoring) whose bit time is also in ticks.

## What it makes possible

- **Any rate, exactly.** 115200 baud from 50 MHz is 434.03 clocks a bit. A clock-grid PIO counts
  434 (and runs 72 ppm fast) or dithers between 434 and 435 (and jitters a clock). Ticksplitter
  places every edge on its instant: the bit time is 111112 ticks, 8 ppm from exact, with no
  jitter. The same holds for DALI's 1200 baud, WS2812's 1.25 us, or 10BASE-T's 50 ns half-bit,
  which is 2.5 clocks: the Ethernet receiver runs at 50 MHz, where a clock-grid receiver needs
  a clock that divides 50 ns.
- **Measuring instead of oversampling.** A receiver gets each edge's instant, so it measures a
  bit's width in one step. The PAU recovers a clock from these instants; `learn.py` measures a
  recording's bit time to a fraction of a clock and writes a receiver for it.
- **Placed edges for devices that care.** Setup and hold around a clock a program generates, the
  timing tables of I2C or SD, the guard times of ISO 7816: each is an instant in the program, not
  a count of instructions.
- **Timing a device from outside.** Two timed inputs give the delay between two edges, and
  thousands of edges average it well below a tap. On the FPGA build (27 MHz, a 37 ns clock) a
  3.89 m coaxial cable reads 21.11 ns, steady within 0.02 ns while a hair dryer slowed the delay
  lines by 8.6 %; a Raspberry Pi Pico answers an edge in 34.9 ns, and 20.3 ns with its input
  synchronizer bypassed: its two flip-flops, seen from outside. Edges sent a little fast or slow find
  the window a UART's receiver reads (-5.40 % to +3.83 % for the Pico's, swept in 0.25 % steps;
  on the FPGA each edge lands on the clock, which leaves the window's ends known to about 0.4 %).
- **A protocol is still a program.** 24 protocols and a logic analyzer run as programs of 6 to 161
  instructions, each on one state machine, tested on its pins against a reference device. `learn.py` writes receivers
  for lines it has only seen recorded (four families: asynchronous serial, self-clocked frames,
  clocked lines, pulse-width codes).

**What it costs, and what came before.** None of these protocols needs an edge placed between
clocks to work: a clock-grid PIO with a phase accumulator gets the same average rates, each edge
up to a clock off, and at 50 MHz a clock is 0.2 % of a 115200-baud bit. What the ticks buy is
measurement (a cable's delay, a device's latency, a receiver's margin, a recording's bit time) and
edges without that clock of jitter, which matters where a clock is long against the timing:
10BASE-T's 2.5-clock half-bit, WS2812's 150 ns tolerance. The price was area: with its 32-bit time
registers and queues, a second state machine no longer fit the 8x4 tiles, so the chip runs one
protocol at a time, where an RP2040 PIO block runs four. Nor are the parts new in industry. TI's
C2000 microcontrollers place PWM edges between clocks with a delay line (HRPWM's micro edge
positioner, calibrated at run time by its scale factor optimizer) and capture edges the same way
(HRCAP); XMOS ports timestamp and schedule their I/O, on the clock; FPGA time-to-digital
converters measure in carry chains, as the FPGA build here does. Ticksplitter puts placing,
measuring and calibrating under one small instruction set, in open source.

## How it was designed

Ticksplitter grew out of an earlier design of ours, a cycle-exact PIO with the same line layer,
signed off for the same Tiny Tapeout slot. Before committing to time as data we checked that it
could be built:

1. **Delay lines in this process.** One routed `buf_1` delays an edge by 46 / 68 / 109 ps (fast /
   typical / slow corner). Gate-level simulation with SDF of a line, its two latch banks and the
   calibration gave 13 / 20 / 33 ps rms error over the corners.
2. **On real silicon, of a kind.** The same scheme in the Tang Nano 20K's carry chain measured a
   Pico's edges on the bench: two lines correlated at 0.973, and the clock-fed reference line cut
   the edge error from 191 to 106 ps.
3. **In the area.** That PIO plus four timed inputs and two placers was hardened for 8 x 4
   tiles and met 20 ns in every corner.

Then, in order: the instruction set (ISA v1) and host interface as documents; a Python model that
implements them; the assembler; every program of the earlier design rewritten on a timeline and
passing its tests on the model;
the RTL; hardening. The model came first so that every later step had something exact to be
checked against.

Two choices shaped the RTL. Every pin comes from one flip-flop (or one flip-flop and a delay line),
so a device never sees a glitch as a clock edge. And the delay lines are instantiated cell by cell
(`src/tick_line_cells.v`) with their own timing constraints (`src/tick.sdc`): left alone, synthesis
removes a chain of buffers and clock-tree synthesis builds a clock tree on a line fed by the clock.

Two state machines did not fit 8 x 4 tiles once each had its event queues, timed-write queue and
32-bit time registers (684k um^2 synthesized against a routable budget near 500k). The chip has
one; the model and the RTL keep 1, 2 or 4.

## How it was verified

The rule throughout: **every check has an independent judge**, and every judge is itself checked.

![Who checks what: documents, model, reference devices, sigrok, planted bugs, routed delays and other people's hardware](docs/figures/judges.svg)

### The specification you can run

`sim/model/` (`emu.py`, `chip.py`) implements ISA.md and HOST.md. Its tests check it against the
documents, instruction by instruction (`test/model/test_isa_conformance.py`, `test_pau.py`,
`test_chip.py`, `test_asm.py`, `test_manual.py`; with the delay-line front end's, 148). When the RTL and the model
disagree, the question is what the documents say. Where they were silent, the cheaper hardware
behaviour was chosen, written into ISA.md and the model in the same commit; where they were
clear, the side that broke them was fixed.

### Programs, judged by devices written from the protocol specifications

Each program is tested by reference devices (`test/shared/devices.py`) written from the
protocols' specifications, not from the emulator: a CAN node, an I2C target and controller, a
USB host, a Manchester receiver, an ISO 7816 card... (153 tests). For 17 protocols the pins are
also decoded by sigrok, whose decoders were written by another project and never saw this one;
the test passes only if sigrok reads the same data. Tests draw from fixed seeds and
`TICKSPLITTER_SEED` remixes them.

### The RTL against the model, every clock

The Verilog runs beside the model through Verilator, and every clock the pins, the host's reads,
HOST_IRQ and (periodically) every register must match:

| Harness | What runs | What it compares |
|---|---|---|
| `sm_fuzz.py` | one SM, random programs and configurations, PAU programs | every port of the SM every clock |
| `chip_lockstep.py` | the chip core with 1, 2 or 4 SMs, random programs (60 % PAU), host bursts, stops and restarts, edges on the timed inputs, a feeder that loops the PAU's pins back with wire delay and glitches | pads, enables, placer taps for every launched edge, HOST_IRQ, host reads, registers |
| `top_lockstep.py` | the Tiny Tapeout top through its pads, a bit-banged SPI master | pads and every MISO word |
| `programs.py` | every program test, with the RTL in the bench | pads, IRQ, reads, registers |

Together they reach 93 % of the RTL's lines and 96 % of its branches (the state machine 98 % and
99 %, the PAU 93 % and 98 %), measured by Verilator (`test/lockstep/coverage.py`). What they miss
is mostly the Tiny Tapeout top's copy of the chip, which only the pad-level bench drives, and
corners of the PAU. Toggle coverage is 71 %: the delay lines' thousands of tap bits move only as
far as the edges the benches place reach.

### Testing the tests

A harness that passes may simply not look. Each harness change is checked by **mutation**: a
deliberate bug in a copy of the RTL (`TS_SRC` points the harness at it) must be caught. This found
real blind spots. The chip fuzz never loaded PAU programs, so a bug in how the chip feeds the PAU
an input's level was invisible; once it did, two disagreements appeared at once (one in the
model, one in the RTL). A later mutant of that path was caught in 1 run of 36; a feeder that
drives the PAU's lines raised it to 18 of 36, and removing two restrictions the feeder had added
exposed two more disagreements, both now fixed.

### Formal proofs

SymbiYosys proves by k-induction that the FIFOs pass every word once, in order, unchanged, with any
SRAM that keeps its contract (`test/formal/fifo.sby`), and that a state machine never touches a
pin outside its `PIN_MASK`, whatever the program, the host's writes or the inputs: no latch or
direction write, no timed edge, no PAU drive (`test/formal/sm_pins.sby`; a write already queued
keeps the mask it was issued under). Induction closes with invariants on what waits to be
written, in seconds; copies of the RTL that drop the mask from any one of the four paths fail
it. This is the property the fuzz once caught broken on a single seed (below): now it is
proved for every program. On the chip, with one SM, it keeps a program to the pins the host gave
it; between SMs it matters only on a build with more. A Yosys equivalence check proves the chip
behaves the same with the host's write data on a 2-clock path as on a 1-clock one, which the timing
constraints rely on (`test/formal/host_wdata_top.ys`), for a master that does not change MOSI while
SCLK is high; the host interface asks MOSI to be stable 2 clocks before SCLK rises, a margin for
the two lines' synchronizers, which the proof samples as one.

### Through the pins

cocotb drives the Tiny Tapeout top through its pins (`test/test.py`, 11 tests): registers, SPI
timing, FIFOs through the SRAM models, UART both ways, timing. The same tests run on the RTL, with
the IHP SRAM models, and on the hardened gate-level netlist. `test/tick/` checks the delay-line
front end on its own.

The delay lines are the one part whose behaviour is their delays, so the timed tests also run on
the hardened netlist with the routed delays of each corner (`test/gl_sdf.py`: OpenSTA's SDF, made
readable for Icarus). There the lines have real taps, each its own delay, and the clock reaches
each latch when the tree brings it. The tests check intervals, not instants: pads, tree and line
entry add a fixed latency per edge polarity, so they fit one per polarity (and a scale for the
placers) and check every edge against the fit. This run found three silicon bugs that STA, the
lockstep and cocotb on the line models could not see (below).

Real buffers also differ from each other at random. `gl_sdf.py --mismatch` gives every buffer of
every line its own delay, each edge's scaled by 1 + N(0, 5 %), and the same two tests ran on four
such chips (typical corner):

| | input edges, worst off the fit | input lines' scale | placed edges, worst off the fit | placers' scale |
|---|---|---|---|---|
| no mismatch | 35 ps | 0.944 | 50 ps | 1.027 |
| 4 chips with mismatch | 26 to 100 ps | 0.933 to 0.954 | 49 to 64 ps | 1.023 to 1.027 |

An input tap is 87 ps and a placer's 58 ps: mismatch keeps every edge within about one tap of
the fit. What it moves is the input lines' scale against the reference line, which is already
5.6 % off without it (the layout's, Limits); on one chip of the four it went past the test's
6 % bound (0.933). The placers have a gain a host can trim; the input lines do not, so their
scale is what silicon must measure (On silicon, first: 2).

### Physical design

Hardened with LibreLane on IHP sg13cmos5l by Tiny Tapeout's own flow (tt-gds-action, PDK
89d42ee), on GitHub and locally, with its precheck and gate-level test (the last run hardened on
GitHub, its checks run locally with Tiny Tapeout's precheck at the same PDK commit): 45 432
cells, 15.8 mW. Signed off at 20 ns, setup and hold, in the slow (1.08 V, 125 C: +1.06 ns),
typical and fast (hold +0.095 ns) corners; detailed-route DRC, LVS, antenna, slew and capacitance all clean; the
PDK's KLayout DRC deck on the GDS: no violations. [agents/KNOWLEDGE.md](agents/KNOWLEDGE.md) records what
closing timing took (timing-driven placement, products from registers, the delay lines'
constraints, a hold race in the encoders that is real but clears itself).

### On a board

The same Verilog builds for a Tang Nano 20K (`fpga/tang_nano_20k/`), the delay lines in the FPGA's
carry chain, one SM as on the chip. A Raspberry Pi Pico bridges the PC to its SPI port, so the
model's host driver runs unchanged on hardware. `board/` checks, in order: the SPI lines bit by
bit, the program memory, HOST_IRQ, the FIFOs; protocols looped back through the chip's own pads;
then the chip against the Pico's own UART, SPI and I2C peripherals (hardware written by other
people), with a logic analyzer whose sigrok decoders must read on the wires what each check sent.

Six demos run on this board, filmed live beside what the chip measured
([video](https://youtu.be/clk2Zd6cd1s), explained in [board/DEMO.md](board/DEMO.md)): an infrared
remote decoded and an LED ring driven by the one SM, a cable's delay, a Pico's latency, a UART's
margin, a PC enumerating the board as a USB device, and a PC's Ethernet port linking up on
its pulses (below). The heated cable shows a steady measurement, not the reference line's correction:
its edges fall at every phase of the clock, where even an uncorrected scale averages out of the
mean. Converting the raw codes with the reference live and frozen (`board/correction.py`) parted
the two as the scale predicts, but the FPGA's uneven carry-chain taps moved both. The correction
is checked at gate level across the corners; raw mode is there to check it on silicon.

A PC enumerates the board as a low-speed USB device. A cut USB cable, two 50 Ω resistors and a
pull-up join the PC's port to two pins; `usb_dev.asm` on the one SM at 27 MHz receives every
packet, checks its CRC16 and answers ACK, NAK or data within the 7.5 bit times USB allows, while
the Pico relays the control requests to `programs/usb/usb_function.py` on the PC. Linux's own
USB stack is the judge: it read the descriptors, set address 11, set configuration 1, and
`lsusb` lists "Ticksplitter" ([board/captures/usb_enumeration.txt](board/captures/usb_enumeration.txt)).

A PC's Ethernet port brings a 10BASE-T link up on the board. `eth_tx.asm`, idle, sends a link
pulse every 16 ms; through two 50 Ω resistors into one pair of a cut Ethernet cable, a Realtek
port reports "Link is Up - 10Mbps/Half", and "Link is Down" when the program stops, every time;
in the video a USB Ethernet adapter does the same, three times out of three
([board/captures/ethernet_link.txt](board/captures/ethernet_link.txt)). At 27 MHz a 100 ns pulse is
2.7 clocks; the FPGA build has no output placer (its `tick_out` passes the clock's edge), so the
pulse comes out 2 or 3 clocks long, which the PC accepts. Frames need the chip's 50 MHz, which the
tests cover.

The board found what no simulation could: an open-drain line rising slowly through its pull-up
crossed the FPGA's input threshold more than once, and the timed input, which sees every
crossing, queued an extra edge pair; the I2C master took the early edge and declared arbitration
lost. The fix was twofold. The FPGA's inputs got hysteresis. The programs now ignore edges from
before the instant they released the line (I2C) or from just after an edge they took (PS/2), with
tests that inject such glitches in the model. Since the chip's input pads may lack hysteresis,
the programs must not depend on it.

### What found the bugs

| Bug | Found by |
|---|---|
| a masked write could change a pin outside the SM's mask | `sm_fuzz.py`, one seed |
| channel A's level for the PAU: model kept a history the hardware cannot; RTL zeroed it on reset | chip lockstep once it loaded PAU programs |
| after a stop, the model caught up in one clock, the hardware one step a clock | chip lockstep once stops were allowed |
| a pin's value from three registers could glitch when a PAU released it | review against a rule learned on the earlier design's board |
| I2C and PS/2 taking an extra edge pair on slow open-drain rises | the board, then a logic analyzer and the SM's registers |
| a hand-written multiplier that made synthesis hang for hours | hardening |
| the placers converted ticks with the reference line's taps, which drive two latches each and are slower: every placed fraction came out at 0.6 of itself | gate level with routed delays |
| the clock reached the reference line's latches after its edge entered the line: REF a tap long in the fast corner | gate level with routed delays |
| the FPGA's reference line, the same race but larger, read 19 taps for 176 while every board check passed | the finding above, then a new board check |
| an edge placed late in its clock outlived it, and the select's return to 0 let it out up to 2 ns early | gate level with routed delays |
| a gain written on a window's last clock: the RTL took it a window early | chip lockstep, against the specification's order |

## Check it yourself

Everything above runs from a clone. The model, the assembler and the programs need only Python
3 and, for the program tests, `sigrok-cli` (a package on Fedora and Ubuntu), the independent
decoder. The Verilog tools run in a container defined by `Containerfile` (podman or docker), so
nothing else is installed: `scripts/dev.sh <command>` runs a command inside it, from the
current directory.

| What | Command | Time |
|---|---|---|
| the specification: instruction set, assembler, chip model | `python3 -m unittest discover -s test/model` | seconds |
| every program against its reference device, and the table in [programs/README.md](programs/README.md) | `python3 programs/report.py` | minutes |
| one SM against the model, random programs | `cd test/lockstep && ../../scripts/dev.sh python3 sm_fuzz.py --programs 30 --cycles 300` | minutes |
| the chip core against the model, 1, 2 or 4 SMs | `cd test/lockstep && ../../scripts/dev.sh python3 chip_lockstep.py --runs 40 --cycles 5000` | minutes |
| every program test with the RTL in the bench | `cd test/lockstep && ../../scripts/dev.sh python3 programs.py` | ~1 hour |
| the Tiny Tapeout top through its pads | `cd test/lockstep && ../../scripts/dev.sh python3 top_lockstep.py --runs 10 --cycles 20000` | minutes |
| the FIFOs, proved | `cd test/formal && ../../scripts/dev.sh sby -f fifo.sby` | a minute |
| a state machine keeps to its pin mask, proved | `cd test/formal && ../../scripts/dev.sh sby -f sm_pins.sby prove` | a minute |
| the host's 2-clock write path, proved | `cd test/formal && ../../scripts/dev.sh yosys -q -s host_wdata_top.ys` | about 3 hours |
| the top through its pins (cocotb) | `cd test && ../scripts/dev.sh make -B` | a minute |
| the same on the hardened netlist, routed delays per corner | `python3 test/gl_sdf.py <final dir> <PDK_ROOT>`, then `make GATES=yes GL_SDF=1` | ~1 hour |
| the timed tests on a chip with random mismatch | `python3 test/gl_sdf.py --mismatch 0.05 1`, then `make GATES=yes GL_SDF=1 CORNER=typ_mm1 COCOTB_TEST_FILTER=test_timed_` | 10 minutes |

Random data comes from fixed seeds, so a failure repeats. `TICKSPLITTER_SEED=<n>` mixes in a new
one, for data no test was written with; the lockstep benches take `--seed`. On GitHub,
`model.yaml` and `test.yaml` run these checks when the files they cover change, and `fresh.yaml`
runs them every night with new seeds, with the coverage the benches reached
(`test/lockstep/coverage.py`) in the run's summary.

## Tools

Python (model, assembler, tests), Verilator and Icarus Verilog (simulation), cocotb, Yosys and
SymbiYosys, LibreLane with OpenROAD, Magic and KLayout (hardening, IHP-Open-PDK), nextpnr and
Apicula (FPGA), openFPGALoader, MicroPython on the Pico, sigrok-cli with a Saleae-compatible
analyzer. All run in a container (`Containerfile`) except the board tools.

## How AI was used

A human set the direction: the problem, the idea of time as data, the decision to build it, and
the principles (clarity, minimal but solid code). From the instruction set on, the work was
delegated to AI agents, with the human answering only for physical wiring:

- **Claude** (Anthropic) orchestrated: it planned the steps, wrote the specification documents,
  much of the model and RTL, the harnesses and the documentation, and decided what to accept.
- **Gemini** (Google) took scoped tasks, each in its own git worktree with a written brief that
  listed the files it could edit: a block of RTL, a timing fix, porting programs, a harness, a
  drawing. It never touched git.
- Each agent checked the other. Every change from Gemini was read as a diff and run through the
  whole suite before it was committed. Some were wrong and were caught: arithmetic written by
  hand that made synthesis hang, a fuzz feeder that avoided exactly the cases that failed. Some
  of Claude's were wrong too and were caught by the tests Gemini extended: a revert that broke
  pin masking, found by the fuzz on one seed.

The method mattered more than the models: a runnable specification, independent judges for every
check, mutation tests for the judges, and a board.

## On silicon, first

What simulation cannot settle is measured on the first chips, in this order, with the board's
host driver (`board/`) unchanged:

1. **Bring-up**: SPI, IMEM, FIFOs, HOST_IRQ (`board/bringup.py`), then the loopbacks.
2. **The lines' raw codes**: `TICK_CFG[0] = 1` makes every timed input event carry its line's
   code (bank and tap) instead of a fine time. An input edge swept across the clock in small
   steps from a delayed copy of the clock gives each tap's width: the lines' real INL, their
   mismatch, and the reference line's length (REF_RISE, REF_FALL) against simulation's.
3. **The placers' gain**: a placed edge looped into a timed input at fractions 0 to 255 gives
   the placers' taps per reference tap; written to `TICK_CFG[15:6]` per chip (the reset value is
   the routed layout's, 770).
4. **Per-polarity latency and pin skew**: one edge to two pins through equal wires
   (`board/cable.py`'s zero) gives each pin's offset and each polarity's; the host subtracts them,
   as the tests' fit does.
5. **The clock**: the same measurements with the demo board's clock and with a clean external
   one separate the clock's jitter from the lines' noise.

If the lines disappoint, the chip still works as a clocked one. A gain of 0 in `TICK_CFG` puts
every placed edge on the clock edge before its instant, within a clock, as a clocked design
would; a measured edge's fine time is clamped inside the half clock it was seen in, so it is
never off by more than half a clock, whatever the lines do. The protocols with a few clocks a bit
or more keep working, as they do on the FPGA, whose outputs are on its clock; 10BASE-T,
at 2.5 clocks a half bit, is the one that needs the ticks.

## Limits and open questions

- One state machine, not two: the peer IRQs and shared pins of several SMs are modelled and tested
  in RTL, but not on the chip.
- The delay lines' real taps, their mismatch and the input pads' behaviour are known from
  simulation and the FPGA, not from this silicon. Raw mode (`TICK_CFG`) reads the lines' codes
  directly, to characterise them on the chip.
- A pulse shorter than half a clock (10 ns) is not seen; a timed output changes at most once a
  clock.
- **Output placement is shown in simulation only.** The placers are tested at gate level on the
  hardened netlist, with its delays and mismatch; the FPGA build has none (its `tick_out` passes
  the clock's edge), so on the board outputs land on the clock and only the inputs are measured
  in ticks. The board's output demos (the UART margin, the link pulses, USB) do not depend on
  placement; the chip's first test is (On silicon, first).
- The placers' taps are not the reference line's: their ratio is the layout's. The reset gain is
  the routed layout's at gate level (770, 1.504: 768 to 773 over the corners of two layouts); a
  host can trim it per chip. The input lines have no trim: in the routed layout they read 0.95 to
  1.01 of an edge's travel (their first taps are slower than the reference's), up to ~0.5 ns, and
  each line's own taps add about one tap of INL. So "to a tick" is the resolution; the accuracy
  is a tap or two for placed edges and up to a few percent of the travel for measured ones.
- **The clock's jitter is in every tick.** A placed edge is a delay after a clock edge, and a
  measured one an offset from it, so the clock's own jitter adds to both. Two edges close in
  time share most of it; edges far apart carry the clock's long-term wander. On the Tiny Tapeout
  demo board the clock comes from the RP2350, not a crystal oscillator; its jitter is not known
  here and may exceed a tick. A clean clock takes it out (On silicon, first: 5).
- **Rising and falling edges travel differently.** In the routed netlist the input path's
  latency differs by about 80 ps between polarities and the placers' by about 125 ps (typical
  corner): the tests fit one latency per polarity. The pads and Tiny Tapeout's shared I/O mux
  add their own asymmetry and a different delay per pin, outside the netlist; a host calibrates
  them per pin and polarity (On silicon, first: 4).
- **Mismatch.** Random variation of each buffer's delay (5 % per buffer and edge, the
  `--mismatch` option of `test/gl_sdf.py`) leaves the residuals at a tap or two; what grows is
  the gain between the reference line and the input lines, which is the layout's and present
  without mismatch too (see Through the pins).
- **Reset and three constraints, argued rather than timed.** The pad's `rst_n` reaches the
  flip-flops unsynchronized: at its release every SM is stopped and the delay lines' first
  samples reach nothing, so a flip-flop that leaves reset a clock late changes nothing (the time
  counter may start from another value than 0; every time is relative). The outputs and the
  open-drain enables carry a false path (the placers' lines are delays by design); it also
  covers MISO, which the host samples at most every 6 clocks, 3 clocks after it changes. The
  encoders' flip-flops have a hold uncertainty of 0.05 ns, not 0.25 ns: their race is real, and
  their own path (the latch, then one gate for the level) clears it, +0.22 ns at sign-off in the
  fast corner; the clock's jitter is the same edge at both ends. The full margin made the repair
  add 4 ns of delay, past the slow corner's budget (`src/tick.sdc`).
- **The clock's duty cycle is taken as 50 %.** The reference line measures the clock's rising
  and falling edges as exactly half a clock old, so a clock high for 51 % of its period moves
  the edges measured in one half by about 2.6 ticks and each polarity's scale by about 2 %. The
  clock reaches the chip through the demo board and Tiny Tapeout's mux, which may skew its duty
  cycle; the gate-level tests use an ideal clock. Raw mode shows it (`REF_RISE` against
  `REF_FALL`), and a host can correct measured times for it.
- **A latch can close as an edge reaches it.** The input lines' latches sample asynchronously; a
  latch caught mid-edge has half a clock to settle before the encoder's flip-flop, and a wrong
  tap there moves the code by one tap. Gate-level simulation drops the timing checks (the latches'
  setup is broken by design), so this is argued, not simulated.
- **Four patterns a placer does not follow the model in**, all avoidable by the program: placed
  edges on one pin in consecutive clocks (the select changes while the line still holds the
  level before last: its mux can glitch for about its skew, 0.1-0.2 ns), an untimed change the
  clock after a placed edge on that pin (the select is held for that clock, so the change can
  land up to a clock late), a pin's direction and level changing together where their two
  flip-flops race (a timed pin turned on with a new level shows the old one for the mux's delay;
  an open-drain pin, whose level is its enable, can pulse), and a timed write and a PAU edge on
  one pin in one clock (one select serves both). The model counts all four in every program
  test, and `programs/report.py` fails on any: there are none.
- **Common mode.** The model and the RTL were written by the same agents from the same
  documents, so a misreading of a document could be in both. The judges that do not share it:
  the reference devices written from the protocols' specifications, sigrok's decoders, the
  Pico's peripherals and the FPGA, and the USB host written from the USB specification.
- The lines set the slowest clock: on fast silicon the placers span a clock down to ~50 MHz and
  the inputs a half clock down to ~38 MHz (34 and 25 MHz typical). Below that an input edge
  older than its line reads as just arrived, up to half a clock off, and the reference line's
  codes, and with them the calibration, go wrong; the encoder does not saturate.
