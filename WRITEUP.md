# Ticksplitter: how we built it, and how we checked it

[ARCHITECTURE.md](ARCHITECTURE.md) tells how the chip works and [MANUAL.md](MANUAL.md) how to
program it. This page tells the rest of the story: what is new, how we made sure it does what we
say, and what we don't know yet.

## The idea, in one paragraph

A programmable I/O block like the RP2040's PIO times a pin by counting clocks. A bit time that
isn't a whole number of clocks gets rounded, and an input edge is only known to the clock that saw
it. **Ticksplitter makes time data.** A program computes the instant a pin must change, in ticks of
1/256 of a clock (78 ps at 50 MHz), and the chip puts the edge there through a delay line. An
input edge comes with the instant it happened, measured by delay lines photographed twice a clock.
The lines are ordinary standard cells, kept honest by a third line that measures them against the
clock.

What that buys:

- **Any rate, exactly.** 115200 baud from 50 MHz is 434.03 clocks a bit. A clocked PIO counts 434
  (64 ppm fast) or alternates 434 and 435; here every edge lands on its instant. 10BASE-T's
  half-bit of 2.5 clocks works at 50 MHz.
- **Measurement.** On the FPGA build, a 3.89 m cable read 21.11 ns, steady within 0.02 ns while a
  hair dryer slowed the lines by 8.6 %. A Raspberry Pi Pico answered an edge in 34.9 ns.
- **A protocol is still a program.** 24 protocols and a logic analyzer, 7 to 161 instructions each.

