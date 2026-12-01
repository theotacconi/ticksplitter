# Mutation score of the RTL's checks

A mutant is the RTL with one operator changed (`mutation.py`: `&`/`|`, `==`/`!=`, `+`/`-`, a
constant bit, ...). A check kills it when it fails on the mutant. Sixty of the 2036 sites in
`ts_sm.v`, `pau.v`, `fifo.v`, `ticksplitter.v`, `spi.v`, the top and `tick_in.v`, drawn with seed 1,
at commit `cd78b32` (`src/` has not changed since; the 14 that outlasted the first run's
10-minute limit ran again the same day with `--timeout 9000`, the benches then at `cb0f66f`):

    scripts/dev.sh bash -c 'cd test/lockstep && python3 mutation.py -j 5 --timeout 9000'

each through `sm_fuzz`, `chip_lockstep`, `top_lockstep` and `programs` (every program test with the
RTL beside the model) in that order; a mutant they all pass then goes to the formal proofs that
read its file and to the cocotb tests through the pins (`mutation_judge.py`).

| | mutants |
|---|---|
| killed by the lockstep benches | **52 / 60** (86.7 %) |
| then killed by the formal proofs or cocotb | 4 (`tick_in.v`: 2; the ISA checker: 2) |
| equivalent: no input can tell them apart | 2 |
| **killed by some check** | **56 / 58 (96.6 %)**; 95 % interval 88 to 99.6 % (Clopper-Pearson) |
| survived every check | 2, both corners no bench reaches (below) |

