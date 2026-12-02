"""v1_equiv.py - the chip core with one SM against itself at tag v1-safe (the hardened, signed-off
RTL): both src/ticksplitter.v builds through Verilator side by side, the same inputs every clock,
every output compared every clock. Within v1's registers (SHARE left at its reset value, MISC[2]
strict mode 0; reads of SHARE, LEAD and QMAX, which v1 reads as 0, are not compared) the two must
be the same machine.

Each run loads random words into IMEM and random configurations (sm_fuzz.py's random_sm), enables
the SM, and drives random host traffic (register reads and writes, TX pushes, RX pops, CTRL with
RESET and STEP, IMEM reads), random pins and random timed-input codes. In the container:

    python3 test/lockstep/v1_equiv.py [--runs N] [--cycles N] [--seed N] [--tag v1-safe]
"""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
import vsim                                                                      # noqa: E402
from vsim import VSim                                                            # noqa: E402

from chip import (COND_CFG, CTRL, MISC, OP_IMEM_RD, OP_IMEM_WR, OP_REG_RD, OP_REG_WR,  # noqa: E402
                  OP_RX_POP, OP_TX_PUSH, sm_register)
from sm_fuzz import CONFIG_REGS, random_sm, random_word                         # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
SOURCES = ["pau.v", "ts_sm.v", "fifo.v", "ticksplitter.v"]
INPUTS = ("h_valid", "h_op", "h_sm", "h_addr", "h_wdata", "pin_in", "tk_ev", "tk_k0", "tk_k1",
          "tk_lvl", "ref_k0", "ref_k1", "imem_rdata", "ram_rdata")
OUTPUTS = ("h_imem_rdata", "h_status", "host_irq", "pin_out", "pin_oe", "pad_val", "pad_dir",
           "pad_od", "tk_pin", "pl_en", "pl_pin", "pl_n", "imem_addr", "imem_we", "imem_wdata",
           "ram_addr", "ram_we", "ram_re", "ram_wdata")
NEW_REGS = (0x3C, 0x3D, 0x3E)          # SHARE, LEAD, QMAX: v1 reads them as 0


class Side:
    """One build with its IMEM and FIFO SRAM (one word each per clock, as the macros)."""

    def __init__(self, src: Path) -> None:
        vsim.SRC = src
        self.r = VSim(SOURCES, "ticksplitter", {"N_SM": 1})
        self.imem = [0] * 256
        self.ram = [0] * 256
        for k in INPUTS:
            self.r[k] = 0
        self.r["rst_n"] = 0
        self.r.tick()
        self.r["rst_n"] = 1

    def clock(self, inputs: dict) -> dict:
        r = self.r
        for k, v in inputs.items():
            r[k] = v
        r.eval()
        out = {k: r[k] for k in OUTPUTS}
        out["h_rdata"] = r["h_rdata"]
        r.tick()
        a = out["imem_addr"]
        if out["imem_we"]:
            self.imem[a] = out["imem_wdata"]
        else:
            r["imem_rdata"] = self.imem[a]
        a = out["ram_addr"]
        if out["ram_we"]:
            self.ram[a] = out["ram_wdata"]
        elif out["ram_re"]:
            r["ram_rdata"] = self.ram[a]
        return out


ACTIVITY = {"pin changes": 0, "placed edges": 0, "RX words": 0}


