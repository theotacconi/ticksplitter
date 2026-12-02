#!/usr/bin/env python3
"""Each proof rejects a planted bug: every mutant below is one line of src/ changed, and its proof
must find a counterexample (sby FAIL, not merely an induction that does not close). A proof no
mutant breaks proves nothing. In the container:

    python3 test/formal/mutants.py [proof ...]
"""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# proof (its .sby, task) -> [(file in src/, line as it is, the mutant, what it breaks)]
MUTANTS = {
    ("fifo", "prove"): [
        ("fifo.v", "txr_rd1 == tx_size ? 8'd0 : txr_rd1;", "txr_rd1 == tx_size ? 8'd1 : txr_rd1;",
         "the TX ring's reads wrap to its second word"),
        ("fifo.v", "rxh <= rxh + {1'b0, do_rxst};", "rxh <= rxh;",
         "the RX front stores the same word to the ring every time"),
    ],
    ("placement", "prove"): [
        ("ts_sm.v", "pr[i] = pr[i - 1] & q_due[i] & ~cfl[i];", "pr[i] = pr[i - 1] & q_due[i];",
         "two delays for one output leave in one clock, OR-ed"),
        ("ts_sm.v", "q_t[0][31:8] == now_n & ~h_late}", "q_t[0][31:8] == now & ~h_late}",
         "the head waits a clock past its own"),
        ("ts_sm.v", "? q_f[q_nh] | ~q_nd[23] : qw & qw_f;", "? q_f[q_nh] : qw & qw_f;",
         "a head past its clock is not late: it never leaves"),
        ("ts_sm.v", "ar_d0 = ar_d0 | q_t[i][7:0];", "ar_d0 = ar_d0 | q_t[0][7:0];",
         "the delay of the head, not of the write"),
        ("ts_sm.v", "wire        qw            = tw_ok & (on_time | (q_busy & ~strict));",
         "wire        qw            = tw_ok & (on_time | q_busy);",
         "strict: a late timed write on a busy queue is queued instead of dropped"),
        ("ts_sm.v", "wire        imm_go        = ~q_busy & (~at_t | (~on_time & ~strict));",
         "wire        imm_go        = ~q_busy & (~at_t | ~on_time);",
         "strict: a late timed write on an empty queue applies immediately instead of dropped"),
        ("ts_sm.v", "late_d = (tw_ok & ~on_time) | (p_ctl_op & pau_late);",
         "late_d = (tw_ok & ~on_time & ~strict) | (p_ctl_op & pau_late);",
         "strict: a dropped late timed write does not set late"),
        ("ts_sm.v", "pl_late = lp | cdrop;",
         "pl_late = (lp & ~strict) | cdrop;",
         "strict: a dropped late head does not set late"),
        ("ts_sm.v", "pl_late = lp | cdrop;",
         "pl_late = lp | (cdrop & ~strict);",
         "strict: a dropped conflicting write does not set late"),
        ("ts_sm.v", "if (lp & ~strict) begin",
         "if (lp) begin",
         "strict: a late head applies to the pins instead of being dropped"),
    ],
    ("placer", "prove1"): [
        ("ticksplitter.v", "wire [8:0]  v0    = (te0 & ~te1) ? n_x : n_p;",
         "wire [8:0]  v0    = te0 ? n_x : n_p;", "output 0 takes output 1's select when both place"),
        ("ticksplitter.v", "= e0 ? v0 : pl_hold[2*s]", "= hit0 ? v0 : pl_hold[2*s]",
         "a timed write's select is dropped, only the PAU's is kept"),
    ],
    ("tick_enc", "prove"): [
        ("tick_in.v", "assign y[g]     = maj(q[16*g+15], q[16*g+16], q[16*g+17]) ^ lvl;",
         "assign y[g]     = q[16*g+16] ^ lvl;", "a group's end read from one latch, not three"),
        ("tick_in.v", "if (maj(slice[i], slice[i+1], slice[i+2]) ^ lvl)",
         "if (slice[i+1] ^ lvl)", "a tap read from one latch, not three"),
        ("tick_in.v", "assign lvl = maj(q[0], q[1], q[2]);", "assign lvl = q[0];",
         "the level read from one latch"),
    ],
    ("tick_in", "prove"): [
        ("tick_in.v", "assign seen[g+1] = seen[g] | y[g];", "assign seen[g+1] = y[g];",
         "the encoder takes every group past an edge, not the first"),
        ("tick_in.v", "a_k   <= kl + LEAD[7:0];", "a_k   <= kh + LEAD[7:0];",
         "the low half's code read from the high half's bank"),
        ("tick_in.v", "ev  <= {lh ^ a_lvl, a_lvl ^ lvl};", "ev  <= {lh ^ lvl, a_lvl ^ lvl};",
         "the high half compared with the half before the low one"),
    ],
    ("events", "prove"): [
        ("ts_sm.v", "assign l_ovr[l] = (i0 & base == 3'd4) | (i1 & n1 == 3'd4);",
         "assign l_ovr[l] = (i0 & base == 3'd4);", "a line's second event of a clock lost silently"),
        ("ts_sm.v", "wire w1_n = e1 & (e0 ? em1[j] : enx[j]);",
         "wire w1_n = e1 & enx[j];", "a line's second event of a clock written over the first"),
        ("ts_sm.v", "if (l_w1[i2])         begin el_t0[i2] <= ev_t1;        el_l0[i2] <= ev_l[1];      end",
         "if (l_w1[i2])         begin el_t0[i2] <= ev_t1;        el_l0[i2] <= ev_l[0];      end",
         "line 0's second event queued with the first one's level"),
    ],
    ("delivery", "prove1"): [
        ("ticksplitter.v", "wire [7:0]  o0 = p0[20:12] >= 9'd128 ? 8'd128 : p0[19:12];",
         "wire [7:0]  o0 = p0[19:12];", "a low-half event's offset not held to its half"),
        ("ticksplitter.v", "wire        l0 = tk_ev[2*c + 1] ? ~l1 : l1;",
         "wire        l0 = l1;", "a low-half event takes the level after the high half's"),
    ],
    ("sm_pins", "prove"): [
        ("ts_sm.v", "wire [15:0] set_mp = set_m & pin_mask;", "wire [15:0] set_mp = set_m;",
         "SET writes pins outside PIN_MASK"),
        ("ts_sm.v", "wire [15:0] out_mp = out_m & pin_mask;", "wire [15:0] out_mp = out_m;",
         "OUT writes pins outside PIN_MASK"),
    ],
    ("isa", "prove"): [
        ("ts_sm.v", "wire [7:0] pc_next  = (pc_c == wrap_top) ? wrap_bot : pc_c + 8'd1;",
         "wire [7:0] pc_next  = pc_c + 8'd1;", "the PC ignores WRAP"),
        ("ts_sm.v", "3'd3:    alu_r = alu_d | alu_s;", "3'd3:    alu_r = alu_d ^ alu_s;",
         "ALU OR computes XOR"),
        ("ts_sm.v", "wire        ge_t    = d_tn[31] ? tn_nz : ~tn_nz;",
         "wire        ge_t    = d_tn[31] | ~tn_nz;", "passed at now - T = 2^31 (the bug it found)"),
    ],
}


def run(proof: str, task: str, file: str, line: str, mutant: str) -> str:
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        shutil.copytree(ROOT / "src", tmp / "src")
        shutil.copytree(ROOT / "test/formal", tmp / "test/formal",
                        ignore=lambda _, names: [n for n in names if (ROOT / "test/formal" / n).is_dir()])
        src = tmp / "src" / file
        text = src.read_text()
        if text.count(line) != 1:
            return f"line not found once in src/{file}"
        src.write_text(text.replace(line, mutant))
        r = subprocess.run(["sby", "-f", f"{proof}.sby", task], cwd=tmp / "test/formal",
                           capture_output=True, text=True)
        return {0: "PASS", 2: "FAIL"}.get(r.returncode, f"rc {r.returncode}")


def main() -> None:
    wanted = set(sys.argv[1:])
    bad = 0
    for (proof, task), mutants in MUTANTS.items():
        if wanted and proof not in wanted:
            continue
        for file, line, mutant, what in mutants:
            got = run(proof, task, file, line, mutant)
            bad += got != "FAIL"
            print(f"{'ok  ' if got == 'FAIL' else 'MISS'} {proof}: {what} ({got})", flush=True)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
