# What the project learned

What the project learned the hard way: decisions and why, numbers measured, mistakes not to
repeat. It started as a cycle-accurate PIO (tag `openpio-v3` in this history), and the facts from
that time keep its names. Read the relevant section before an architectural, timing or physical choice. Each
fact names where it was measured; the commits are in this repository's history.

## RTL freeze (tag `rtl-freeze`), lifted 2026-12-02

- Lifted by the user's roadmap of 2026-12-02 (contexts, loopback calibration, verification):
  tag `v1-safe` (15a8e36, src/ as gds run 46688386960, signed off, release with its artifacts)
  is the fallback to submit if a later design does not close. `test/lockstep/v1_equiv.py`
  checks the current core with one SM against it, clock by clock. The rules below held until then.

- `src/` changes only to fix a bug, in this order: a failing test or a counterexample first, then
  the fix, the full regression (Testing in AGENT.md), a gds run. No new hardware feature.
- Properties are not hardware: a proof's properties live in `test/formal/<proof>.vh`, read into a
  module's scope by its one `include` under `ifdef FORMAL` (ts_sm.v, ticksplitter.v); adding one
  touches no `src/` file.
- `ISA.md` and `HOST.md` change only to clarify their text. An ISA or host-interface change, or a
  hardware feature, is a proposal for the user, with its cost and benefit, not a commit.
- Every bug found from the freeze on goes in `docs/bugs.md`: what, the method that found it, the
  fix. Simulation models (`tick_line.v`) and programs are not the hardware, but their bugs go there
  too.
- One state machine on the chip, final: two did not fit 8x4 tiles (Ticksplitter area, below).
  Concurrency is shown in firmware: one SM serving two protocols by scheduling.

## Architecture: decisions that held, and why

- **The SM decides when, the PAU decides how a bit looks.** A fast serial protocol is a point
  in an orthogonal space: bit clock (own, recovered, external) x symbols (a half-bit table) x
  second pin (none, complement, clock) x polarity x stuffing x CRC x bus access (push-pull, open
  drain + monitor), plus a program for the rest. A PAU feature must be generic, used by two
  real protocols, impossible in software at speed, and small (AGENT.md). Pulse codes stay in
  software. An eFPGA was considered and rejected: less flexible in practice for the area.
- **Line code as a table** (PAU_CODE: the action of each half-bit given the bit and the one
  before) instead of an enum: NRZ, NRZI, Manchester, biphase mark, FM0, differential
  Manchester and Miller/MFM are rows of one table. v3 still needed two decoders (level codes,
  transition codes); a timestamped decoder can be one.
- **CRC one bit a strobe, MSB-aligned.** A CRC taking 16 bits a strobe cost about 23k um^2 an
  SM and 11 ns after the IMEM's 5.3 ns. MSB alignment makes every width the same step (the bit
  leaving is bit 31) instead of three 32-bit shifters. The CRC append sends from the CRC
  register itself (feeding the CRC its own top bit only shifts it: it reads 0 once sent).
- **Dropped, with measurements**: a sync-word hunt in the receiver (+7.4k um^2 an SM; the
  program hunts with four instructions a bit), pin groups wrapping past pin 15 (no use), 32-bit
  PAU queues (+16k um^2 an SM with the wrap), STUFF_MODE "a 1 after n 0s" (no protocol), a
  CRC == 0 status (CRC == CRC_RES with 0 covers it).
- **Transition codes from an unsynchronized source**: take a half-bit without an edge
  (3H - 1) / 2 after the last edge, not 1.5H. At H = 3 (10BASE-T from 60 MHz) an edge sampled a
  clock late made 5 strobes read as one half-bit; the rounding rule decodes edges +-0.48 clock
  off at +-100 ppm. With exact edge instants this whole class of problem goes away.
- **FIFOs**: rings in the SM's data SRAM (one port, one request a clock, round robin over TX
  refill / TX store / RX store / RX fetch, each served within 4 clocks), a 4-word front for the
  SM, no bypasses (they only served SM-to-SM traffic and cost arbitration). FIFO_SPLIT (8 n
  words TX) came for Ethernet: a 1518-byte frame needs a 253-word RX FIFO when the line is
  faster than SPI.
- **Host interface**: a host access takes one clock in parallel with the SMs (reads at the
  clock start, writes at the end, the host wins). RX_POP pops exactly `Addr` words: a read word
  is fetched before the slave knows whether it is clocked, so an open burst lost a word. The
  header's MISO is the previous transaction's STATUS (the SM field arrives after MISO's top
  bits).
- **Peers act in parallel**: flags written to the peer are seen from the next clock.
- **Edges of conditions** compared what two strobes saw; the first strobe after a reset sees no
  edge (an edge from the reset state cost four condition multiplexers an SM).
- **IMEM**: 256 words, no pages (JMP's 8-bit target covers it; the host switches programs by
  writing PC). The 256x16 macro is 118.8 um tall vs 64.4 for 64x16: on 6x4 tiles that height,
  not the area, broke routing.
- **Output pins that clock a device come from one flip-flop.** The PAU bit clock glitched on
  the board where a bit started after idle (two flops changing in the same clock); an SPI
  device sees a glitch as an edge. Proven in test/formal/strobe.sby.

## Timing closure (CMOS5L, Tiny Tapeout flow)

- The SRAM's clock-to-output (up to 5.3 ns) starts the critical path: compute what does not
  depend on the instruction (the four conditions) while the IMEM reads.
- Register wide comparisons (CRC == CRC_RES) and the prescaler strobe one clock ahead. No ripple
  chains over the bits of a word (v1's NRZI/stuffing encoder was rewritten as parallel per-bit
  windows, d7ad5b1).
- Yosys' `share` pass (LibreLane 3.1 runs it always: `SYNTH_SHARE_RESOURCES` is declared but
  unused) merges `<<` / `>>` cells used under exclusive conditions. In ts_sm it merged the
  measure's `>> UNIT` with IN's shifters and `<< UNIT` with OUT's: the 32-bit time adder landed
  in front of ISR, OSR and the queue (17.9 ns from the SRAM). Shifts by a register are written
  as mux stages (`delta`, `measure`); adders are not shared.