def run(seed: int, cycles: int, old: Side, new: Side) -> str | None:
    rng = random.Random(seed)
    for side in (old, new):            # a fresh chip
        side.__init__(side.src)
    sm, irq_mask = random_sm(rng, pau=True)
    sm.strict = False
    script = [(OP_REG_WR, CTRL, 0)]
    script += [(OP_IMEM_WR, a, w) for a, w in enumerate(sm.memory)]
    script += [(OP_REG_WR, a, sm_register(sm, a, irq_mask)) for a in CONFIG_REGS]
    script += [(OP_REG_WR, COND_CFG, s << 8 | b) for s, b in enumerate(sm.cond_cfg)]
    script += [(OP_REG_WR, CTRL, 1 << 4), (OP_REG_WR, 0x11, sm.pc), (OP_REG_WR, CTRL, 1)]
    pins = rng.randrange(1 << 16)
    last = 0
    for cyc in range(cycles):
        inp = {"h_valid": 0, "pin_in": pins}
        if script:
            op, addr, word = script.pop(0)
            inp.update(h_valid=1, h_op=op, h_sm=0, h_addr=addr, h_wdata=word)
        elif rng.random() < .3:
            k = rng.random()
            if k < .35:
                addr = rng.randrange(0x40)
                inp.update(h_op=OP_REG_RD, h_addr=addr)
            elif k < .5:
                inp.update(h_op=OP_TX_PUSH, h_wdata=rng.randrange(1 << 16))
            elif k < .65:
                inp.update(h_op=OP_RX_POP)
            elif k < .67:
                inp.update(h_op=OP_REG_WR, h_addr=CTRL,
                           h_wdata=rng.randrange(2) | (rng.random() < .2) << 4 | (rng.random() < .2) << 8)
            elif k < .7:
                inp.update(h_op=OP_IMEM_RD, h_addr=rng.randrange(256))
            elif k < .72:
                inp.update(h_op=OP_IMEM_WR, h_addr=rng.randrange(256), h_wdata=random_word(rng, True))
            else:
                addr = rng.choice([*CONFIG_REGS, 0x10, 0x12, 0x13, 0x14, 0x15, 0x16, 0x38, 0x39,
                                   rng.randrange(0x20, 0x30)])
                word = rng.randrange(1 << 16)
                if addr == MISC:
                    word &= ~4
                inp.update(h_op=OP_REG_WR, h_addr=addr, h_wdata=word)
            inp.update(h_valid=1, h_sm=0)
        if rng.random() < .2:
            pins ^= 1 << rng.randrange(16)
            inp["pin_in"] = pins
        if rng.random() < .3:
            inp.update(tk_ev=rng.randrange(16), tk_k0=rng.randrange(1 << 16), tk_k1=rng.randrange(1 << 16),
                       tk_lvl=rng.randrange(4))
        else:
            inp.update(tk_ev=0)
        inp.update(ref_k0=rng.randrange(120, 160), ref_k1=rng.randrange(120, 160))
        a, b = old.clock(inp), new.clock(inp)
        read = inp["h_valid"] and inp["h_op"] in (OP_REG_RD, OP_RX_POP)   # h_rdata: only then
        if not read or inp["h_op"] == OP_REG_RD and inp["h_addr"] in NEW_REGS:
            a["h_rdata"] = b["h_rdata"] = 0
        ACTIVITY["pin changes"] += a["pad_val"] != last
        ACTIVITY["placed edges"] += a["pl_n"] != 0
        ACTIVITY["RX words"] += read and inp["h_op"] == OP_RX_POP and a["h_rdata"] != 0
        last = a["pad_val"]
        diff = [f"{k}: v1={a[k]:#x} new={b[k]:#x}" for k in a if a[k] != b[k]]
        if diff:
            return f"clock {cyc}: " + ", ".join(diff[:6])
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=20)
    ap.add_argument("--cycles", type=int, default=4000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--tag", default="v1-safe")
    args = ap.parse_args()
    t0 = time.time()
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "src"
        src.mkdir()
        for f in SOURCES:
            (src / f).write_bytes(subprocess.run(["git", "show", f"{args.tag}:src/{f}"], cwd=ROOT,
                                                 check=True, capture_output=True).stdout)
        old, new = Side(src), Side(ROOT / "src")
        old.src, new.src = src, ROOT / "src"
        fails = 0
        for k in range(args.runs):
            err = run(args.seed * 100_003 + k, args.cycles, old, new)
            if err:
                fails += 1
                print(f"run {k} (seed {args.seed}): {err}")
    print(f"{args.runs - fails}/{args.runs} runs identical to {args.tag}, {args.cycles} clocks each, "
          f"{time.time() - t0:.0f} s; " + ", ".join(f"{k} {v}" for k, v in ACTIVITY.items()))
    raise SystemExit(1 if fails else 0)


if __name__ == "__main__":
    main()
