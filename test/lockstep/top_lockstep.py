"""top_lockstep.py - the Tiny Tapeout top (src/tt_um_theotacconi_ticksplitter.v: SPI slave,
chip core, memory models, delay lines) driven through its pads by a bit-banged SPI master,
against chip.py.

Every clock the model makes the host access the RTL's SPI slave makes (top_tb.v brings it out),
and the pads are compared; every MISO word must be what the model reads: the STATUS of the
previous transaction's SM during the header, the read words, 0 for RX_POP words beyond its
count, a word for each word read, the SM's STATUS as it starts for any other word (within two
SCLK phases); and the accesses the RTL's slave makes must be the ones the transaction on MOSI
asks for (a read may read one register ahead). host.Host loads and runs random programs
through it, with random SPI traffic.

Verilator has no delays: the lines' models (src/tick_line.v) pass edges at once, so a timed
output's pad shows at the clock edge the level its placed edge leaves (chip.pins_after; chip.pins
holds a placed pin's level until its edge) and the timed inputs stay off
(chip_lockstep.py checks the core's event path; test/tick, the front end; test.py, both).

    python3 test/lockstep/top_lockstep.py [--seed N] [--runs N] [--cycles N]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from vsim import VSim                                                    # noqa: E402

from chip import (OP_IMEM_RD, OP_IMEM_WR, OP_REG_RD, OP_REG_WR, OP_RX_POP, OP_TX_PUSH, Chip,  # noqa: E402
                  header)
from chip_lockstep import Mismatch, main, random_load                         # noqa: E402
from host import Host                                                    # noqa: E402

N_SM = 1                                                 # the top's localparam
SOURCES = ["spi.v", "pau.v", "ts_sm.v", "fifo.v", "ticksplitter.v", "imem.v", "fifo_ram.v",
           "tick_in.v", "tick_line.v", "tt_um_theotacconi_ticksplitter.v", str(HERE / "top_tb.v")]
HALF = 3                                   # clocks of each SCLK phase (SCLK = clk / 6)


class SpiTop:
    """The RTL top and the model clocked together; spi() is a transaction on the pads, so
    host.Host drives it as it drives a Chip."""

    def __init__(self) -> None:
        self.rtl = VSim(SOURCES, "top_tb")
        self.chip = Chip(N_SM)
        self.sms = self.chip.sms
        self.pin_in = 0                                  # input pads, bit = pin
        self.cs = self.sclk = self.mosi = 0
        self.cs = 1
        self.last_sm = 0
        self.accesses: list[tuple[int, int, int, int]] = []   # the RTL's host accesses: op, SM, addr, data
        self.statuses: list[int] = []                    # the transaction's SM's STATUS, every clock
        self.sm = 0
        r = self.rtl
        r["ui_in"] = self._ui()
        r["uio_in"] = 0
        r["rst_n"] = 0
        r.tick()
        r["rst_n"] = 1

    @property
    def cycle(self) -> int:
        return self.chip.cycle

    def _ui(self) -> int:
        return (self.pin_in >> 11 & 0x1F) << 3 | self.cs << 2 | self.mosi << 1 | self.sclk

    def step(self, cycles: int = 1) -> list[int]:
        """Clock both; returns the words the model read for the RTL's read accesses."""
        reads = []
        r, chip = self.rtl, self.chip
        for _ in range(cycles):
            r["ui_in"] = self._ui()
            r["uio_in"] = self.pin_in & 0xFF
            r.eval()
            chip.pin_in = self.pin_in
            if r["h_valid"]:
                op = r["h_op"]
                self.accesses.append((op, r["h_sm"], r["h_addr"], r["h_wdata"]))
                value = chip.host(op, min(r["h_sm"], len(chip.sms) - 1), r["h_addr"], r["h_wdata"])
                if op in (OP_REG_RD, OP_RX_POP, OP_IMEM_RD):
                    reads.append(value)
            else:
                chip.step()
            r.tick()
            self.statuses.append(chip._sm_status_reg(chip.sms[self.sm]))
            out, oe = chip.pins_after
            uo = r["uo_out"]
            self._check("uo_out pins", uo >> 2, out >> 10 & 0x3F)
            self._check("HOST_IRQ", uo >> 1 & 1, chip.host_irq)
            self._check("uio_out", r["uio_out"], out & 0xFF)
            self._check("uio_oe", r["uio_oe"], oe & 0xFF)
        return reads

    def spi(self, hdr: int, words=()) -> list[int]:
        """One transaction, SCLK = clk / 6, mode 0: MISO sampled at each rising edge."""
        op, n, addr = hdr >> 13 & 7, hdr >> 11 & 3, hdr & 0x3F
        n = min(n, len(self.sms) - 1)
        self.cs = 0
        self.accesses.clear()
        reads = self.step(2)                             # CS_N through the synchronizer
        expect = [self.chip._sm_status_reg(self.sms[self.last_sm])]
        self.last_sm = self.sm = n
        reads += self.step(HALF - 2)
        miso, starts = [], []                            # each word's first clock in statuses
        for word in [hdr, *words]:
            starts.append(len(self.statuses))
            got = 0
            for bit in range(15, -1, -1):
                self.mosi = word >> bit & 1
                reads += self.step(HALF)
                self.sclk = 1
                got = got << 1 | self.rtl["uo_out"] & 1
                reads += self.step(HALF)
                self.sclk = 0
            miso.append(got)
        self.cs = 1
        reads += self.step(2 * HALF)
        if op == OP_REG_RD:
            expect += reads[:len(words)]
        elif op == OP_IMEM_RD:                           # the first word is the address
            expect += [None] + reads[:len(words) - 1]
        elif op == OP_RX_POP:
            pops = addr or 64
            expect += reads[:min(pops, len(words))] + [0] * max(0, len(words) - pops)
        self._check_accesses(hdr, words)
        if op in (OP_REG_RD, OP_IMEM_RD, OP_RX_POP):
            self._check(f"MISO words expected of {hdr:#06x}", len(expect), len(miso))
        for k, (got, want) in enumerate(zip(miso, expect)):
            if want is not None:
                self._check(f"MISO word {k} of {hdr:#06x}", got, want)
        for k in range(1, len(miso)):                    # every other word: the SM's STATUS,
            if k < len(expect) and expect[k] is not None:
                continue
            near = set(self.statuses[starts[k] - 2 * HALF:starts[k] + 2 * HALF])   # as it starts
            if miso[k] not in near:
                raise Mismatch(f"clock {self.chip.cycle}: MISO word {k} of {hdr:#06x}: rtl={miso[k]:#x}, "
                               f"STATUS around its start {sorted(map(hex, near))}")
        return miso

    def _check_accesses(self, hdr: int, words) -> None:
        """The accesses the RTL's SPI slave made are the ones the transaction on MOSI asks for."""
        op, n, addr = hdr >> 13 & 7, hdr >> 11 & 3, hdr & 0x3F
        if op in (OP_REG_WR, OP_REG_RD):
            want = [(op, addr + k, w if op == OP_REG_WR else None) for k, w in enumerate(words)]
        elif op == OP_TX_PUSH:
            want = [(op, None, w) for w in words]
        elif op == OP_RX_POP:
            want = [(op, None, None)] * min(addr or 64, len(words))
        elif op in (OP_IMEM_WR, OP_IMEM_RD):
            want = [(op, None, w if op == OP_IMEM_WR else None) for w in words[1:]]
        else:
            want = []
        got = [(o, a if w[1] is not None else None, d if w[2] is not None else None)
               for (o, sm, a, d), w in zip(self.accesses, want + [(None, None, None)] * len(self.accesses))]
        extra = op in (OP_REG_RD, OP_IMEM_RD) and len(self.accesses) == len(want) + 1   # a read ahead
        self._check(f"host accesses of {hdr:#06x}: {self.accesses} for {want}", len(self.accesses) - extra,
                    len(want))
        for g, w in zip(got, want):
            if g != w:
                raise Mismatch(f"clock {self.chip.cycle}: host access of {hdr:#06x}: rtl={g} mosi={w}")
        if any(sm != n for _, sm, a, _ in self.accesses if a < 0x20):
            raise Mismatch(f"clock {self.chip.cycle}: host accesses of {hdr:#06x} to SM {n}: {self.accesses}")

    def _check(self, what: str, rtl: int, model: int) -> None:
        if rtl != model:
            raise Mismatch(f"clock {self.chip.cycle}: {what}: rtl={rtl:#x} model={model:#x}")