- ABC sees the SRAM's outputs as arriving at 0 ns, so it maps instruction paths for area: what
  depends only on registers must be computed from registers and picked by the instruction at
  the end (WAIT event's drops and A/B order, the measure, "time at least" as delta - (T - now)).
  `scripts/sta.sh` (pre-layout, slow corner) found each; v3 measured 13.3 ns worst there,
  Ticksplitter's core went 17.9 -> 14.7 ns.
- The slow corner is about 1.57x slower than the typical. The resizer loads all three corners
  (RSZ_CORNERS falls back to STA_CORNERS; its log reads each corner's libraries), yet a looser
  plain clock made the slow corner worse. What worked: place and route at 16.667 ns, sign off with
  `src/signoff.sdc`; 50 MHz in every corner came from a 2-clock multicycle path on the 16 flops
  behind the host's write data, proven by Yosys equivalence (test/formal/host_wdata_top.ys,
  about 6 min). Slow corner +0.115 ns at 20 ns on the v3 layout.
- Ticksplitter's placers made that proof run for hours (2026-11-26): `equiv_simple` proved each
  bit of the select by SAT through two copies of `f * G`, both operands registers, and SAT is bad
  at multiplier miters. `equiv_make` pairs cells by name, then only their operands need a proof,
  but it skips `$` names: `rename -src` on the `$mul` cells before `flatten` (not ts_sm.v's, one
  indexes with the host's data) brought it back to 6 min. A mutant that samples the data every
  clock still fails it.
- `SYNTH_STRATEGY` DELAY 2 and DELAY 0 were worse (bigger, congested, hold violations): AREA 2.
- `SYNTH_ARITH_TREE: false`: Yosys 0.66 (LibreLane 3.1.0.dev3) miscompiles `f[16*tail +: 16] <= d`
  (writes at offset `tail`); the gate-level cocotb test caught it in fifo.v. Fixed upstream by
  0.70. If ever reported upstream, the user files it in their own words (YosysHQ's LLM policy).
- `GRT_RESIZER_SETUP_BUFFER_REMOVAL: false`.
- High-fanout enables need the wire-length repair margins of `src/config.json`; design repair
  sees estimated parasitics at about half the extracted capacitance.
- SRAM pins: max capacitance on A_DOUT and input slew were never fixed by margins, only moved.
  A dont-touch buffer at every SRAM signal pin (`flow/odb_sram_buf.py`) fixed both (worst input slew
  88 % of the limit -> 32 %). Buffer instance names must differ from their nets, or Icarus
  rejects the gate-level netlist (9f0c2df).
- `PL_TIMING_DRIVEN` (off in TT's template) brought one SM from -5.1 to +1.1 ns in the slow
  corner (ts8 -> ts12, with the placers' products from registers): without it the IMEM's paths
  crossed the die three times through wire buffers (4.5 ns of a 23 ns path).
- Arithmetic written as gates (a radix-4 product, a CSA) kept LibreLane's ABC (AREA 2: fraig,
  dch) busy for hours where `*` synthesized in minutes; `scripts/area.sh` and `sta.sh` (a
  different ABC script) do not show it. Write products as `*`.
- A latch bank read by flip-flops at the edge that reopens it is a real race, but its own path
  clears it; the resizer's hold margin on top of the clock uncertainty put 4 ns of delay cells
  on the encoders' shared tail. `src/tick.sdc` lowers the hold uncertainty on those flip-flops.
  `set_false_path -through` a latch's D equals `-to` in OpenSTA (no path continues through).
- Run to run, with the same constraints, the worst slow-corner path moves by about 1 ns
  (ts12/ts13); judge an RTL change by pre-layout STA and the TNS, not one run's worst slack.
- 10BASE-T RX once needed 60 MHz (H = 3 clocks); at 50 MHz the clock-grid Manchester decode at
  H = 2 broke on an edge a clock late. With tick timestamps it runs at 50 MHz (H = 640 ticks,
  2.5 clocks: `eth_rx.asm`).

## Physical design (8x4 tiles, 1.72 x 0.71 mm)

- **Routability, not cell area, is the limit.** Under TT's Metal4 cap Metal3 is the only
  horizontal signal layer; keep it well below ~70 % in global routing. On 6x4 the cliff was
  steep: 312k um^2 of cells routed with 0 overflows, 327k had 26k.
- **Before saying something fits, run global routing.** Area arithmetic said the 256-word IMEMs
  fit on 6x4; global routing gave 13-19k overflows. A run to `OpenROAD.GlobalRouting` takes
  30-90 min and answers it; say "not verified yet" until then.
- **Macro floorplan matters as much as area.** All TT pins sit top left (x 29-187 um). With
  SM0's FIFO RAM inboard: 2203 overflows and shorts over it; at the left edge: 0.
- **Global placement was bistable**: each SM beside its own SRAMs, or the two crossed (77 %
  usage, 6000 overflows, CI past its 6-hour limit); one flop could flip it. Fixed by seeding
  each SM's cells in its own column (`flow/odb_seed.py`, `PL_SKIP_INITIAL_PLACEMENT`). The seed keys
  on net names `g_sm[k]`: renaming the generate block breaks it silently.
- **Decaps before routing** (`flow/odb_decap.py`, after CTS): LibreLane's fill-time decaps shorted
  Metal1. 80 % of the gaps (25k decaps) signed off; 30 % is the fallback if fast-corner hold
  gets thin.
- Things that made congestion worse: blocking the strip under the macros, obstructions over the
  macros, `GPL_CELL_PADDING`, placement density 72 (47-53 helped a little).
- Local hardening (openPIO's `.scratch/ll/`, PDK installed there): `mkcfg.py <work>` builds
  `config_merged.json` as tt_tool does, `run.sh <work> <tag>` runs LibreLane 3.1.0.dev3 in
  podman, `grt_batch.sh` runs variants to global routing in parallel. A full 8x4 flow takes
  2-3 h locally (6 threads); detailed routing is most of it.
- Checks of a GitHub hardening without Actions minutes (done 2026-11-30 for d12be3d): `gh run
  download <id> -n GDS_logs` and `-n tt_submission` still work. Sign-off: `scripts/tt_signoff.py
  <logs>/runs/wokwi`. Precheck: tt-support-tools' `precheck/precheck.py --gds <gds>` with
  `PDK_ROOT` at the PDK commit the action used (89d42ee; the cmos5l DRC deck includes a file from
  `ihp-sg13g2/`, so fetch both `libs.tech/klayout` trees), Python modules gdstk, klayout and
  pyyaml in a venv, and `klayout` on `PATH` a wrapper running the LibreLane container's. Gate
  level: the submission's netlist as `test/gate_level_netlist.v`, `make GATES=yes` in the dev
  container with `PDK_ROOT` holding the stdcell, io and SRAM Verilog models.
- **If the gds job nears GitHub's 6-hour limit** (it takes about 3 h 15 min): harden locally,
  commit the GDS, LEF, netlist and the flow's `pdk.json` in `custom_gds/`, and run the
  `custom_gds` workflow by hand: Tiny Tapeout's custom_gds packaging, then the same precheck and
  gl_test. Tested on gds run 46502057922's files: run 46681147603, gds, precheck and gl_test
  green (the first try failed in gl_test: custom_gds writes only the PDK's name in pdk.json, and
  TT's gl_test installs the version it names).
- v3 on 8x4: about 416k um^2 of cells, 37 % of the core; with 4 TDC channels and 2 placers
  (G3c below) 549k, 54.8 %, still 0 DRC / LVS / antenna.

## Verification: what worked

- Independent reviews (fresh Claude and Gemini sessions on a clone, 2026-11-30) found what the
  suites did not: the open-drain enable, once placed, was a timed output port with no false path
  (`src/tick.sdc` now covers `uio_oe`); `spi_pau_target.asm` shifted its waiting answer out on
  another target's SCK (the PAU ignores CS_N: it is off while deselected, the answer kept in
  the OSR, the edges flushed); the USB device had never run at 50 MHz, because the reference
  receiver sampled only on integer bit times (`rel % bit == bit // 2`: a fractional bit never
  matched, and the host waited forever). A test that only passes at the clock a board happens
  to have is not a test of the chip.

- **The model is the specification** (`sim/model/`), and the RTL matches it clock for clock:
  lockstep through Verilator (ctypes) and through a Python netlist of the Yosys-synthesized RTL;
  random programs and configurations, host traffic, every program test with the RTL beside the
  model, the TT top through its pads by a bit-banged SPI host.
- **Independent judges**: reference devices written from the specifications (not from the
  model), CRCs anchored to the CRC catalogue's check values, and sigrok's decoders reading the
  same pins (17 protocols). A judge that disagrees is a finding: fix the program or the device,
  never the expectation alone.
- **Fixed seeds, plus fresh ones**: every test draws from `seeded(n)`; `TICKSPLITTER_SEED` mixes in a
  new seed; the `fresh` workflow runs everything on a new seed every night.
- **Formal (SymbiYosys, k-induction)**: FIFOs pass every word once, in order, unchanged, with
  any SRAM that keeps its contract; every instruction takes a known number of strobes; the
  registered strobe equals the model's rule; the host data multicycle by equivalence.
- **Gate-level simulation caught a synthesis bug** (above): always run it on the hardened netlist.
- **Check the harness by mutating the RTL**: a bench must fail on a planted bug.
- **Coverage** of the lockstep benches through Verilator (`test/lockstep/coverage.py`): 98.8 %
  of lines, 98.6 % of branches, 79.4 % of toggles (2026-12-02; the 16 unreached points, each a
  stimulus gap, in `test/lockstep/mutation.md`). Merge a module's parameter variants (page
  `ticksplitter__N1` and the 2-SM build are one line), and name each counts file uniquely: pids
  repeat across containers and overwrote one another.
- **Mutation score** (`test/lockstep/mutation.md`, `mutation_judge.py`): 60 random single-operator
  mutants; lockstep kills 52, proofs and cocotb 4 more (`tick_in.v` is invisible to lockstep: the
  chip bench replaces its encoders by model captures), 2 equivalent, 2 survive (a PAU
  reconfigured mid-TX; two edges in RX's turn-on clock at H near one clock). Mutants run up to
  2.5 h each: give the runner a long timeout, or 14 of 60 read as "timeout", not killed.
- **Pin mask by k-induction** (`test/formal/sm_pins.sby`): the plain assertions fail induction
  (an unreachable start with a queued write outside the mask); invariants on the timed-write
  queue's masks and the deferred writes close it at depth 6 in seconds. Yosys's smt2 backend
  reported a false logic loop through `q_t` until `memory_map; splitnets -driver` ran first.
  `f_allowed` (every mask since the last reset) is needed: a queued write keeps its mask.
- **Placement guarantee, proved** (`placement.sby`, `placer.sby`): watch one write, any one (a
  free `f_pick`), and assert at the clock it leaves the queue. Induction needed the queue's own
  facts as invariants (q_c links, h_late = head forced or past) and one about later writes at the
  same instant. A property that let `late` excuse anything let a mutant through: leaving in its
  clock must be exact, leaving later must set late. No solver proves place(a, G) = place(b, G)
  from a = b under a condition (8 x 14 product, hours): assert the operand instead, and let the
  products merge. Limit found: an SM stopped 2^23 clocks (168 ms) with a write queued sees it
  on time again (clocks compare over half the 24-bit wrap); the write leaves 2^24 clocks later.
  Cut modules (`cutpoint`) need their contract assumed, and proved on their side (sm_pins.vh).
- **Input guarantee, proved in three pieces** (`tick_in.sby`, `delivery.sby`, `events.sby`): the
  line cut, its banks assumed to be what a model of edges says (multiclock, a step a half clock,
  TH taps a half from anyconst 92..218), and the model's own lemma that a bank shows at most one
  edge more than the last. An edge 1 tap before a freeze is seen in the next half (the level is
  a majority of taps 0..2), with k = TH: the instant stays right. Events are lost silently only
  by design: while the SM is stopped (not receiving) or while its PAU uses the channel.
- **An ISA checker written apart** (`isa.sby`, `isa_check.v`): Gemini (`agy`, sandboxed, in a
  directory with only ISA.md, HOST.md and the brief) wrote one assert block per opcode against
  an RVFI-like port list; `isa.vh` feeds it each instruction that completes in one clock, with
  the state before and after. Six discrepancies on the first runs (`isa_check_discrepancies.md`):
  one RTL bug (`passed` at `now - T = 2^31`, missed by every lockstep bench, as the model was
  right), one error in the brief (FIFO fronts against whole FIFOs), four ISA.md texts made
  explicit. Induction needed only range invariants (queue lengths, shift counts <= 16). Not
  checked: stalls (any number of clocks), pins, queues, PAU insides: the other proofs and the
  lockstep benches. A boundary instant (2^31 apart) is where a hand-written condition and the
  rule it implements part: write comparisons as the rule is written, `(a - b)[31] = 0`.
- **Mismatch at gate level** (`gl_sdf.py --mismatch 0.05 SEED`): each delay-line buffer's arcs
  scaled by 1 + N(0, 5 %) per edge. Residuals stay a tap or two; the input lines' gain against the
  reference (already 0.944 typical, no mismatch) moves by about 1 %, past the test's 6 % bound on
  some seeds: the reference line does not represent the input lines to better than a few percent.
- **Zero-width pulses are the simulator's, not the circuit's**: `tick_out`'s model took the new
  `d` with the old `sel` in the same step on Icarus 12 (22 edges for 8), not on TT's Icarus 13.
  A 1 fs inertial delay at its `q` makes the order irrelevant; on silicon `d` comes later,
  through the pin's 16:1 mux. Run cocotb on a stock Icarus too (a container: Ubuntu 24.04's is 12).
- **A placed edge in picoseconds** (`test/timing/placer_ps.py`, on a gds run's `final/sdf`; 20 s):
  every select's path traced backward through the routed SDF, every instant and G checked, so a
  proof under STA's delays (with placer.sby and placement.sby). gds 46502057922, latency per
  channel and polarity fitted, G the best / within 1.1 % of it: nominal delays +-119 / 226 ps
  fast, +-188 / 285 typ, +-197 / 312 slow; every arc anywhere in STA's [min, max] +-383 / 483,
  +-407 / 477, +-421 / 509. The band is the coarse tree: a group of 16 taps takes 837 to 957 ps
  typ through its own routed path (mean 925), a non-linearity no G removes; the fine taps are
  1.27 coarse (the table assumes 1.25). Trace by pins, not names: the router inserts buffers
  (`wireNNNNN`) between the line's taps and its muxes.
- **Monte Carlo over 1000 chips** (`test/timing/monte_carlo.py`, static, a minute a sigma): the
  routed SDF's nominal delays, every line cell arc scaled by 1 + N(0, sigma) per edge (sigma an
  assumption: 5 % as at gate level; the PDK's own mismatch needs ngspice, 3.4). gds 46502057922,
  typ, sigma 5 %, median / 99th percentile / worst chip: placer gain off by 0.2 / 0.7 / 1.0 %,
  INL 120 / 176 / 204 ps, DNL 95 / 172 / 220 ps; after calibration (one G from the slope, latency
  per output and polarity) an edge within +-158 / 269 / 298 ps; inputs INL 94 / 150 / 186 ps,
  DNL 28 / 42 / 50. Fast: +-114 / 168 / 190 ps, slow +-220 / 335 / 387. Most of the error is the
  layout's, not mismatch: sigma 0 gives INL 109 and +-207 (one G from the slope; the best G
  +-188, placer_ps.py). sigma 3 / 9 %: +-149 / 183 median.
- **The self-test at gate level** (`test_selftest`, `make GATES=yes GL_SDF=1 CORNER=...`, ~35 min a
  corner; uio[4] looped back with no pad delay; 256 fractions x 2 polarities). fast / typ / slow,
  rise and fall: latency 3.66 / 5.82 / 9.35 and 3.60 / 5.63 / 9.12 ns; scale 1.024 / 1.008 /
  1.015 and 1.027 / 1.016 / 1.015; worst residual 178 / 246 / 260 and 211 / 238 / 244 ps. The
  scale is the placer's against the input line's, both calibrated by REF: 1-3 % off, the gain's
  layout bias (KNOWLEDGE, Ticksplitter with routed delays). The residuals sit at the +-188 ps
  `placer_ps.py` bound plus the input's quantization.
- **Sealed silicon predictions** (`test/silicon/predictions.json`, sha256 07f5c0003d5e4cc8eb9ead0e90f18cab9ffb2d534d8b1c15593c4579f3fc9d91, committed
  2026-12-01 before the chip exists): taps per clock 130-350 (220 expected), every pin's scale
  0.99-1.04, worst residual <= 340 ps, round trip >= 3.4 ns, each with its basis.
  `test/silicon/compare.py` checks a `board/selftest_run.py --json` measurement against them; the
  model and the FPGA fail it as they should (no latency; no placer). Change nothing in the file
  after the chip arrives: a new prediction is a new file.
- **Latch metastability from the PDK's transistors** (`test/timing/latch_tau.py`, 7 min in the
  container: ngspice 42 + OpenVAF 23.5.0, the PDK's PSP models compiled to OSDI 0.3; OpenVAF-
  reloaded writes 0.4, which ngspice 42 refuses). tau of the regenerative loop, dlhrq / dllrq:
  typ 13.8 / 14.9 ps, slow 31.0 / 33.0, fast 5.6 / 6.0. Budget = the latch's GATE->Q plus the
  worst slack of any path from the lines' latches (gds 46502057922 sign-off): 4.40 / 1.67 /
  5.98 ns. MTBF of the whole chip, every latch of the 3 lines seeing two edges a clock at a
  uniform phase: typ 1e104 years, fast 1e403, **slow 0.13 years (about 46 days)**. Until
  2026-12-01 the deck wrote its times with 7 digits (`:.6e`, 1 fs at 2 ns): the three smallest
  deltas made one deck, the fit flattened, and tau read low (slow 25 / 30, MTBF "2 years");
  capture-recapture team B found it. Times now keep every digit (repr), and tau() asserts each
  delta its own deck. That is a bound on a latch still
  unresolved when the encoders' flip-flops sample, not a wrong result: the flip-flop then has
  its own period to resolve, and tick_enc.sby shows any 0/1 at the edge latch is outvoted. The
  slow corner is the one to watch: tau doubles and the budget is a third (the 9 ns max_delay
  of tick.sdc, mostly spent in the encoder's repaired tail).
- **The encoder against metastable latches** (`tick_enc.sby`, seconds): free latches at each edge
  plus one stray latch at least 3 taps from them; the code stays within one tap. Found on the way:
  with only the latches at the edge free, an encoder reading single latches meets the same bound
  (the first differing tap is in the window either way), so mutants that drop the majorities
  survive; the majorities matter only for an isolated wrong latch. Two free latches on each
  side give two taps, not one. A stray adjacent to the window (two wrong in a row) defeats a
  majority of three: the 3-tap isolation is the real limit.
- **The SRAM wrappers against the flip-flop models** (`test/formal/sram.sh`, 4 minutes): yosys
  cannot reach into a submodule from a property (no hierarchical references), so instead of an
  SBY harness, equiv_make pairs the two arrays word by word after `memory_map` (a memory cannot be
  renamed, its mapped words can: 256 generated `rename`s) and rdata. With every state bit paired,
  one step from equal states is the whole proof. IHP's model is in `ihp-sg13g2/libs.ref/sg13g2_sram`
  (the cmos5l directory is a symlink to it; raw GitHub URLs do not follow symlinks).
- **Equivalence of netlists** (`test/lec/lec.sh`, about 3 minutes): cut each netlist at its
  state (flops, line latches, SRAM macros become ports named after the instance; `cut.py`), so
  what is left is combinational, then sweep the miter with ABC's `fraig` (a port whose diff bit
  becomes constant 0 is proved). Placement and routing keep instance names, so the routed netlist
  against the synthesis netlist is proved whole; the router renames nets and swaps the pins of
  symmetric cells, so never pair by net name. The RTL against the synthesis netlist pairs flops
  by register name (yosys keeps it on the Q net, through `assign` aliases); the sweep leaves 323
  of 11138 ports undecided, all time arithmetic. Given alone to ABC's SAT solver (each port's
  cone, `dsat -C 0`, `LEC_PORT_SECONDS`), 247 close in 2 minutes and 49 more within an hour:
  11111 of 11138 proved, 0 refuted, 27 undecided after an hour each (2026-12-02, gds
  46502057922): the low bits of the event times `ea_t`/`eb_t` (codes times the reference's
  scale) and the placers' fine select `sel[3:0]` (fraction times gain), cones of 206 and 410
  inputs. The sweep's 2000-conflict limit was the obstacle, not the miter. `iprove`, `&cec`
  and `dprove` on the whole miter had not closed `sel[0]` in 30 minutes. Next idea for the 27:
  cut both sides at the products' operands (registered on both) and prove the products apart. Traps that made
  earlier miters vacuous (proved with a constant 0): `-ignore_gold_x`, `expose -input` on
  undriven cut wires, `$anyseq` cuts, a mutant xor that was `x ^ 1'h0`. Run a mutant first.
- **Capture-recapture, round 1** (2026-12-01, commit 2dd04e8, `docs/capture/`): a fresh Claude
  subagent found 10 bugs in two hours, all real, none in the RTL: 8 program headers promising a
  rate or a tolerance their test's sweep stopped short of (uart_duplex, i2s_duplex, jtag, usb_rx,
  hdlc_rx, mfm_controller, fourb5b_rx, dali_master), one off-by-one at the top of a range
  (uart_autobaud at 512 clocks), one real loss (record.asm, a change 4 clocks after another).
  Lesson: a sweep must include the extremes its header promises, not a comfortable inside; each
  test now reaches its header's limit. The fixes measured each limit with seeds both ways before
  writing it (e.g. hdlc_rx fails 1 in 24 at 7 clocks, 0 in 80 at 7.5 and 8: promise 8).
- **A timed write on the PAU's pin** is the "shared" placer hazard: the RTL takes the timed
  write's delay for the pin's change that clock (`src/ticksplitter.v`, `v0`), the model keeps the
  PAU's, and lockstep flags the select. Keep the PAU's TX pin out of SET's range, and raise it
  before `set pau_ctl` with `mov pins` (spi_log.asm).
- **The bench as a timing checker** (2026-12-01, `board/i2c_timing.py`, edges2.asm on pio 6/7):
  the Pico's I2C1 hold against IC_SDA_HOLD is a line of slope 6.6676 ns per ic_clk (149.98 MHz;
  seven points, ~200 ppm uncertain), residual 0.28 ns, intercept -0.4 ns; one
  edge's spread is ~2 ns sd, so average a hundred. A rising SDA is the pull-up's: ~116 ns later
  than a falling one at the threshold. MicroPython's 100/400 kHz run at 95/365 kHz, every
  UM10204 table-10 limit met. Nobody answers on the bus (NACKed writes), so tBUF and tSU;STA go
  unmeasured. edges2 saturates a gap at 16383 units and re-anchors T at every edge: needed for
  writes milliseconds apart.
