# Ticksplitter: write-up

*How the chip works is in [ARCHITECTURE.md](ARCHITECTURE.md), with pictures; the exact rules
in [MANUAL.md](MANUAL.md), [sim/model/ISA.md](sim/model/ISA.md) and
[sim/model/HOST.md](sim/model/HOST.md). This page says what is new, how it was built and,
mostly, how it was checked, with the commands to check it again.*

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
  synchronizer bypassed: its two flip-flops, seen from outside. Placed edges sweep a UART's baud
  in steps of 0.03 % to find the window its receiver reads (-5.40 % to +3.83 % for the Pico's).
- **A protocol is still a program.** 24 protocols and a logic analyzer run as programs of 3 to 161
  instructions, each tested on its pins against a reference device. `learn.py` writes receivers
  for lines it has only seen recorded (four families: asynchronous serial, self-clocked frames,
  clocked lines, pulse-width codes).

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
`test_chip.py`, `test_asm.py`; with the delay-line front end's, 147). When the RTL and the model
disagree, the question is what the documents say. Where they were silent, the cheaper hardware
behaviour was chosen, written into ISA.md and the model in the same commit; where they were
clear, the side that broke them was fixed.

### Programs, judged by devices written from the protocol specifications

Each program is tested by reference devices (`test/shared/devices.py`) written from the
protocols' specifications, not from the emulator: a CAN node, an I2C target and controller, a
USB host, a Manchester receiver, an ISO 7816 card... (126 tests). For 17 protocols the pins are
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
SRAM that keeps its contract (`test/formal/fifo.sby`). A Yosys equivalence check proves the chip
behaves the same with the host's write data on a 2-clock path as on a 1-clock one, which the timing
constraints rely on (`test/formal/host_wdata_top.ys`).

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

### Physical design

Hardened locally with LibreLane on IHP sg13cmos5l (the flow Tiny Tapeout uses; the run is longer
than GitHub's limit). Signed off at 20 ns, setup and hold, in the slow (1.08 V, 125 C: +0.98 ns),
typical and fast corners; detailed-route DRC, LVS, antenna, slew and capacitance all clean; the
PDK's KLayout DRC deck on the GDS: no violations. [KNOWLEDGE.md](KNOWLEDGE.md) records what
closing timing took (timing-driven placement, products from registers, the delay lines'
constraints, a hold race in the encoders that is real but clears itself).

### On a board

The same Verilog builds for a Tang Nano 20K (`fpga/tang_nano_20k/`), the delay lines in the FPGA's
carry chain, one SM as on the chip. A Raspberry Pi Pico bridges the PC to its SPI port, so the
model's host driver runs unchanged on hardware. `board/` checks, in order: the SPI lines bit by
bit, the program memory, HOST_IRQ, the FIFOs; protocols looped back through the chip's own pads;
then the chip against the Pico's own UART, SPI and I2C peripherals (hardware written by other
people), with a logic analyzer whose sigrok decoders must read on the wires what each check sent.

Four demos run on this board, filmed live beside what the chip measured
([video](https://youtu.be/UU71XmxPEPQ), explained in [board/DEMO.md](board/DEMO.md)): an infrared
remote decoded and an LED ring driven by the one SM, a cable's delay, a Pico's latency and a
UART's margin. The heated cable shows a steady measurement, not the reference line's correction:
its edges fall at every phase of the clock, where even an uncorrected scale averages out of the
mean. Converting the raw codes with the reference live and frozen (`board/correction.py`) parted
the two as the scale predicts, but the FPGA's uneven carry-chain taps moved both. The correction
is checked at gate level across the corners; raw mode is there to check it on silicon.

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
| the specification: instruction set, assembler, chip model | `python3 -m pytest -q test/model` | seconds |
| every program against its reference device, and the table in [programs/README.md](programs/README.md) | `python3 programs/report.py` | minutes |
| one SM against the model, random programs | `cd test/lockstep && ../../scripts/dev.sh python3 sm_fuzz.py --programs 30 --cycles 300` | minutes |
| the chip core against the model, 1, 2 or 4 SMs | `cd test/lockstep && ../../scripts/dev.sh python3 chip_lockstep.py --runs 40 --cycles 5000` | minutes |
| every program test with the RTL in the bench | `cd test/lockstep && ../../scripts/dev.sh python3 programs.py` | ~1 hour |
| the Tiny Tapeout top through its pads | `cd test/lockstep && ../../scripts/dev.sh python3 top_lockstep.py --runs 10 --cycles 20000` | minutes |
| the FIFOs, proved | `cd test/formal && ../../scripts/dev.sh sby -f fifo.sby` | a minute |
| the host's 2-clock write path, proved | `cd test/formal && ../../scripts/dev.sh yosys -q -s host_wdata_top.ys` | seconds |
| the top through its pins (cocotb) | `cd test && ../scripts/dev.sh make -B` | a minute |
| the same on the hardened netlist, routed delays per corner | `python3 test/gl_sdf.py <final dir> <PDK_ROOT>`, then `make GATES=yes GL_SDF=1` | ~1 hour |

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

## Limits and open questions

- One state machine, not two: the peer IRQs and shared pins of several SMs are modelled and tested
  in RTL, but not on the chip.
- The delay lines' real taps, their mismatch and the input pads' behaviour are known from
  simulation and the FPGA, not from this silicon. Raw mode (`TICK_CFG`) reads the lines' codes
  directly, to characterise them on the chip.
- A pulse shorter than half a clock (10 ns) is not seen; a timed output changes at most once a
  clock.
- The placers' taps are not the reference line's: their ratio is the layout's. The reset gain is
  the routed layout's at gate level (770, 1.504: 768 to 773 over the corners of two layouts); a
  host can trim it per chip. The input lines have no trim: in the routed layout they read 0.95 to
  1.01 of an edge's travel (their first taps are slower than the reference's), up to ~0.5 ns, and
  each line's own taps add about one tap of INL. So "to a tick" is the resolution; the accuracy
  is a tap or two for placed edges and up to a few percent of the travel for measured ones.
- The lines set the slowest clock: on fast silicon the placers span a clock down to ~50 MHz and
  the inputs a half clock down to ~38 MHz (34 and 25 MHz typical).
