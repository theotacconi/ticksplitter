# Ticksplitter: write-up

*How the chip works: [ARCHITECTURE.md](ARCHITECTURE.md). The exact rules: [MANUAL.md](MANUAL.md),
[sim/model/ISA.md](sim/model/ISA.md), [sim/model/HOST.md](sim/model/HOST.md). This page says what
is new, how it was checked, and what is not known yet.*

## The problem, the idea

A programmable I/O block (the RP2040's PIO and its kind) times a pin by counting clocks. A rate
that is not a whole number of clocks is rounded or dithered, and an input edge is known only to
the clock that sampled it. **Ticksplitter makes time data.** A program computes the instant a pin
must change, in ticks of 1/256 of a clock (78 ps at 50 MHz), and the chip places the edge there
through a tapped delay line; an input edge comes with the instant it fell, measured by delay lines
frozen twice a clock. The lines are ordinary standard cells, calibrated every 256 clocks against
the clock by a third line. A line layer (the PAU: line codes, stuffing, CRCs, clock recovery),
whose bit time is also in ticks, does the per-bit work.

What that gives, with what it costs:

- **Any rate, exactly.** 115200 baud from 50 MHz is 434.03 clocks a bit: a clock-grid PIO counts
  434 (64 ppm fast) or dithers a clock. Here each edge lands on its instant (8 ppm, from the
  tick's own rounding, no jitter). 10BASE-T's 50 ns half-bit is 2.5 clocks: the Ethernet
  receiver and transmitter run at 50 MHz.
- **Measurement.** Two timed inputs give the delay between two edges. On the FPGA build a 3.89 m
  cable read 21.11 ns, steady within 0.02 ns while a hair dryer slowed the lines 8.6 %; a
  Raspberry Pi Pico answered an edge in 34.9 ns, 20.3 ns with its input synchronizer bypassed.
- **Shown where.** Measuring is shown on hardware: the FPGA build's input lines are its carry
  chains. Placing an edge between clocks is shown at gate level with the routed delays only: the
  FPGA build's outputs land on its clock (its pads have no line to place them with), so the
  first hardware evidence of placement will be the chip's.
- **A protocol is still a program.** 24 protocols and a logic analyzer, 7 to 161 instructions
  each, on the chip's one state machine.
- **The cost.** Most of these protocols do not need an edge between clocks to *work*: a
  clock-grid PIO with a phase accumulator gets the same average rates, an edge up to a clock off
  (the ablation below names the six functions that do need the ticks). The ticks buy measurement
  and edges without that clock of jitter (10BASE-T, WS2812's 150 ns tolerance). They
  cost area: with 32-bit time registers and event queues, a second state machine no longer fit
  8 x 4 tiles, so the chip runs one protocol at a time where an RP2040 PIO block runs four. The
  parts are not new in industry (TI C2000's HRPWM and HRCAP, XMOS's timed ports, FPGA TDCs);
  putting placing, measuring and calibrating under one small open instruction set is.

## For judges, in five minutes

Each claim with its evidence level: **proved** (a formal tool, for every input), **tested** (run
against a judge that did not write the design; *on the board* when the FPGA build ran it),
**argued** (reasoned, nothing runs it), **silicon only** (cannot be known before the chip).

| Claim | Level | Its judge | Run |
|---|---|---|---|
| The RTL does what the model does, every clock | tested | the model, itself checked against the documents; 56 of 58 non-equivalent planted bugs caught | [test](https://github.com/theotacconi/ticksplitter/actions/runs/46862234323), [fresh seeds nightly](https://github.com/theotacconi/ticksplitter/actions/workflows/fresh.yaml) |
| A protocol handed to a fresh agent with only the manual and the simulator: 7 of 8 pass tests they never saw | tested | 8 protocols drawn by a public beacon; hidden tests sealed by hash before any solver | [flex/heldout/round1/](flex/heldout/round1/results.md) |
| 24 protocols run as programs on one state machine | tested | 171 tests against devices written from the protocols' specifications; sigrok's decoders for 17 | [model](https://github.com/theotacconi/ticksplitter/actions/workflows/model.yaml) |
| A program cannot touch a pin outside its mask; FIFOs lose nothing; every input edge gives one event in its half clock; a timed write leaves in its clock or says late | proved | SymbiYosys, k-induction; each proof rejects its planted bugs | [test](https://github.com/theotacconi/ticksplitter/actions/runs/46862234323) (formal job) |
| A placed edge lands within ±189 ps of its instant (typical corner, routed delays of the submitted layout, best gain; ±298 ps with the gain off by the reference line's worst bias) | proved under STA's delays; tested at gate level and over 1000 Monte Carlo chips | OpenSTA's routed SDF; the fit knows nothing of the design | `reproduce.sh --gds` |
| The routed netlist is the synthesized one; the synthesized one is the RTL | proved (routed: every port; RTL: see How it was verified) | Yosys and ABC; a planted bug each side must fail | `test/lec/lec.sh` |
| It builds | tested | Tiny Tapeout's own flow at tag `v1-safe`, precheck and gate-level test: setup slack +1.261 ns slow, hold +0.070 ns fast | [gds](https://github.com/theotacconi/ticksplitter/actions/runs/46862234270) |
| It enumerates as a USB device; a PC's Ethernet port links up on its pulses | tested on the board | Linux's USB stack; a PC's Ethernet ports (a Realtek NIC in the log, an ASIX adapter in the video) | [logs](board/captures/), [video](https://youtu.be/clk2Zd6cd1s) |
| The lines' real taps, each pin's scale and worst residual, the pads' latency | silicon only | sealed predictions (taps per clock, scale, residual, a lower bound on latency), hashed before the chip exists; the clock's jitter is not predicted | `test/silicon/` |

The checks above rerun from a clone with `./reproduce.sh` (the container is the only install;
`--list` gives each step and its time); the post-layout ones with `--gds` on the gds run's
`GDS_logs` artifact. Not rerun by it: the hardening itself (the gds workflow), the board, and the
blind rounds, whose record is in `flex/`.

## From openPIO to Ticksplitter

It began as openPIO (tag `openpio-v3` in this history): a cycle-exact PIO with the same line
layer, signed off for the same Tiny Tapeout slot. It could place an edge only on a clock and could
not say *when* an input edge arrived, only in which clock it was sampled. On 2026-11-24 four
checks decided the change, before any design work: one routed `buf_1` in this process delays
46 / 68 / 109 ps (fast / typical / slow); gate-level simulation of a line, its latches and its
calibration gave 13 / 20 / 33 ps rms; the same scheme in a Tang Nano 20K's carry chain measured a
Pico's edges on the bench, the clock-fed reference line cutting the error from 191 to 106 ps; and
openPIO with four timed inputs and two placers routed and signed off at 20 ns on 8 x 4 tiles
(local runs, not in CI; agents/KNOWLEDGE.md, "G3"). Then, in order: the instruction set and host
interface as documents, a Python model of them, the assembler, every openPIO program rewritten on
a timeline and passing on the model, the RTL, hardening. The model came first so every later step
had something exact to be checked against.

**Why Verilog, not Hardcaml:** every check here consumes Verilog (Verilator, SymbiYosys, Yosys's
equivalence, Tiny Tapeout's flow), and the role a generator language plays, a higher-level
description to check the RTL against, is the Python model, which also runs the programs.

## How it was verified

The rule: **every check has a judge that did not write what it judges, and every judge is
checked in turn.**

![Who checks what](docs/figures/judges.svg)

- **The specification runs.** `sim/model/` implements ISA.md and HOST.md; its tests check it
  instruction by instruction against the documents. Where RTL and model disagree, the documents
  decide.
- **Programs, judged by others' rules.** Reference devices written from the protocols'
  specifications (a CAN node, a USB host, an ISO 7816 card...), and sigrok's decoders, written by
  another project, reading the same pins. **tested**
- **RTL against the model, every clock.** Verilator beside the model: one SM with random
  programs; the chip core with 1, 2 and 4 SMs, host bursts, stops, and a feeder that loops the
  PAU's pins back with wire delay and glitches; the Tiny Tapeout top through its pads; every
  program test with the RTL in the bench. Coverage: 98.8 % of the RTL's lines, 98.6 % of its
  branches, 79 % of its toggles (the delay lines' tap bits move only as far as the edges
  reach); the 16 points never reached are listed with their cause in
  [test/lockstep/mutation.md](test/lockstep/mutation.md). **tested**
- **The tests, tested.** 60 single-operator mutants of the RTL, drawn at random: the lockstep
  benches kill 52, the proofs and cocotb 4 more, 2 are equivalent. **56 of 58 killed** (95 %
  interval 88-99.6 %). The two survivors need corners no bench reaches (a PAU reconfigured mid-
  transmission; two edges in the clock RX turns on at the fastest rate), explained in
  [test/lockstep/mutation.md](test/lockstep/mutation.md). **tested**
- **Formal.** Pin masks, FIFOs, the timed-write queue, the placer's select, input delivery and
  ordering, the encoder against metastable latches, an ISA checker written apart by another
  model from the documents alone (it found one RTL bug no lockstep bench had: a comparison at
  exactly 2^31 ticks), the host's two-clock write path, the SRAM macros against the flip-flop
  models. The proofs have cover properties and planted bugs they must reject, but for the host's
  write path and the second proofs of the placer and of delivery. **proved**
- **How many bugs are left.** Two teams, a fresh Claude session and Gemini, hunted apart in copies
  of the repository with one brief; a bug both found is a recapture. Round 1: 10 and 16 bugs, 6 in
  common, so about 26 in all (95 %: 21-42) by Chapman's estimate, a floor, not a count. Of the 20
  found, none was in the RTL: 13 in the programs (11 a promise at the edge of a range the tests
  stopped short of), 7 in the tools and tests; each fixed
  ([docs/capture/](docs/capture/README.md), [docs/bugs.md](docs/bugs.md)). Round 2's first team
  found 4 more, all promises of programs or tests at the edge of a range (`skew.asm`,
  `edges2.asm`, `swd.asm`, `test_skew.py`), each fixed; its second team has not run yet, so round
  2 has no estimate. **tested**
- **Netlists against each other** (`test/lec/lec.sh`): each netlist cut at its state, the miter
  swept by ABC, on the submitted layout's netlists. The routed netlist equals the synthesized
  one on all 11138 cut ports; the RTL equals the synthesized netlist on 11119 of them, the 19
  left undecided, not refuted: among the 323 the sweep leaves (the low bits of products: event
  times, the placers' fine select), each given an hour of SAT. A planted bug on each side must
  fail. **proved**, 19 ports open

What found the bugs that mattered: the fuzz on one seed (a masked write escaping its mask), the
lockstep once it loaded PAU programs, gate level with routed delays (three placer and reference
bugs no model could see), the ISA checker (the 2^31 comparison), the board (an I2C master
losing arbitration to a slow open-drain rise crossing the input threshold twice).

## Verifying time

The delay lines are the one part whose behaviour *is* their delays, so they are checked where
the delays are: on the hardened netlist.

- **At gate level with routed delays** (OpenSTA's SDF for each corner, `test/gl_sdf.py`): the
  timed cocotb tests check intervals, fitting one latency per polarity; an input tap is about
  89 ps (the reference line holds 108 rising and 117 falling taps a half clock), a placer's 59 ps
  (typical, the submitted layout: `test/timing/v1-safe.txt`). The chip's self-test (each
  fraction placed and measured back): worst residual 200 to 279 ps over the corners and
  polarities. **tested**
- **A placed edge in picoseconds** (`test/timing/placer_ps.py`): every select's path traced
  through the routed SDF of the submitted layout (gds run 46862234270), every instant checked:
  ±125 / 189 / 197 ps (fast / typical / slow) with nominal delays and the best gain; ±298 ps
  typical with the gain off by the reference line's worst bias (1.1 %); ±402 ps with every arc
  anywhere in STA's range. **proved under STA's delays**
- **The input corrected from the host** (`test_code_density`, gate level on the submitted
  layout; `board/density.py` on the FPGA): in raw mode the chip hands over each edge's tap code,
  and a table built from how often each code comes up replaces the chip's conversion. At gate
  level, on edges not used to build it, the INL went from 1.8 to 2.9 ticks peak to peak (138 to
  229 ps; the input lines' gain against the reference line) to 0.7 to 0.9 (56 to 68 ps), and the
  single-shot spread from 68 to 88 ps to 30 to 48 ps, in every corner. On the FPGA's uneven carry
  chains, 25 to 14 ticks (3.6 to 2.1 ns) and 1.23 to 0.61 ns, the rest one tap no table can split
  ([figure](docs/figures/density_inl.svg)). No new hardware: the silicon's lines get the same.
  **tested**
- **Mismatch** (`test/timing/monte_carlo.py`, 1000 chips, each cell arc scaled by N(1, 5 %)):
  after calibration (one gain from the chip's mean slope, a latency per output and polarity) an
  edge within ±157 / 255 / 298 ps (median / 99th percentile / worst chip; typical corner, the
  submitted layout). Most of the error is the layout's: with no mismatch the four outputs and
  polarities are already 169 to 199 ps. **tested** (the 5 % is an assumption)
- **Metastability** (`test/timing/latch_tau.py`, ngspice on the PDK's transistor models): the
  latches' tau is 13.8 ps typical, 31 ps slow; mean time between failures of the whole chip 1e104
  years typical, **0.13 years in the slow corner** (the submitted layout's 1.67 ns budget), and
  the encoder outvotes a wrong latch (`tick_enc.sby`). **tested** / **proved**
- **Sealed predictions** (`test/silicon/predictions.json`, sha256 `07f5c000...`, committed
  2026-12-01): taps per clock 130-350, every pin's scale 0.99-1.04, worst residual ≤ 340 ps, each
  with its basis. `test/silicon/compare.py` checks the first chip's measurement against them;
  nothing in the file changes after it arrives. Their basis is the earlier layout's gate level
  (self-test 178 to 260 ps); on the submitted layout the same tests give 200 to 279 ps and scales
  1.006 to 1.029, inside both bounds. **silicon only**

## Flexibility, shown blind

- **A held-out round** ([flex/heldout/](flex/heldout/PREREG.md)): 8 protocols drawn from sigrok's
  decoders by a public randomness beacon at a round fixed in advance (drand 34469812,
  2026-12-02 12:00 UTC), each handed to a fresh agent told to use only the manual and the simulator,
  judged by hidden tests sealed by hash before any solver started. **7 of 8 passed** (predicted
  6): an AC '97 controller on the codec's bit clock, the SuperH AUD debug port at 10 MHz, an SD
  bus host, DMX512, RC-5 with its 36 kHz carrier, an AM2302 sensor, a stepper driver; 30 to 174
  instructions each, and each also passes in lockstep with the RTL. The failure, the EM4305
  reader, sent every 0 half an RF period short, so its frame drifted off the bit grid; the
  solver's own decoder checks resynchronized on each gap and missed it. Each hidden test ran
  once, as handed in; the whole round, prompts, programs and outputs, is in
  [flex/heldout/round1/](flex/heldout/round1/results.md). An earlier pre-registration, withdrawn
  before its draw, is kept in [flex/withdrawn/](flex/withdrawn/README.md). **tested**
- **Two protocols at once on the one SM** ([programs/bridge/](programs/bridge/)): UART in to SPI
  out, and SPI in to UART out. The PAU runs one protocol on its own bit clock while the program
  runs the other. Judged by the reference devices and sigrok on both sides, in lockstep with the
  RTL, and on the board against a Pico's UART and SPI with a logic analyzer: 12 trials of 12
  (`board/captures/bridge.txt`). **tested on the board**
- **The ticks off** (`test/ablation/`): with the placers' gain at 0 every edge goes to the clock.
  23 of 29 test files keep every function (8 lose only tick-exactness); 6 lose one: the skew
  meter, the logic analyzer's sub-clock timing, the self-test, autobaud's precision, the Ethernet
  receiver at 100 ppm, SWD's turnaround. That is what the ticks add. **tested**

## Experimental: the learner

`sim/learn/learn.py` writes a receiver from a recording of a line: bit time, line code, CRC,
clock pin. On 10 recordings drawn from sigrok's test dumps, keyed blind by another agent and
hashed before the run, it learned **1 of 9** (predicted 5;
[flex/learn/round1/](flex/learn/round1/README.md)). Each failure is analysed in the round's
README: one-frame recordings, a near-edge heuristic, frame splitting on a noisy line, two formats
its families do not cover; for one (USB PD) no cause was isolated. It works on the formats it was
written on and is kept as an experiment, not a claim.

## Limits

- **One state machine.** Several SMs, their IRQs and shared pins are modelled and tested in RTL,
  not on this chip.
- **Resolution is a tick; accuracy is a few taps** for placed edges (±189 ps typical, about 3
  placer taps, more on a real chip's mismatch: above), and up to a few percent of the travel for
  measured ones: the input lines have no gain trim, and with the chip's own conversion read an
  edge up to 2.9 ticks off at gate level, by where it falls in the clock; a host table takes that
  to under a tick (above). **tested** at gate level; **silicon only** for the value.
- **The clock's jitter and duty cycle are in every tick.** The demo board's clock comes from the
  RP2350; its jitter is not known here. A 51 % duty cycle moves edges measured in one half by
  about 2.6 ticks. **silicon only**
- **Output placement is shown in simulation only.** The FPGA build has no placers; on the board
  outputs land on its clock. **tested** at gate level, not on hardware.
- **Metastability in the slow corner**: a latch is still unresolved when its encoder samples
  once in 0.13 years for the whole chip. The encoder outvotes a wrong latch (`tick_enc.sby`) and
  its flip-flop has a clock to settle, so this bounds, rather than counts, wrong codes.
  **tested** in simulation.
- **Reset and four timing constraints are argued, not timed** (`src/tick.sdc`): the
  unsynchronized reset (every SM stopped at its release), the latches' data inputs (they sample
  their line asynchronously), the outputs' false path (the lines are delays by design), the
  reference line's first tap (the clock as data), the encoders' reduced hold uncertainty. **argued**
- **Four placer patterns** differ from the model (consecutive-clock edges on one pin, among
  others); the model counts them in every program test and the report fails on any: none occur.
- **Common mode.** The model and the RTL were written by the same agents from the same
  documents. The judges outside that: reference devices from the protocols' specifications,
  sigrok, the Pico's peripherals, a PC's USB and Ethernet stacks, and the ISA checker written
  apart.
- **The learner** generalizes poorly beyond the formats it was written on (1 of 9, above).

## On silicon, first

With the board's host driver (`board/`) unchanged ([docs/info.md](docs/info.md)): bring-up (SPI,
memories, FIFOs, IRQ); the lines' raw codes (`TICK_CFG[0] = 1`) swept by an edge from a delayed
copy of the clock, giving each tap's width and the reference line's length; the placers' gain
from a placed edge looped into a timed input; each pin's latency per polarity; the clock's jitter
against a clean external clock. The predictions above are checked then. If the lines disappoint,
a gain of 0 makes it a clocked chip: every protocol with a few clocks a bit keeps working, as on
the FPGA; what needs the ticks is what the ablation above lists (10BASE-T reception at 100 ppm,
SWD at 1.6 MHz, the skew meter and the other measurements).

## How AI was used

A human set the direction (the problem, time as data, the decision to build it, the principles)
and did the physical wiring. From the instruction set on, **Claude** (Anthropic) planned, wrote
the documents, most of the model, RTL and harnesses, and decided what to accept; **Gemini**
(Google) took scoped tasks in worktrees of their own with a written brief, wrote the ISA checker
from the documents alone, and hunted bugs as the second capture-recapture team. Each checked the
other: every Gemini change was read as a diff and run through the suite before it was
committed, and Gemini's ISA checker and bug hunt judged Claude's RTL and programs.

The method mattered more than the models: a runnable specification, a judge outside the design
for every check, the judges mutation-tested, rounds pre-registered and drawn by a public beacon,
failures published with their causes, and a board.

## Check it yourself

`./reproduce.sh` runs every check above in the container (`Containerfile`, podman or docker);
`./reproduce.sh --gds DIR` adds the ones that need a hardened run (sign-off, gate level, LEC,
placement in picoseconds, Monte Carlo, metastability). Random data comes from fixed seeds, so a
failure repeats; `TICKSPLITTER_SEED=<n>` draws new ones. The browser simulator runs the model on
example programs: <https://theotacconi.github.io/ticksplitter/>.

Tools: Python, Verilator, Icarus Verilog, cocotb, Yosys, SymbiYosys, ABC, LibreLane (OpenROAD,
Magic, KLayout) on IHP-Open-PDK, ngspice with OpenVAF, nextpnr and Apicula for the FPGA,
MicroPython on the Pico, sigrok.
