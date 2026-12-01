# Agent Notes

`Ticksplitter` is a protocol emulator chip where time is data: a pin change carries the instant it must happen at, an input edge comes with the instant it happened at, both to a tick of 1/256 of a clock (78 ps at 50 MHz), measured by tapped delay lines in standard cells. It targets Tiny Tapeout (IHP 130nm CMOS5L, 8x4 tiles) and the Gowin FPGA of the Tang Nano 20K. It grew out of openPIO (tag `openpio-v3`, github.com/theotacconi/openPIO), a cycle-accurate 16-bit PIO with a parametric line layer: what openPIO learned is in `KNOWLEDGE.md`; read it before an architectural, timing or physical choice.

## Goals

* Entry for the protocol emulator ASIC competition (`COMPETITION.md`: local only, never committed), due **2027-01-18**: public repository with RTL, tests, a passing Tiny Tapeout GDS and precheck, the architecture and ISA documentation, the assembler with example programs, a write-up of the verification and of how AI was used.
* Judging: flexibility first (the chip runs protocols it was not designed for), then the protocols shown, what the architecture makes possible, and how it was designed and verified.
* Beyond the competition: a protocol emulator useful in the real world (robotics, automation, debugging), on silicon and on FPGA. The measure is flexibility: ideally any existing serial protocol can be written for it, and the more protocols the programs prove, the better.
* Priorities, in order: correctness and timing determinism, closing timing and area, features. Every instruction takes a known number of clocks: no unmodeled latency or branch penalty.
* The ISA is the timeline ISA, Ticksplitter v1 (`sim/model/ISA.md`, `HOST.md`; decided by Claude under the user's delegation of 2026-11-24, after a review by Gemini). The code is ported in order: assembler and model (with their tests), bench and programs, learn.py, then the RTL; each step removes the v3 code it replaces. Until a step lands, the tests that depend on it (the programs, the RTL lockstep) fail; the model tests stay green at every commit. The ISA changes only by the user's decision. Every spec feature is exercised by at least one program; a feature without one gets a program, not silence.
* Sizes that the silicon fixes but an FPGA could grow (number of SMs, FIFO depth) are RTL parameters, set for the chip in its top level.
* Silicon: 8x4 tiles (final for the March 2027 shuttle), signed off at 20 ns (50 MHz) in every corner, setup and hold (2026-11-24: `src/signoff.sdc`, with a proven 2-clock path from the host's write data). The project's clock is 50 MHz (info.yaml clock_hz). Measure the cell area of any addition (Yosys + CMOS5L Liberty) before committing to it, and run global routing before saying it fits (`KNOWLEDGE.md`, Physical design).

## Reference model

* `sim/model/` is the specification: `ISA.md` and `HOST.md` in prose, `emu.py` (one SM) and `chip.py` (SMs, shared pins, host registers, SPI) executable, `asm.py` the assembler, `host.py` the SPI driver.
* The RTL matches `chip.py` clock for clock on the pins and on every host-visible register (`ISA.md`, Timing within a clock). When they disagree the RTL is wrong, unless the model is: then fix spec, model and tests together, in one commit.
* Spec changes (`ISA.md`, `HOST.md` and the model's behaviour) are the user's decision: propose them with their cost and benefit, do not make them unasked.

## Hardware rules

* Every flip-flop has a synchronous active-low reset (`rst_n`), except memory arrays: the IMEM and the FIFO SRAM, and their flip-flop models, which must not be reset either. The host writes every IMEM word it executes.
* Hard macros only behind a module with a portable flip-flop model of the same ports, cycle-equivalent while the SM runs (`imem_sram.v` / `imem.v`). The model is used by RTL simulation, formal, lockstep and the FPGA; `info.yaml` lists the macro version. Macros: IMEM (256 words) and FIFO data, both `RM_IHPSG13_1P_256x16_c2_bm_bist` (BIST and bit-mask pins tied off); CMOS5L uses the SG13G2 SRAM library. Each one goes in `src/config.json` (`MACROS`, `PDN_MACRO_CONNECTIONS`); `flow/odb_stripes.py` powers every macro. No other vendor primitives.
* The number of SMs is a parameter (the model allows 2 or 4); the chip has 2 unless 4 fit.
* The PAU holds generic primitives only. A feature joins it when (1) it is generic: parameters, not a protocol's format; (2) two real protocols, or a family, use it; (3) the SM cannot do it in software at the speed those protocols need; (4) its measured area is small. Protocol-specific encodings (a field layout, a Gray code) stay in programs.
* The ISA has 16 pin positions; the top level maps them to pads and reports the map in PADS_OUT / PADS_IN / PADS_BIDIR (HOST.md, Pins). The core never knows which pads exist.
* No combinational path from an input pin to an output pin: inputs pass the 2-flip-flop synchronizer.
* An output pin that can clock a device comes from one flip-flop, never logic of several that change in the same clock: the PAU's bit clock glitched on the board where a bit started after idle (`t_act` and `t_half` together), and an SPI device sees a glitch as an edge. Ticksplitter registers each pad's value (`pad_q` in `ticksplitter.v`, from the next clock's latch, PAU override and PIN_INV).
* Timing lessons from the v1 hardening (CMOS5L slow corner, 20 ns):
  * The SRAM's clock-to-output (up to 5.3 ns) starts the critical path: keep the logic from the IMEM output to the next PC short. The four condition values depend only on state, not on the instruction: compute them while the IMEM reads, so the instruction only selects one.
  * Register wide comparisons (CRC == CRC_RES).
  * No ripple chains over the bits of a word: v1's NRZI / stuffing encoder had to be rewritten as parallel per-bit windows (`d7ad5b1`, proven equivalent then; the v3 encoder takes a bit a strobe).
  * High-fanout enables need the wire-length repair of `src/config.json`. Design repair sees all three corners, but on estimated parasitics: the placement and global-route estimates put about half the extracted capacitance on some nets, so margins are wide (`src/config.json`) and setup is repaired after global routing too.
  * The SRAM pins' limits (A_DOUT 0.064 pF, inputs 0.476 ns slew typical) are seen by the repair only through estimates, about half the routed capacitance: margins and maximum wire lengths only moved the violations (A_DOUT on 8x4; REN / WEN / DIN on 6x4). A buffer sits at every SRAM signal pin (`flow/odb_sram_buf.py`), so the long net ends at a standard-cell input (2.5 ns).

## Quality Rules

* Write clean, idiomatic, fully synthesizable Verilog-2001. No SystemVerilog constructs that break Yosys or open-source toolchains.
* Do not introduce slop: avoid speculative wrapper glue, dead ports, fake parameterized features that will never be used, workarounds that patch bugs in tests instead of fixing the root cause in the datapath, fragile code that only patches specific cases, dead or useless code, and code far more complicated than it needs to be.
* Keep the implementation small, sharp, easy to understand. Try to write elegant code in a state of grace. Don't settle for the first thing that comes to mind, try to find the most minimal and better working design.
* Prefer comments beside the implementation over separate design documents.
* Code comments must be terse, dense, and physically informative: annotate clock edges, setup/hold cycles, protocol bit phases, and non-obvious mux priorities directly in the RTL.

## Git & Commit Discipline

* Make small, atomic, logical commits. Do not lump multiple unrelated modules, bug fixes, or refactors into a single massive commit.
* Commit messages follow conventional commits:
  * `feat(alu): implement 16-bit REV and ADD logic`
  * `fix(shifter): prevent OSR underflow on 16-bit shift count`
  * `test(uart): add cocotb framing error testbench`
  * `docs(agent): update pin mapping interface`
* Always run the linting check and relevant unit/lockstep tests **before** staging and committing files.
* Never commit scratch virtualenvs, compilation artifacts (`*.pyc`, `*.vcd`, `*.vvp`, `obj_dir/`), or temporary dump files. Keep `.gitignore` strictly honored.

## Layout

* `sim/model/`: the specification and reference model (above).
* `sim/learn/`: `learn.py` finds a protocol's parameters from a recording of the wire: async serial (with the RX and TX programs; breaks, as LIN's and DMX's, only when asked), self-clocked frames (line code, stuffing, sync bits, CRC by polynomial gcd; an RX program that passes the bits on with the CRC's verdict, RX left on between frames when nothing carries over), clocked lines (clock, SPI mode, data shifted at an edge or while the clock rests, select pin or pauses, CRC; an RX program through the PAU's external clock), pulse-width codes (the pulse that carries the bits, its widths, the leader, the CRC; an RX program that times each pulse with timed WAITs); `test/learn/` checks it against the reference devices and the chip's own recordings.
* `programs/<protocol>/`: `*.asm` programs, each with a `test_*.py` that runs it on the chip model; `programs/README.md` is generated by `programs/report.py`.
* `test/shared/`: `devices.py`, reference devices written from the protocol specifications (UART, SPI, I2C, USB, CAN, ...), `bench.py` the pin-level bench, `test_devices.py` their own tests.
* `test/model/`: tests of the ISA, the assembler and the chip model.
* `src/`: RTL, Tiny Tapeout top `tt_um_theotacconi_ticksplitter.v` (core `ticksplitter.v`, SM `ts_sm.v`, PAU `pau.v`, timed inputs `tick_in.v`, delay lines `tick_line_cells.v` with their timing models in `tick_line.v`); `src/config.json` and `src/pdn_cfg.tcl` with `librelane_plugin_ticksplitter_pdn.py` and `flow/odb_stripes.py` (the SRAM power), `librelane_plugin_ticksplitter_place.py` with `flow/odb_seed.py` (each SM's cells start global placement in their own half) and `flow/odb_sram_buf.py` (a buffer at every SRAM signal pin: max capacitance out, max slew in) configure the hardening; the plugins stay in the repository root, where LibreLane finds them, and the OpenDB scripts they run are in `flow/`.
* `test/test.py`, `test/tb.v`, `test/Makefile`: cocotb tests of the chip through its pins (RTL, SRAM model, gate level). `test/lockstep/`: the RTL as a Yosys netlist stepped against the model every clock. `test/formal/`: the FIFOs pass every word once, in order, unchanged, with any SRAM that keeps its contract (SymbiYosys k-induction, `fifo.sby`, the properties in `fifo.v` under `ifdef FORMAL`); the host's write data as a 2-clock multicycle path, by Yosys equivalence of the chip with and without it (`host_wdata_top.ys`).
* `fpga/tang_nano_20k/`: FPGA wrapper and build.
* `board/`: the chip or the FPGA from the PC: a Raspberry Pi Pico as USB-to-SPI bridge (`pico/main.py`, MicroPython), `board.py` with Chip's `spi` for `host.py` (`Model`: the same over the model, recordings played on its pins), `bringup.py` the first checks, `listen.py` a logic analyzer's recording (sigrok `.sr`) to a learned receiver on the board, `test_board.py` both on the model.
* Human docs: `README.md` (what it is, quick start), `ARCHITECTURE.md` (how it works), `MANUAL.md` (programmer's manual, its encodings checked by `test/model/test_manual.py`), `WRITEUP.md` (how it was designed and checked), `docs/info.md` (datasheet), `board/DEMO.md`. Plain, short, for people; no openPIO. `docs/diagrams.py` draws `docs/architecture.svg` and the block drawings of `docs/blocks/`.
* `src/tick_in.v` (an input's edges to a fraction of a tap, twice a clock), `src/tick_line.v` (the tick line's simulation model) and `src/tick_line_cells.v` (the same on CMOS5L cells); `test/tick/` checks the channel in every corner.
* `KNOWLEDGE.md`: the project's know-how: decisions and why, timing and physical lessons, verification, protocols, board, the feasibility numbers.
* `docs/`: `info.md` (Tiny Tapeout datasheet, required by the docs and gds workflows), `diagrams.py` and the SVGs it generates.
* `flow/`: the OpenDB scripts the LibreLane plugins run (see `src/`).
* `scripts/`: `dev.sh` (container), `area.sh` (CMOS5L cell area of a design), `area_by_reg.py` (that area charged to the registers it feeds), `sta.sh` (pre-layout slow-corner timing, worst arrival per register, the SRAM's 5.3 ns on the instruction), `tt_signoff.py` (checks a gds run's logs).
* `.github/workflows/`: `model` (Python model and programs), `test` (cocotb on the RTL), `gds` (hardening, precheck, gate-level test, sign-off), `docs`.

Status (2026-12-01): the RTL with one SM on the Tiny Tapeout top (two did not fit the 8x4 tiles; the model keeps 1, 2 or 4), signed off at 50 MHz in every corner by the official Tiny Tapeout flow (tt-gds-action@ttihp27a, PDK 89d42ee) on GitHub and locally, with its precheck: setup +1.06 ns slow, hold +0.095 ns fast (d12be3d: hardened on GitHub; signoff, precheck and gl_test run locally on 2026-11-30, the private repo's Actions minutes spent: tt_signoff.py on the GDS_logs artifact, TT's precheck.py with the PDK's KLayout deck at 89d42ee, `make GATES=yes` on the netlist). Every protocol has a single-SM program (the table's SMs column); `usb_dev.asm` is a USB device a host enumerates, `board/usb_device.py` its board demo (wiring in WIRING.md, section 6). RTL frozen at tag `rtl-freeze` (09a802e; rules in KNOWLEDGE.md, bug log in docs/bugs.md). Proved (k-induction, covers, mutants in `test/formal/mutants.py`): the FIFOs, the pin mask, timed-write placement (`placement.sby`, `placer.sby`), the input path (`tick_in.sby`, `delivery.sby`, `events.sby`), and every one-clock instruction against an ISA checker Gemini wrote from ISA.md alone (`isa.sby`; it found the `passed` bug at `now - T = 2^31`, fixed in 3d1e1a3). Equivalence (`test/lec/lec.sh`, gds run 46502057922): the routed netlist against the synthesis netlist, proved whole; the RTL against the synthesis netlist, 10815 of 11138 cut ports proved, the 323 left (time arithmetic) undecided, not refuted. The SRAM macros' wrappers equal the memories' flip-flop models (`test/formal/sram.sh`, IHP's model). The timed inputs' encoder errs by one tap at most whatever metastable latches resolve to, a stray latch outvoted (`tick_enc.sby`). A placed edge leaves within +-119 / 188 / 197 ps (fast / typ / slow, STA's nominal delays, best G) of its instant plus a fixed latency, every instant checked (`test/timing/placer_ps.py`). The model counts the placers' hazards (`Chip.hazards`: back-to-back placed edges, an untimed change in the held clock, a direction and a level racing, a timed write and a PAU edge sharing a select); `programs/report.py` fails on any, and no program has one. Independent reviews (fresh Claude and Gemini sessions, 2026-11-30) are in KNOWLEDGE.md, Verification. Gate level with mismatch: `gl_sdf.py --mismatch`. The Tang Nano 20K build passes bringup, loopback, peripherals and the demos of `board/DEMO.md`. The user delegated every decision except physical wiring (2026-11-24); push freely (2026-11-29). A PC enumerated the board as a USB device on 2026-11-29 (board/captures/usb_enumeration.txt), and brought a 10BASE-T link up on its link pulses (board/captures/ethernet_link.txt); both are in the six-demo video (https://youtu.be/clk2Zd6cd1s). Next: ROADMAP.md (local), item 2.6 (mutation run), then 3.3.

## Testing

* Model and programs (any change to `sim/model/`, `programs/` or `test/shared/`):
  ```
  for t in test/model/test_*.py; do python3 "$t"; done
  (cd test/shared && python3 test_devices.py)
  python3 test/learn/test_learn.py
  python3 programs/report.py      # commit the regenerated programs/README.md: CI checks it
  ```
* A program is judged only by its pins and the data it exchanges with the host, by the reference devices, never by the emulator's internal state. A new spec feature comes with a program that uses it.
* Independent judges: where sigrok has a decoder for the protocol, the test also reads the pins with it (`test/shared/sigrok.py`, needs `sigrok-cli`) and the data must agree; CRCs of the reference devices are anchored to the CRC catalogue's check values (`test_devices.py`). A judge that disagrees is a finding: fix the program or the reference device, never the expectation alone.
* Fresh data: the tests draw random data from `seeded(n)` (`test/shared/seeds.py`), never `random.Random` directly (but to regenerate the data a committed recording was made with). `TICKSPLITTER_SEED=<n>` mixes every seed with n: a test that fails only on fresh data is a finding too, in the code or in what the test assumed of its data. The `fresh` workflow runs every test and lockstep bench on a new seed every night, with the RTL coverage in its summary.
* RTL (inside the container, `scripts/dev.sh`):
  1. Lint: `yosys -p "read_verilog <src/*.v but the ASIC memories *_sram.v, sram_blackbox.v>; hierarchy -check -top tt_um_theotacconi_ticksplitter; proc; check -assert"` and `verilator --lint-only -Wall` on the same files (with `tick_line.v`, the models: `-Wno-DECLFILENAME -Wno-TIMESCALEMOD -Wno-LATCH`) and on the core alone for `-GN_SM=2` and `4`: no latches but the lines', no multiple drivers, no warnings.
  2. Lockstep against the model, every clock (`test/lockstep/`): `sm_fuzz.py` (one SM against `emu.py`, a Python netlist: random configurations, random words and PAU traffic loops, every host register), `chip_lockstep.py` (the chip core against `chip.py` through Verilator: random programs and host traffic), `programs.py` (every program test with the RTL beside the model), `top_lockstep.py` (the Tiny Tapeout top through its pads, a bit-banged SPI host). A harness change is checked by mutating the RTL (`TS_SRC=<copy of src/>`, set inside the container: `scripts/dev.sh env TS_SRC=... python3 ...`): the bench must catch it. What the benches reach of the RTL: `TS_COVERAGE=<dir>` on the runs, then `python3 test/lockstep/coverage.py <dir> --uncovered`.
  3. cocotb through the pins: `cd test && make -B` (and `IMEM=sram` when the IMEM or FIFO memories change).
  4. Formal: `sby -f test/formal/<proof>.sby` for every invariant or equivalence a timing fix relies on.
* Sign-off: the `gds` workflow green (gds, precheck, gl_test, signoff, viewer) and the `tt_submission` artifact present. `scripts/tt_signoff.py` fails on any DRC / LVS / antenna / capacitance error, or a slew violation or negative setup or hold slack in any corner, slow included.