The lockstep benches cannot see `tick_in.v`: they put the model's captures where its encoders are
(`chip_lockstep.py`'s docstring); that file is checked by `tick_in.sby`, `tick_enc.sby`, cocotb's
timed tests and `test/tick/`.

## Every mutant

| index | site | original | mutated | lockstep benches | other checks |
| ---: | :--- | :--- | :--- | :--- | :--- |
| 4 | `fifo.v:66` | `assign tx_level = {5'd0, txn} + txr_n + {7'd0, tx_fl} + {7'd0, in_v};` | `assign tx_level = {5'd0, txn} + txr_n + {7'd0, tx_fl} - {7'd0, in_v};` | killed by chip_lockstep |  |
| 18 | `fifo.v:76` | `wire [7:0] rxr_rd_n = rxr_rd == 8'hFF ? tx_size : rxr_rd + 8'd1;` | `wire [7:0] rxr_rd_n = rxr_rd == 8'hFF ? tx_size : rxr_rd - 8'd1;` | killed by chip_lockstep |  |
| 45 | `fifo.v:105` | `ram_we    = serve & (req == 2'd1 \| req == 2'd2);` | `ram_we    = serve \| (req == 2'd1 \| req == 2'd2);` | killed by chip_lockstep |  |
| 52 | `fifo.v:106` | `ram_re    = serve & (req == 2'd0 \| req == 2'd3);` | `ram_re    = serve & (req == 2'd0 \| req != 2'd3);` | killed by chip_lockstep |  |
| 58 | `fifo.v:116` | `wire do_txst   = serve & req == 2'd1;` | `wire do_txst   = serve & req != 2'd1;` | killed by chip_lockstep |  |
| 59 | `fifo.v:117` | `wire do_rxst   = serve & req == 2'd2;` | `wire do_rxst   = serve \| req == 2'd2;` | killed by chip_lockstep |  |
| 62 | `fifo.v:118` | `wire do_fetch  = serve & req == 2'd3;` | `wire do_fetch  = serve & req != 2'd3;` | killed by chip_lockstep |  |
| 129 | `pau.v:269` | `tq_len == 5'd0,` | `tq_len != 5'd0,` | killed by sm_fuzz |  |
| 192 | `pau.v:335` | `wire        pre_a1_w0 = anch_sm & (rx_anchor[8:0] < gap01);` | `wire        pre_a1_w0 = anch_sm & (rx_anchor[8:0] <= gap01);` | killed by chip_lockstep |  |
| 209 | `pau.v:347` | `& (idle_diff[30:0] >= {half[28:0], 2'b00});` | `\| (idle_diff[30:0] >= {half[28:0], 2'b00});` | killed by sm_fuzz |  |
| 241 | `pau.v:365` | `wire r0_0_e0 = act(code, 1'b0, 1'b0, 1'b0, 1'b0);` | `wire r0_0_e0 = act(code, 1'b0, 1'b0, 1'b0, 1'b1);` | SURVIVED | SURVIVED |
| 275 | `pau.v:403` | `if (~ev_v[0] & ~rn_armed & rx_lt_c) begin` | `if (ev_v[0] & ~rn_armed & rx_lt_c) begin` | killed by chip_lockstep |  |
| 429 | `pau.v:657` | `t_last_1    = 1'b0;` | `t_last_1    = 1'b1;` | killed by chip_lockstep |  |
| 443 | `pau.v:670` | `if (tx_push & ~t_err) begin` | `if (tx_push \| ~t_err) begin` | killed by sm_fuzz |  |
| 454 | `pau.v:680` | `if (crc_append & ~t_err) begin` | `if (crc_append & t_err) begin` | killed by sm_fuzz |  |
| 468 | `pau.v:707` | `pe_val_1[1] = (pin2 == 2'd1) ? ~(s22_line ^ inv)` | `pe_val_1[1] = (pin2 == 2'd1) ? (s22_line ^ inv)` | killed by sm_fuzz |  |
| 477 | `pau.v:716` | `if (has_p1 \| p_on[1] \| pe_v_1[1]) begin` | `if (has_p1 & p_on[1] \| pe_v_1[1]) begin` | SURVIVED | SURVIVED |
| 522 | `pau.v:797` | `if ((~cpha \| b1_shf) & tx_pending_1) begin` | `if ((cpha \| b1_shf) & tx_pending_1) begin` | killed by sm_fuzz |  |
| 545 | `pau.v:823` | `if (~tx_fail & tx_drives_1 & tx_due_r & ~tx_init) begin` | `if (tx_fail & tx_drives_1 & tx_due_r & ~tx_init) begin` | killed by sm_fuzz |  |
| 650 | `pau.v:935` | `if (sp_mode == 2'd1 \| (sp_mode == 2'd2 & ~is_timed[1] & (tx_d != 8'd0))) begin` | `if (sp_mode == 2'd1 \| (sp_mode == 2'd2 & ~is_timed[1] \| (tx_d != 8'd0))) begin` | killed by programs |  |
| 707 | `pau.v:989` | `wire        r_has_edge_2 = ctl_1[1] ? (rx_ev_any \| (~rx_rise & r_has_edge)) : r_has_edge;` | `wire        r_has_edge_2 = ctl_1[1] ? (rx_ev_any \| (~rx_rise \| r_has_edge)) : r_has_edge;` | SURVIVED | equivalent: `r_has_edge` is redundant |
| 777 | `pau.v:1016` | `wire        tx_feed_r   = tx_start_r & ~ts_pend & (a_cnt == 6'd0) & tq_c[0];` | `wire        tx_feed_r   = tx_start_r & ts_pend & (a_cnt == 6'd0) & tq_c[0];` | killed by sm_fuzz |  |
| 780 | `pau.v:1016` | `wire        tx_feed_r   = tx_start_r & ~ts_pend & (a_cnt == 6'd0) & tq_c[0];` | `wire        tx_feed_r   = tx_start_r & ~ts_pend & (a_cnt == 6'd0) \| tq_c[0];` | killed by sm_fuzz |  |
| 798 | `pau.v:1048` | `wire [1:0]  mon_after_pop = mon_clr ? 2'd0 : (mon_n_1 - {1'b0, mon_pop});` | `wire [1:0]  mon_after_pop = mon_clr ? 2'd0 : (mon_n_1 - {1'b1, mon_pop});` | killed by sm_fuzz |  |
| 864 | `spi.v:125` | `end else if (read_n & op_n == OP_RX_POP) begin  // RX_POP beyond its words` | `end else if (read_n \| op_n == OP_RX_POP) begin  // RX_POP beyond its words` | killed by top_lockstep |  |
| 886 | `tick_in.v:65` | `grp   = grp   \| ({4{first[i]}} & i[3:0]);` | `grp   = grp   \| ({4{first[i]}} \| i[3:0]);` | SURVIVED | killed by tick_in.sby, tick_enc.sby and cocotb (4 tests) |
| 896 | `tick_in.v:128` | `k1  <= kh + LEAD[7:0];` | `k1  <= kh - LEAD[7:0];` | SURVIVED | killed by cocotb (4 timed tests) |
| 912 | `ticksplitter.v:121` | `wire [23:0] now_1 = now - 24'd1;` | `wire [23:0] now_1 = now + 24'd1;` | killed by chip_lockstep |  |
| 920 | `ticksplitter.v:126` | `wire        raw_d = h_wr & h_reg == A_TICK_CFG ? h_wdata[0] : raw;` | `wire        raw_d = h_wr \| h_reg == A_TICK_CFG ? h_wdata[0] : raw;` | killed by chip_lockstep |  |
| 967 | `ticksplitter.v:190` | `wire sel = h_valid & hsm == i;` | `wire sel = h_valid & hsm != i;` | killed by chip_lockstep |  |
| 999 | `ticksplitter.v:314` | `for (b = 0; b < 2; b = b + 1)` | `for (b = 0; b <= 2; b = b + 1)` | killed by chip_lockstep |  |
| 1014 | `ticksplitter.v:335` | `assign pin_out = (pad_val & ~od_mask & PADS_BIDIR) \| (pad_val & PADS_ONLY);` | `assign pin_out = (pad_val & ~od_mask & PADS_BIDIR) \| (pad_val \| PADS_ONLY);` | killed by chip_lockstep |  |
| 1015 | `ticksplitter.v:336` | `assign pin_oe  = (latch_dir & ~(pad_val & od_mask) & PADS_BIDIR) \| PADS_ONLY;` | `assign pin_oe  = (latch_dir \| ~(pad_val & od_mask) & PADS_BIDIR) \| PADS_ONLY;` | killed by chip_lockstep |  |
| 1080 | `ticksplitter.v:496` | `imem_we[m] = im_host & hsm == m[1:0] & h_op == OP_IMEM_WR;` | `imem_we[m] = im_host & hsm != m[1:0] & h_op == OP_IMEM_WR;` | killed by chip_lockstep |  |
| 1108 | `ticksplitter.v:535` | `stepping <= (stepping & ~run4) \| (h_wdata[11:8] & sm_mask & ~en_new);` | `stepping <= (stepping & ~run4) \| (h_wdata[11:8] & sm_mask \| ~en_new);` | SURVIVED | equivalent: `stepping` is never read |
| 1132 | `ts_sm.v:144` | `wire [4:0] n       = {instr[3:0] == 4'd0, instr[3:0]};   // IN / OUT / feed count, 1..16` | `wire [4:0] n       = {instr[3:0] != 4'd0, instr[3:0]};   // IN / OUT / feed count, 1..16` | killed by sm_fuzz |  |
| 1165 | `ts_sm.v:165` | `wire v_in    = op == OP_IN  & low3_z & (~plus \| at_t) & (~at_t \| (f_hi == R_PINS));` | `wire v_in    = op == OP_IN  & low3_z & (~plus \| at_t) & (at_t \| (f_hi == R_PINS));` | killed by sm_fuzz |  |
| 1210 | `ts_sm.v:172` | `wire c_ok    = op == OP_CTRL & instr[12:11] == 2'd0 & low3_z;` | `wire c_ok    = op == OP_CTRL & instr[12:11] == 2'd0 \| low3_z;` | killed by sm_fuzz |  |
| 1244 | `ts_sm.v:184` | `wire [4:0] push_at  = {push_thr == 4'd0, push_thr};` | `wire [4:0] push_at  = {push_thr != 4'd0, push_thr};` | killed by sm_fuzz |  |
| 1330 | `ts_sm.v:301` | `wire [3:0]  cg1 = {cg0[7] \| (ce0[7] & cg0[6]), cg0[5] \| (ce0[5] & cg0[4]),` | `wire [3:0]  cg1 = {cg0[7] & (ce0[7] & cg0[6]), cg0[5] \| (ce0[5] & cg0[4]),` | SURVIVED | killed by isa.sby (bmc) |
| 1334 | `ts_sm.v:302` | `cg0[3] \| (ce0[3] & cg0[2]), cg0[1] \| (ce0[1] & cg0[0])};` | `cg0[3] & (ce0[3] & cg0[2]), cg0[1] \| (ce0[1] & cg0[0])};` | killed by programs |  |
| 1405 | `ts_sm.v:381` | `pr[i] = pr[i - 1] & q_due[i] & ~cfl[i];` | `pr[i] = pr[i - 1] & q_due[i] \| ~cfl[i];` | killed by sm_fuzz |  |
| 1425 | `ts_sm.v:390` | `if (pr[i] & tch1[i]) begin ar_v[1] = 1'b1; ar_d1 = ar_d1 \| q_t[i][7:0]; ar_val[1] = q_v[i][otimed[11:8]]; end` | `if (pr[i] & tch1[i]) begin ar_v[1] = 1'b0; ar_d1 = ar_d1 \| q_t[i][7:0]; ar_val[1] = q_v[i][otimed[11:8]]; end` | killed by programs |  |
| 1477 | `ts_sm.v:476` | `wire [15:0] in_v    = in_raw & m_n;` | `wire [15:0] in_v    = in_raw \| m_n;` | killed by sm_fuzz |  |
| 1486 | `ts_sm.v:488` | `wire [5:0]  osr_sum = osr_cnt + n;` | `wire [5:0]  osr_sum = osr_cnt - n;` | killed by sm_fuzz |  |
| 1558 | `ts_sm.v:568` | `wire        drop_a  = w_aft & w_ch != 2'd1 & st_a;` | `wire        drop_a  = w_aft & w_ch != 2'd1 \| st_a;` | killed by sm_fuzz |  |
| 1561 | `ts_sm.v:569` | `wire        drop_b  = w_aft & w_ch != 2'd0 & st_b;` | `wire        drop_b  = w_aft & w_ch != 2'd0 \| st_b;` | killed by sm_fuzz |  |
| 1564 | `ts_sm.v:571` | `wire        sel_b   = (w_ch == 2'd1 & has_b) \| (w_ch == 2'd2 & b_wins);` | `wire        sel_b   = (w_ch == 2'd1 \| has_b) \| (w_ch == 2'd2 & b_wins);` | killed by sm_fuzz |  |
| 1571 | `ts_sm.v:573` | `wire        take_a  = ~w_drop & ~sel_b & w_ch != 2'd1 & has_a;` | `wire        take_a  = ~w_drop \| ~sel_b & w_ch != 2'd1 & has_a;` | killed by sm_fuzz |  |
| 1615 | `ts_sm.v:600` | `wire        imm_is_d      = (op == OP_SET) ? instr[8] : instr[5];` | `wire        imm_is_d      = (op != OP_SET) ? instr[8] : instr[5];` | killed by sm_fuzz |  |
| 1642 | `ts_sm.v:610` | `& ~(f_auto & osr_ge_pull) & ~q_full;` | `& ~(f_auto \| osr_ge_pull) & ~q_full;` | killed by sm_fuzz |  |
| 1643 | `ts_sm.v:610` | `& ~(f_auto & osr_ge_pull) & ~q_full;` | `& ~(f_auto & osr_ge_pull) \| ~q_full;` | killed by sm_fuzz |  |
| 1711 | `ts_sm.v:633` | `wire        pull_hi       = (instr[15:12] == 4'b1100) & (instr[11:8] == 4'b0000);` | `wire        pull_hi       = (instr[15:12] != 4'b1100) & (instr[11:8] == 4'b0000);` | killed by sm_fuzz |  |
| 1735 | `ts_sm.v:639` | `wire        push_exec     = ph_exec & is_fifo & ~instr[5] & (~instr[3] \| isr_ge_push);` | `wire        push_exec     = ph_exec & is_fifo \| ~instr[5] & (~instr[3] \| isr_ge_push);` | killed by sm_fuzz |  |
| 1804 | `ts_sm.v:752` | `if (~rx_full) begin` | `if (rx_full) begin` | killed by sm_fuzz |  |
| 1829 | `ts_sm.v:819` | `else if (instr[12] & passed_e) tmo_flag_d = 1'b1;` | `else if (instr[12] & passed_e) tmo_flag_d = 1'b0;` | SURVIVED | killed by isa.sby (bmc, prove) |
| 1846 | `ts_sm.v:851` | `end else if (~rx_full \| ~instr[4]) begin` | `end else if (rx_full \| ~instr[4]) begin` | killed by programs |  |
| 1923 | `ts_sm.v:1054` | `wire        a_clr  = ~reset & ph_exec & is_fl & instr[1];` | `wire        a_clr  = ~reset & ph_exec & is_fl \| instr[1];` | killed by sm_fuzz |  |
| 1935 | `ts_sm.v:1060` | `wire [4:0]  en_a   = {ea_bn == 3'd4, ea_bn == 3'd3, ea_bn == 3'd2, ea_bn == 3'd1, ea_bn == 3'd0};` | `wire [4:0]  en_a   = {ea_bn == 3'd4, ea_bn == 3'd3, ea_bn == 3'd2, ea_bn != 3'd1, ea_bn == 3'd0};` | killed by programs |  |
| 1984 | `ts_sm.v:1094` | `wire [2:0] b_n1   = b_base + {2'd0, b_in0 & b_base != 3'd4};` | `wire [2:0] b_n1   = b_base + {2'd0, b_in0 & b_base == 3'd4};` | killed by sm_fuzz |  |

## The four that are not killed

- **707**, `pau.v:989` (equivalent). `r_has_edge` gates the RX idle detector:
  `r_idle_2 = r_idle_ev | (r_has_edge_2 & idle_ge)`. But `r_idle_ev` is 1 from the clock RX turns
  on until the first channel A event, and that event sets `r_has_edge`; so whenever `r_idle_ev` is
  0, `r_has_edge_2` is already 1, and forcing it to 1 changes nothing. The flop is redundant.
- **1108**, `ticksplitter.v:535` (equivalent). `stepping` is written and never read: the SMs run
  on `run_n` / `run4`. Dead logic left in the frozen RTL (synthesis removes it).
- **241**, `pau.v:365`: the expected first half of a 0 bit after a line ending low, used only to
  decode a symbol in the clock RX turns on (`pau.v:549-557`, `575-581`). Reaching it takes two
  channel A edges in the clock RX turns on, aligned mid-bit, with a half-bit due between them:
  edges under a clock apart, so `H` near its floor of one clock (ISA.md) and a transmitter fast
  against it. No bench reaches those lines (`pau.v:553` and `579` in the coverage report) and
  a lockstep sweep of RX turning on at an edge (H 256 to 400 ticks, every 23 ticks) did not
  either; a gap, not a proof.
- **477**, `pau.v:716`: when the PAU stops driving, its second pin is released if it is configured
  (`has_p1`), on (`p_on[1]`) or has a pending event. The mutant releases it only if configured and
  on. It differs when the host reconfigures the second pin (PAU_MODE's pin2, or its pin enable)
  while the PAU drives it, then stops TX: the pin stays driven. No bench reconfigures the PAU
  under way; a gap.

## Coverage

What the lockstep benches reach of the RTL, by Verilator (`coverage.py`), on 2026-12-01 to 02
(`src/` as frozen, the benches at `1ff3e80`): `chip_lockstep.py` with 2 SMs (40 runs), 1 SM (20) and 4 SMs (10),
5000 clocks each, `top_lockstep.py` (10 runs of 20000 clocks) and `programs.py` (every program
test), one container session:

    scripts/dev.sh bash -c 'cd test/lockstep && export TS_COVERAGE=<dir> && python3 chip_lockstep.py --runs 40 --cycles 5000 && ... && python3 coverage.py $TS_COVERAGE --uncovered'

| | lines | branches | toggles |
|---|---|---|---|
| `ts_sm.v` | 187 / 187 | 323 / 326 | 88.2 % |
| `pau.v` | 49 / 53 | 364 / 370 | 86.8 % |
| `ticksplitter.v` | 50 / 50 | 96 / 98 | 86.6 % |
| `fifo.v`, `fifo_ram.v`, `imem.v`, `spi.v` | all | all | 89 to 100 % |
| `tick_in.v`, `tick_line.v` | all | all | 29 % |
| the Tiny Tapeout top | 2 / 2 | 3 / 4 | 56.7 % |
| **all** | **322 / 326 (98.8 %)** | **868 / 880 (98.6 %)** | **79.4 %** |

Toggles are low where the bits are many and the benches' edges few: the delay lines' thousands
of tap latches move only as far as the edges placed reach, and the top's pads only through
`top_lockstep.py`. The 16 points never reached:

- `pau.v:553`, `579` (3 lines): a symbol decoded in the clock RX turns on, mutant 241's corner.
- `pau.v:708`, `711`, `926`, `927`, `935`: the second pin's release paths when TX stops with the
  pin's role or enable changed under way, mutant 477's corner, and their stuffing-mode twins.
- `pau.v:652`: TX turned on while the PAU already drives (on twice, no stop between).
- `pau.v:1100`: the bus monitor's third slot (the benches never queue three entries).
- `ticksplitter.v:356`: a placer's product past its range, a gain beyond any the layout needs.
- `ticksplitter.v:481`: a host read of an unmapped chip register.
- `ts_sm.v:790`: an ALU write to PINS or PINDIRS while an untimed write still waits.
- `ts_sm.v:828`, `1032`: an IRQ written to the peer SM (the random programs never issue it).
- `tt_um_theotacconi_ticksplitter.v:143`: an open-drain pin under a placer, through the pads.

Each is a gap in the benches' stimulus, not dead logic. The count includes every program test
in lockstep, so no program in `programs/` takes these paths in its tests.