- **Reference edges** (2026-12-01, `board/reference_edges.py`, the Pico's PIO at whole cycles on
  pio 0): the two crystals agree within 1-3 ppm (46.0799 ticks per Pico cycle, 46.08 nominal).
  The FPGA's timed input has an INL of +-1.9 ns by phase in the clock, the same shape in each
  half clock (the two half-clock samplers share one carry chain) and at every span; per-edge
  noise after it is ~0.5 ns sd and does not grow with span. A table of 16 phase bins would take
  most of it out; that is host-side work on the FPGA, not a chip change. A PIO period that is a
  simple fraction of the clock (div 25: 1152/25 ticks a cycle) visits two phases only: pick
  periods whose phase step is irrational-looking. Each `p` must remove its PIO program again
  (ENOMEM after three).
- **A register's reset value is data to a pattern matcher** (hdlc_rx, 2026-12-02, fresh seed
  46745992612): the flag hunt compared the ISR's last 8 bits, and six received 1s after the
  ISR's reset 0s read as a flag a bit early. Seed what a sliding window compares with a value
  no real input makes (here 1s), and test the receiver started 0 to 9 bits before a frame.
- **A host model per protocol direction**: the USB device was judged by `UsbHost` (the USB 2.0
  rules, not the program's), with the board's host deliberately late so the NAK path ran.

## Error budget of one edge (gds 46502057922; typ, fast..slow)

Sizes are half-bands (+-) or worst values, from the evidence named; the first column says what
removes the term. Terms add in the worst case; layout INL and mismatch are already together in
the Monte Carlo row.

| term | size | evidence | calibrated by |
|---|---|---|---|
| quantization, input | +-34 ps (23..54): half a 68 ps tap | routed SDF, G1 | nothing (resolution) |
| quantization, placer | +-29 ps (20..47): half a 59 ps tap | `monte_carlo.py`, sigma 0 | nothing |
| layout INL, placer | 109 ps INL; an edge +-188 ps at the best G (119..197) | `placer_ps.py` (proved under STA's nominal delays) | nothing on chip; a host table from the self-test |
| layout INL, input | 88 ps INL (typ only) | `monte_carlo.py`, sigma 0 | nothing on chip |
| mismatch + layout | placer edge +-158 / 269 ps median / 99th pct (114..220 median); input INL 94 / 150 | `monte_carlo.py`, 1000 chips, sigma 5 % assumed | as above |
| gain | REF biased by the clock skew, <= 1.1 % (fast): +-226..312 ps at G +-1.1 %; gain register step 0.13 % (26 ps at 20 ns) | `placer_ps.py`; tick_in LEAD note | REF every 256 clocks (PVT); `gain` once per layout (reset 770) |
| rise / fall | to the first latch 55..70 ps; to the placer's output 74..117 ps; pads and TT mux: silicon only | routed SDF (pin mux onward) | tap delay per polarity: REF_RISE / REF_FALL; latency per polarity: the host (self-test) |
| pin skew | placer outputs ch0 - ch1 ~500 ps (316..785); inputs ~70 ps; pads and TT mux: silicon only | routed SDF (pin mux onward) | the host, per pin (self-test) |
| duty cycle | 1 % off 50 % moves one half's edges ~2.6 ticks (~200 ps), a polarity's scale ~2 % | argued (WRITEUP, Limits) | the host, from REF_RISE vs REF_FALL |
| clock jitter, supply noise | silicon only; FPGA: noise ~1 % of an edge's travel, common mode, REF cut it 191 -> 106 ps | FPGA bench (G4) | REF in part (common mode) |
| metastability | a code off by <= 1 tap (2 if two latches at an edge are undecided); a first-stage resolution miss every 0.13 years (slow, worst rate) | `tick_enc.sby` (proved); `latch_tau.py` (ngspice) | majority of three |

The largest terms are layout INL and the gain's skew bias, both the same on every chip of this
layout: a host that measures its taps once (self-test, ROADMAP 3.6) removes most of the budget.

**What the ticks add: the ablation** (`test/ablation/ablation.py`, results in `results.txt`, at
63599ed, 28 test files, ~1 h). The model with dead lines (placers' gain 0, an input edge read at
the start of its half clock), every program test run again; an assert about exactness (its
message names the tick grid, an exact time, a half-period) is noted and the test goes on.
By test file: 22 keep every function, 6 lose one. By program:
- Same function, exactness lost (10): can, i2s, jtag, lin, onewire, spi, usb, ws2812, uart_tx,
  ethernet's transmitter. Edges land on clocks: a 1.6 MHz SWCLK or 10BASE-T's 20 MHz from 50 MHz
  carry up to a clock of jitter instead of 0 ppm on the tick grid.
- Unchanged, no exactness asserted (14): dali, fourb5b, hdlc, i2c, iso7816, mfm, mil1553,
  modbus, nec, ps2, quadrature, sd, sent, spi_pau. Sampling at a bit's middle needs no ticks.
- Lost (6): skew, logic (sub-clock intervals; two pins' order inside a clock), selftest and
  uart_autobaud's sub-clock precision (measurements: a clock where a tick was), ethernet's
  receiver (an unsynchronized source at 100 ppm: the frame's end misjudged by 2 to 7 bits), and
  swd: the SWDIO turnaround placed inside a half-period collapses onto a clock and both sides
  drive the line (156 contentions in the line reset test alone). Argued, not run: whole-clock
  half-periods would keep the turnaround off the clock edge, at another SWCLK than 1.6 MHz.
So gain 0 is a working clocked chip (ROADMAP 6.4): every protocol but skew, logic's sub-clock
reading and fractional-clock SWD keeps its function. On the RTL with the lines' models,
`test.py` `test_timed_output_gain_0`: TICK_CFG = 0 puts every placed edge on its clock's edge
(one latency per polarity for fractions 0..255, within 2 taps); the gate-level run repeats it.
The FPGA is the same fallback in hardware for outputs (its placers are a wire), and the bench's
demos run on it.

## Protocols: the hard part of each

What each program had to get right (programs/*/test_*.py hold the details):

- CAN: wired-AND bus, arbitration lost at the exact bit (PAU monitor), stuffing `10` after 5,
  CRC-15; receiver over oscillator tolerance.
- USB low speed: NRZI on complementary pins, stuffing in its own bit time, CRC-16, EOP and SE1
  (illegal line state) handled by the program through the line-state status.
- USB device on one SM (`usb_dev.asm`): 4 condition slots do not cover PID decoding, so PIDs
  dispatch by `out pc, 4` on the check nibble (PID[7:4], the complement of the type) into a
  16-word table at address 0; that leaves addresses 0 and 1 free (MDATA, STALL never come from a
  host). The answer must start 2 to 7.5 bit times after the host's EOP: wait for J, then
  `set pindirs @t` one bit later and `set pau_ctl, tx @t` two bits later. A keep-alive (SE0 for 2
  bit times) starts the PAU's bit clock like a K, so SYNC is read bit by bit with an SE0 check.
- A program that writes ahead of the line, on a pin it also reads, must keep its flushes up with
  its echoes: LIN's master response ran 4 bits ahead (the timed-write queue), flushed before its
  last bits' echoes and overran the 4-deep event queue at the frame's end (fresh seed
  46434674247). Write at most a bit ahead (`wait until t` first), flush after the last edge.
- Timed writes must be issued at least 2 clocks (512 ticks) before their instant, or `late`:
  `time now + 511` then a write the next clock is late; take T from a bit time in X.
- 10BASE-T frames on the Tang Nano at 27 MHz are impossible: 100 ns is 2.7 clocks, under the
  PAU's 4-clock bit. Link pulses are not: the FPGA's tick_out passes the clock edge, so a pulse is 2 or 3
  clocks (74 or 111 ns), and still a Realtek port
  (r8169) brought its link up at 10/Half through 50 ohm per wire, no ground, both pins idle low.
  Hours later the same Realtek ports stayed down, even after a reboot, while a USB adapter
  (AX88179A) linked at once on the same wiring: try a second PHY before blaming the cable. A DC
  check helps: one pin low, the other an input with its pull-up, reads 0 when the pair is joined
  through the port's winding (it did through the AX88179A, not through the Realtek ports).
- A USB D- pull-up must reach a real 3.3 V rail: from a wrong Pico pin D- read 0 with the cable
  in (the host's 15 kohm won) and Linux logged "Cannot enable. Maybe the USB cable is bad?". The board demo of USB runs at 27 MHz exactly (18 clocks a bit, H = 2304).
- 10BASE-T: Manchester with complement, CRC-32, 253-word FIFO, 60 MHz for RX (above).
- I2C: open drain with monitor, clock stretching, lost arbitration, UM10204 timing at the top
  SCL; whether a target holding SCL only while the controller does is stretching is an open
  question (devices.py treats it as a stretch).
- SPI: MISO through the input synchronizer at full speed; target through the PAU's external
  clock (CPOL/CPHA), with CPHA = 0 a bit starts 2-3 clocks after the sampling edge.
- UART: fractional dividers (9600 baud = 651 + 11/256 at 50 MHz), autobaud, +-3 % senders.
- DALI (1200 baud, Manchester, inverted), MIL-STD-1553B (1 Mbit/s Manchester II, needs 50
  MHz), SENT (tick +-20 %), NEC IR (+-10 %), WS2812 (+-150 ns, needed fractional CLKDIV at 50
  MHz), 1-Wire (slot timing), Modbus RTU (3.5-character silence ends a frame), LIN (13-bit
  break), MFM (half-cell grid), 4B5B (software jump table over BMC), HDLC (flags, zero
  insertion inside the FCS), ISO 7816 (card clock from the other SM), I2S (both SMs started by
  one CTRL write), JTAG, SWD (parity, turnarounds), PS/2, quadrature, SD CRC-7.
- Most of these fought the 20 ns grid with fractional dividers and delay counting; with
  instants they become arithmetic on durations.
- learn.py: four families (async serial, self-clocked frames with CRC by polynomial gcd,
  clocked lines, pulse-width codes). A short CRC can match by chance: from 5-6 frames about 1
  recording in 30-128 learns a wrong one; record a dozen. It learns lines, not conversations
  (request-response is the open gap; proteus, a rival entry, does that).

## Board and FPGA

- Pico (RP2040/RP2350) as USB-to-SPI bridge (`board/pico/main.py`); `board.py` gives the
  bridge the model's SPI method, so `host.py` runs unchanged on the board.
- The self-test on the bench (`board/selftest_run.py`, 2026-12-01, pio 0-7, the Pico's pins
  inputs): the FPGA's placers are a wire, so every edge leaves on its clock and the scale is 0
  (|s| < 0.005 on every pin and polarity). The pad's round trip, output then input, is 10.7-14.7 ns
  rising and 12.4-18.6 ns falling: the fall 1.0-4.0 ns behind the rise, pio 4-7 (the I2C and
  bridge side) 2-5 ns slower than pio 0-3. Residuals up to 3.5 ns (pio 7 fall, one fraction): the
  carry chains' noise, since every edge arrives at the same phase.
- Tang Nano 20K: the BL616 USB-UART can stop after a re-enumeration and needs a physical
  replug; the FPGA reloads from flash with `openFPGALoader -b tangnano20k -r`.
- Board scripts that record write files: always point their output at a scratch directory
  (openPIO's demo overwrote the user's only good recording once).
- v3 on the Tang Nano: 42 MHz Fmax, 70 % of the LUTs. Ticksplitter (one SM): 40.6 MHz, 79 %.
- Timed inputs see every threshold crossing: an open-drain line rising through a 5 kohm pull-up
  (~0.5 us) crossed the GW2AR's input threshold more than once without hysteresis, and channel
  A queued an extra rise/fall pair. i2c_master took the early rise, found SDA still low and
  declared arbitration lost (400 kHz, about one transaction in two; invisible to a 24 MHz
  analyzer). `HYSTERESIS=HIGH` on the pio pins: 60/60 and every board check passes. The program
  holds too: `time - y` then `wait event a after t` after each SCL release drops every edge from
  before it (80/80 on a bitstream without hysteresis, where the old program hung within 5); the
  chip's pads may have no hysteresis, so a program that waits for a line it releases does this.
- The pio pins have `PULL_MODE=UP`: a USB D+ on one needs about 10 kohm to GND against it, or
  the host's 15 kohm pull-down leaves D+ near 0.8 V, the single-ended threshold.
- RP2350 PWM for exact asynchronous test signals: base 0x400a8000 + 0x14 a slice (DIV +4,
  CC +12, TOP +16), set through mpremote.

## Ticksplitter feasibility, 2026-11-24 (raw notes: .scratch/kairos/feasibility.md)

- G1: CMOS5L `buf_1` tap with routed parasitics 45.8 / 68.3 / 108.6 ps (fast / typ / slow); one
  clock of 20 ns needs about 440 taps in the fast corner.
- Latch samplers (`dlhrq_1` 27.2 um^2, `dllrq_1` 29.0) instead of flops (`dfrbpq_1` 49.0).
  Encoder: coarse group boundaries by majority of three, then the first group's 18 taps.
  A full-period channel of 450 taps was 24.0k um^2; the two-bank channel of 226 taps
  (`src/tick_in.v`) is 24.4k. Edge placer coarse-fine: 4.0k (a flat 448:1 mux about 11k).
- Two banks do not halve the latches (same count); they halve the buffers and the longest
  travel of an edge, hence the supply noise.
- G2: gate-level simulation with SDF from OpenSTA (Icarus: strip `ifnone` from the IHP models,
  `-gspecify -ginterconnect`, timescale 1ns/1fs, `(a::b)` -> `(a:b:b)` triples, sanitize escaped
  instance names): codes monotonic per edge polarity, rising and falling calibrated apart; with
  full calibration 13 / 20 / 33 ps rms.
- G3: openPIO + 4 channels + 2 placers on 8x4 routes clean; the TDC must be seeded near the
  pins or the placer drops it over SM1 and SM1 fails setup. The encoder's flat 8 ns max_delay
  was too strict: model the latch closing at the falling edge instead. Chains meandered 5-7 mm
  for 450 taps: a structured placement would shorten them.
- G4: carry-chain TDC on the Tang Nano (Gowin ALU in ALU_MODE 2; yosys abc9 folds or
  disconnects a constant chain: synthesize with `-run begin:map_luts; abc -lut 4:8; map_cells`;
  a chain of about 256 ALUs per row, fabric junctions 2-3 ns, half the bins empty): mean bin
  24 ps. The noise grows with the travel (about 1 %: 200 ps after 16 ns) and is common mode:
  twin chains correlate at 0.973. A reference line launched by the clock cancels it (191 -> 106
  ps on real edges) and measures the tap delay continuously. Pico vs Tang Nano crystal: -2.17
  ppm, drift visible at 0.001 ppm over 1.5 s.

## Ticksplitter with routed delays, 2026-11-25 (ts16 SDF; `test/gl_sdf.py`)

- A calibration measures the line it reads, nothing else. The reference and input lines' taps
  each drive two latches (typ 96.7 / 88.9 ps rising / falling); the placers' coarse taps drive
  only the next buffer (58.4 / 58.9), their fine taps a mux (75 / 72). The first RTL converted
  ticks to placer taps with REF as if the taps were the same: every placed fraction would have
  come out at 0.6 of itself. The ratio is a property of the layout, near stable across corners
  (ts16 1.54 / 1.58 / 1.59 placer per reference tap, fine 1.25 coarse) but not across layouts
  (ts17's reference line came out 3.5 % faster: 1.50 / 1.54 / 1.54): the placers take a gain
  (`TICK_CFG[15:6]`, a fixed 4/5 table for the fine line). Measured through the timed test at
  gate level, the best gain is 768-773 over the corners of ts17 and ts18 (ts16 ~796 from its
  taps): reset 770. At 800 the fast corner asked for 529 taps at f = 255 and the line has 512.
- The input lines read 0.97 / 0.95 / 1.01 of an edge's travel (fast / typ / slow, ts18), with no
  trim: their first taps, after the pad's mux, are slower than the reference line's after a clock
  buffer (111 against 68 ps typ), and an edge covers only the first ~100 taps of a half. Trimming
  the placers against a timed input inherits that.
- The lines set the slowest clock: the placers' 512 taps span 20.2 / 29.8 / 47.6 ns, a clock
  down to 49.5 / 34 / 21 MHz; the inputs' 226 a half clock down to 38 / 25 / 16 MHz. At 50 MHz
  on fast silicon a placer has 1 % to spare.
- The reference line carries the clock as data, and the clock tree reaches the latches' gates
  after the line's input: 111 / 90 / 37 ps (fast / typ / slow), two fast taps. The bank closing
  on an edge already held that edge in taps 0-1, the encoder's newest level (majority of taps
  0..2) read it, and REF came out 1 tap in the fast corner. No check saw it: the latches' D are
  false paths and the first tap's arc is disabled (or CTS builds a tree on the line). The
  reference encoder now starts at tap 16 and adds 16 (`tick_in` LEAD); the skew still biases
  REF by skew / tap (up to 1.1 %, fast).
- The FPGA's reference line had the same race, larger: its rising-edge bank samples on the
  inverted clock, ~20 taps after the clock's own falling edge entered the line, and REF_RISE
  read 19 taps (REF_FALL 168) while every board check passed, the programs mostly timing
  falling edges. The FPGA skips 32 taps (`REF_LEAD`); `bringup.py` now checks the two REFs agree.
- Gate-level simulation with SDF found both, where STA, RTL lockstep and cocotb on the line
  models could not. OpenSTA writes the disabled arc as 0 ps, a tap the reference gets for free
  (REF a tap long); `gl_sdf.py` gives it its neighbour's. A static count from the SDF (arrival
  at each latch against its gate's) reproduces REF exactly in every corner.
- At gate level check intervals, not instants: pads, clock tree and line entry add a fixed
  latency per edge polarity (ts16 typ: a placed edge ~4.5 ns), and the test's own clock count
  slipped a clock in one corner. `test/test.py` fits a latency per polarity (and, for the
  placers, a scale) and checks every edge against the fit.
- A placed edge can outlive its clock: its taps plus the line's own latency (taps 0 to the pad's
  mux, ~1 ns typ) pass 20 ns from f ~ 230 on. The placer's select went back to 0 on the next
  clock and let such an edge out at tap 0, 0.9 / 1.4 / 2.1 ns early (fast / typ / slow, ts17).
  The select now stays a clock after a placed edge (unless that clock has a timed edge). With
  those edges out, every placed edge sat within 1 tap of the fit in every corner: the trees'
  per-group paths add at most 95 ps of INL.
- A line's INL is the sum of its taps' own delays (sd ~9 % of a tap): over half a clock about one
  tap. With the tap's quantization, an instant at gate level reads within ~2 taps (fast: 1.96).

## Area by block, 2026-12-02 (`scripts/area_blocks.py`, synthesis, typical corner)

- v1-safe's top is 444k um^2 of cells (laid out: 596k in a 1208k core, 51.7 % of what the two
  SRAMs leave). Of it: the SM 180k of its own logic (61k of flip-flops), the PAU 69k, the chip
  80k (calibration, placers' products, pins, host registers), FIFO 22k, each tick line 24.6k (x3),
  each placer's line 4.7k (x2), SPI 7k. Largest registers in the SM (`area_by_reg.py`): the PAU
  42k, the condition mux 13k, each event queue 12.7k, the timed-write queue's instants 12k.
- Contexts (one core, banks per SM, shared PAU, lines and placers): 452k with 1 SM (+7.5k:
  SHARE, LEAD, QMAX, strict), 593k with 2 (+141k): per SM a timed-write queue (~44k: instants
  12.6k, values 7.4k, masks 6.8k, deferred writes ~12k), its registers (~40k), a FIFO (22k), and
  the selection of the issuing SM's registers. Each SM also brings 2 SRAMs (28k um^2 each).
- Free space: the layout runs at ~1.34x the synthesized area (v1-safe: 444k -> 596k); with 2 SMs
  that is ~795k in the 1096k four SRAMs leave (73 %), past what routed on 6x4 (a cliff near 55 %
  of the core at 312-327k). Global routing decides (Physical design, below).
- Trial hardening with 2 SMs, 2026-12-02 (openPIO/.scratch/ll/ts20: the TT top with TS_N_SM=2,
  four SRAMs along the bottom, IMEM 1 at x 970, FIFO 1 at 713): effective utilization 0.584 at
  floorplan, 62.9 % in global placement, detailed placement failed after CTS (DPL-0036), as ts1
  did. Every lever on paper (one PAU configuration, h_rdata muxed by SM first, shorter queue
  instants, a tap in two on the input lines) recovers ~80k of the +149k: still past the cliff.
  Decision (roadmap plan B): the silicon keeps one SM, with strict mode, LEAD / QMAX and the
  certificates; the core takes NCTX 1, 2 or 4 everywhere else (model, lockstep, formal:
  iso.sby, progress.sby, never_late.sby; FPGA).
- Final audit of NCTX 2, 2026-12-02 (`area_blocks.py`, `area_by_reg.py` on ts_sm at NCTX 1 and 2;
  ts21 = the full 1-SM run): synthesized cells 451.0k -> 592.8k (+141.8k), plus two SRAM macros
  (+56k of core). Of the +141.8k: SM 1's register bank +44k (x, y, isr, osr, t_cur, half, pc,
  configuration), SM 1's timed-write queue +42k, its FIFO +21.8k, the issuing-SM muxes on the
  core's outputs (h_rdata, out_val, dir_val, te_*) +15.3k, per-SM copies of cond, e_cur, crc_poly,
  crc_res, cond_cfg +11.5k, PAU +1.6k, chip +2.5k. 683 of SM 1's bits are flip-flops (33.5k).
- What fits: ts21 grew 451k -> 489k at global placement (45.6 %) -> 597.5k routed (51.9 % of the
  1152k the two SRAMs leave; x1.325), and 66k of the growth is post-CTS hold buffers (4033,
  margin 0.2 ns): the step where ts20 (2 SMs, 62.9 % at global placement) died in DPL-0036. The
  highest routed utilization signed off is G3c's 54.8 %; nothing above it ever routed. Holding the
  routed layout to 55 %: synthesized cells <= 455k with four SRAMs, 478k with two (IMEM and FIFO
  RAM shared by the SMs, each half), ~507k if hold buffers halve (x1.25). The 2-SM core with
  Passo 4 (~20k) needs 140-160k out, or 106k with both of those. "63 % -> 55 % at global
  placement" (~75k) is not the target: a design at 55 % there routes at ~65 %.
- The levers, in synthesized area: one timed-write queue with a ctx bit -40k (breaks iso.sby by
  head-of-line blocking) or both halved to 2 entries -37k (programs that keep 3-4 writes in
  flight break); latches with a gated clock per word for queue entries and configuration
  (~970 bits) -15 to -24k (latch STA, LEC, hold); an asymmetric SM 1 without its own FIFO and
  with a stripped bank -35k; a tap in two on the input lines (and reference) -20 to -30k at twice
  the input quantization; AREA 2 is already the strategy (AREA 3 unmeasured, ~-15k at best).
  Every lever at its top end, isolation and input resolution given away: ~52 %. Keeping both:
  ~58 % with two SRAMs, ~60 % with four. Plan B stands: one SM on silicon.
- ts21 (one SM, 2026-12-02): DRC 0, LVS 0, antenna 0, setup +0.74 ns slow, hold +0.19 ns fast;
  one max-capacitance violation (g_c[0].u_q.q_m[1][2]'s flip-flop drives 0.315 pF of a 0.300
  limit) fails tt_signoff.py; 22 Magic illegal overlaps as in ts19. Passo 4's area adds to 51.9 %:
  keep it to ~20k and look at the hold margin before the next run.

## Ticksplitter area, 2026-11-24 (synthesis, typical corner; layout runs in openPIO/.scratch/ll/ts*)

- Compare synthesized area with synthesized area: G3c (openPIO v3 + 4 timed inputs + 2 placers,
  signed off, DRC 0) entered global placement with 405k um^2 of cells (37.7 % of the core) and
  ended at 54.8 % after resizer, CTS, hold buffers and decaps (x1.45). The budget for synthesized
  cells is therefore ~450-500k, not the 549k a finished v3 layout reports.
- With 2 SMs the top was 684k (PAU stub; ~735k with the PAUs): global placement at 66 %, detailed
  placement failed inside CTS (DPL-0036, run ts1). Each ts_sm is ~193k (+25k PAU) against v3's
  83k (+30k): event queues 33k, timed-write queue 27k, condition mux 13k, t_cur/e_cur 14k, the
  rest spread thin (`scripts/area_by_reg.py`: cell area by the registers it feeds). Everything
  but the SMs is ~303k (five tick lines 122k, calibration 70k with 8 offset multipliers 38.6k,
  FIFOs 44k, placers 46k). No trimming closes -250k with 2 SMs, so the Tiny Tapeout top has one
  SM (372k with the stub, two SRAMs fewer: 67k more core); the model and the RTL core still take 1,
  2 or 4 (the FPGA build is the top: 1).
- The reference line is fed by the clock, so OpenROAD's CTS took every tap for a clock net and
  built 226 trees on it (678 buf_8: the line is then no line, and their wide-rule nets congested
  global routing). `set_sense -stop_propagation` on its input is accepted and ignored by CTS;
  `set_disable_timing` on the first tap's arc stops the clock there (src/tick.sdc).
- A flip-flop read both at the SPI (top left) and across the SM is placed between them: en,
  through STATUS and the SM's run, began the worst slow-corner path with 10 ns of buffers (ts7,
  -5.5 ns at 20 ns). The SM's run got its own flip-flops (same next value, a different function,
  so synthesis keeps both).
- One SM's logic gathers on its two SRAMs' pin edge (106 pins along the top of each, FS): with
  both macros in the bottom left corner, global routing overflowed in a band beside them.
- Edge placer: 512 taps (one clock in the fast corner is ~440), coarse every 16 then a 16-tap
  line, explicit mux2_1 trees (IHP's mux2 is an AOI with an internal select inverter: when both
  inputs agree its output node floats briefly but never flips). A select change moves through
  intermediate taps (mixed old/new bits) that can sit past one clock of delay, where the line
  may hold an older level: settled 2026-11-30 by keeping programs out of it. The model counts
  placed edges on one pin in consecutive clocks, an untimed change the clock after a placed one
  (the held select delays it), a direction and a level changing together where the two
  flip-flops race (a timed pin turned on with a level change; an open-drain pin's enable, both
  ways on an untimed one), and a timed write and a PAU edge on one pin in one clock, whose two
  delays share one select (`Chip.hazards`); `programs/report.py` fails on any. SWD had the
  third (its driver turned on with the first bit's level when that bit fell on a clock edge): it
  now turns SWDIO on a clock later. Open: whether the select of the first placed edge after a
  long idle can race its launch (a review's point, given low confidence); nothing beyond the STA
  has checked it.