And what it costs. Most protocols don't *need* an edge between clocks to work: a clocked PIO gets
the same average rate, with an edge up to a clock off. The ticks buy measurement and edges without
that clock of jitter. They cost area: with 32-bit time everywhere, a second state machine no longer
fit, so the chip runs one protocol at a time (or two, with the PAU's help) where an RP2040 PIO block
runs four. None of the parts is new on its own (TI's high-resolution PWM and capture, XMOS's timed
ports, time-to-digital converters on FPGAs); putting placing, measuring and calibrating under one
small open instruction set is.

## Where it came from

It started as openPIO (tag `openpio-v3` in this history), an open PIO with the same line layer, on
the same Tiny Tapeout slot. It could place an edge only on a clock, and couldn't say *when* an input
edge arrived. On 2026-11-24, before changing anything, we checked four things: how long one buffer
is in this process (46 / 68 / 109 ps, fast / typical / slow), whether a simulated line with its
latches and its calibration measured well (13 to 33 ps rms), whether the same idea worked on a real
FPGA (it measured a Pico's edges, and the clock-fed reference line cut the error from 191 to 106 ps),
and whether it fit (openPIO with the lines routed and signed off). All four said yes.

Then we went in this order: the instruction set and the host interface written as documents; a
Python model of them; the assembler; every program rewritten for a timeline and passing on the
model; the Verilog; the layout. The model came first, so that every later step had something exact
to be checked against.

## The rule: every check has a judge

The chip was written with a lot of help from AI agents (more on that at the end). That makes one
rule essential: **nothing is trusted because of who wrote it. Every check has a judge that didn't
write what it judges, and every judge is checked in turn.**

![Who checks what: each judge on the left checks the part in the middle](docs/figures/judges.svg)

- **The specification runs.** The Python model in `sim/model/` *is* the instruction set and the host
  interface, and its tests check it instruction by instruction against the documents.
- **The Verilog against the model, every clock.** Verilator runs the Verilog next to the model with
  random programs, host bursts, stops and starts, and every program test: every pin, every clock,
  must match. The tests reach 98.8 % of the Verilog's lines and 98.6 % of its branches.
- **The tests, tested.** We planted 60 random small bugs in the Verilog: the benches caught 56 of
  the 58 that change behaviour (the two survivors need corners no bench reaches, listed in
  [test/lockstep/mutation.md](test/lockstep/mutation.md)).
- **Programs, judged by others' rules.** Each protocol is tested on its pins against a reference
  device written from the protocol's specification (a CAN node, a USB host, an I2C target...), and
  sigrok's protocol decoders, written by another project, read the same pins.
- **Formal proofs.** For every possible input, a solver proves that a program can't touch a pin
  outside its mask, that the FIFOs lose nothing, that every input edge gives one event, that a timed
  write leaves in its clock or says it's late. An instruction set checker written apart, by another
  AI model, from the documents alone, found one bug no other bench had (a comparison at exactly
  2^31 ticks).
- **The netlists against each other.** The routed layout's netlist equals the synthesized one on
  all 11138 cut points; the synthesized one equals the Verilog on 11119, with 19 left undecided by
  the solver and none refuted.
- **Counting the bugs we missed.** Two teams (a fresh Claude session and Gemini) hunted bugs apart,
  in their own copies. A bug both found is a "recapture", the trick ecologists use to count fish:
  10 and 16 bugs found, 6 in common, so about 26 in all (21 to 42). None was in the Verilog; all
  were in the programs and the tools, and all were fixed ([docs/bugs.md](docs/bugs.md)).

## Checking time

The delay lines are the one part whose behaviour *is* their delays, so we checked them where the
delays are: on the final layout, with the delay of every routed wire and gate.

- **Placing an edge.** We traced every possible select of the placers through the routed delays:
  an edge lands within ±189 ps of its instant on a typical chip (±125 fast, ±197 slow), and within
  ±298 ps if the calibration is off by its worst bias.
- **Measuring an edge.** In gate-level simulation, a measured edge is read with 68 to 88 ps rms of
  error. A host can do better: in raw mode the chip hands over each edge's tap number, and a table
  built from how often each number comes up brings it to 30 to 48 ps, with no new hardware.
- **Chips that aren't identical.** 1000 simulated chips, every gate's delay randomly off by 5 %:
  after calibration, a placed edge is within ±255 ps on 99 % of them.
- **A latch that can't decide.** When an edge hits a latch just as it closes, the latch can hang
  in between. We simulated the latches with the transistor models: on the whole chip that leaves an
  undecided latch once in 0.13 years in the slow corner (and practically never in the typical
  one), and the majority of three outvotes it.
- **Sealed predictions.** Before the chip exists, we wrote down what we expect to measure on it
  (taps per clock, the scale of every pin, the worst error) and sealed the file with its hash
  (`test/silicon/predictions.json`). When the chip comes back, we compare, and the file can't
  change.

On the FPGA board (a Tang Nano 20K, its delay lines built from the FPGA's carry chains, against a
Raspberry Pi Pico) we showed the measuring side on real hardware. The placing side can only be shown
on the chip: the FPGA's pins have no line to place edges with.

## Is it really flexible? A blind test

Saying "any protocol is just a program" is easy. So we tested it blind. A public randomness beacon,
at a round fixed in advance, drew 8 protocols from sigrok's list of decoders. Each one went to a
fresh AI agent that had only the manual and the simulator, and was judged by hidden tests sealed by
hash before any agent started. **7 of 8 passed** (we had predicted 6): an AC '97 controller, a
SuperH debug port, an SD bus host, DMX512, an RC-5 remote, an AM2302 sensor, a stepper driver. The
one that failed, an EM4305 RFID reader, drifted off the bit grid. Everything, prompts, programs and
outputs, is in [flex/heldout/round1/](flex/heldout/round1/results.md).

We also turned the ticks off (every edge forced to a clock) to see what they really add: 23 of 29
test files keep working; the 6 that lose something are exactly the timing ones (the skew meter, the
logic analyzer's fine timing, the self-test, autobaud's precision, the Ethernet receiver at
100 ppm, SWD's turnaround).

An experiment went the other way: [sim/learn/learn.py](sim/learn/learn.py) writes a receiver from
a recording of a line. It works on the formats it was written on, but in a blind round on
recordings it had never seen it learned only 1 of 9, so we keep it as an experiment, not a claim.

## The evidence, in one table

**Proved** means a formal tool, for every input; **tested** means run against a judge that didn't
write the design; **silicon only** means we can't know before the chip.

| Claim | Level | Where |
|---|---|---|
| The Verilog does what the model does, every clock | tested; 56 of 58 planted bugs caught | [test run](https://github.com/theotacconi/ticksplitter/actions/runs/46862234323), [nightly fresh seeds](https://github.com/theotacconi/ticksplitter/actions/workflows/fresh.yaml) |
| 24 protocols run as programs on one state machine | tested: 171 tests, reference devices and sigrok | [test workflow](https://github.com/theotacconi/ticksplitter/actions/workflows/test.yaml) |
| A fresh agent with only the manual writes a protocol: 7 of 8 | tested, blind | [flex/heldout/round1/](flex/heldout/round1/results.md) |
| Pin masks, FIFOs, input events, the write queue | proved | the test run's formal job |
| A placed edge within ±189 ps (typical) | proved under the routed delays; tested over 1000 chips | `./reproduce.sh --gds` |
| The layout's netlist is the Verilog | proved, 19 points open | `test/lec/lec.sh` |
| It builds and closes timing at 50 MHz in every corner | tested by Tiny Tapeout's flow | [gds run](https://github.com/theotacconi/ticksplitter/actions/runs/46862234270) |
| A PC enumerates it as a USB device; a PC's Ethernet port links up | tested on the board | [logs](board/captures/), [video](https://youtu.be/clk2Zd6cd1s) |
| The real taps, scales and errors of the lines | silicon only: sealed predictions | `test/silicon/` |

## What it can't do

- **One state machine.** Several are modelled and tested in Verilog, not on this chip.
- **Resolution is not accuracy.** The chip counts in ticks, but a real edge lands within a few
  taps of its instant, and a chip's mismatch adds more. The numbers above are simulation; the real
  ones come with the chip.
- **The clock's jitter is in every tick**, and we don't know the demo board's yet.
- **Placing edges is shown only in simulation.** The FPGA build has no placers.
- **Same authors.** The model and the Verilog were written by the same agents from the same
  documents. That's why the judges that matter most are outside: the protocols' specifications,
  sigrok, the Pico, a PC's USB and Ethernet stacks, the checker written apart.

## When the chip comes back

With the same host software as the FPGA: bring-up (SPI, memories, FIFOs); the lines' raw codes
swept by an edge, giving every tap's width; the placers' gain from an edge looped back into a timed
input; the clock's jitter. Then we open the sealed predictions. If the lines disappoint, a gain of 0
turns it into a clocked chip: every protocol with a few clocks a bit keeps working, as on the FPGA.

## How we used AI

A human set the direction (the problem, time as data, the decision to build it, the principles)
and did all the physical wiring. **Claude** (Anthropic) planned, wrote the documents, most of the
model, the Verilog and the tests, and decided what to accept. **Gemini** (Google) took scoped tasks
with a written brief, wrote the instruction set checker from the documents alone, and was the second
team of the bug hunt. Each checked the other.

The method mattered more than the models: a specification that runs, a judge outside the design for
every check, the judges themselves tested, blind rounds drawn by a public beacon, failures published
with their causes, and a real board on the bench.

## Check it yourself

`./reproduce.sh` reruns every check above in a container (podman or docker is the only thing to
install); `./reproduce.sh --gds DIR` adds the ones that need the layout. Random data comes from
fixed seeds, so a failure repeats; `TICKSPLITTER_SEED=<n>` draws new ones. Or just open the
[browser simulator](https://theotacconi.github.io/ticksplitter/).