def run(seed: int, cycles: int) -> None:
    rng = random.Random(seed)
    top = SpiTop()
    host = Host(top)
    for n in range(N_SM):
        random_load(top.chip, host, n, rng, ticks=False)
    host.start(rng.randrange(1, 1 << N_SM))
    while top.cycle < cycles:
        k = rng.random()
        n = rng.randrange(N_SM)
        h = rng.choice([n, rng.randrange(4)])            # a header may name an SM beyond the last
        if k < .3:
            host.push(n, [rng.randrange(1 << 16) for _ in range(rng.randrange(1, 6))])
        elif k < .55:
            count = rng.randrange(1, 6)
            top.spi(header(OP_RX_POP, h, count), [0] * (count + rng.randrange(3)))
        elif k < .65:
            addr, count = rng.choice([rng.randrange(0x2A), rng.randrange(0x30, 0x3E)]), rng.randrange(1, 4)
            if addr < 0x2A:                              # a burst stops short of REF_RISE and REF_FALL:
                count = min(count, 0x2A - addr)          # the lines' models have no delays (above)
            host.read(n, addr, count)
        elif k < .7:
            host.read(n, 0x26)
        elif k < .72:                                    # instructions back through MISO
            top.spi(header(OP_IMEM_RD, h, 0), [rng.randrange(256)] + [0] * rng.randrange(1, 4))
        else:
            top.step(rng.randrange(1, 100))
        if rng.random() < .3:
            top.pin_in ^= 1 << rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15])


if __name__ == "__main__":
    main(run, 20, 20000)
