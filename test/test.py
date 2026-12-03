"""cocotb tests of the whole chip, through its pins only (HOST.md), so the same tests run on the
RTL and on the hardened gate-level netlist (make GATES=yes).

The test is the host microcontroller: SPI on ui_in[2:0] / uo_out[0] at SCLK = clk / 6, the
transactions sim/model/host.py makes to load a program (recorded, then played on the pins),
and the reference devices of test/shared/devices.py on the PIO pins. test/lockstep/ checks the
same RTL against the model clock by clock; these tests check the chip as a host and a board
see it.

    test_id_and_registers   ID (0x1154), reset values (0x01..0x1F, 0x30..0x3F), write and read
                            back, IMEM_RD, the header's MISO
    test_cs_n_timing        HOST.md's CS_N setup/idle limits (5 clocks before SCLK, 2 idle)
    test_fifo_echo          TX FIFO -> SM -> RX FIFO through the SRAM rings, RX_POP's count,
                            at three splits of the memory (FIFO_SPLIT 0/16, 1, 31)
    test_uart_tx            programs/uart/uart_tx.asm judged by the reference UART receiver
    test_uart_rx            programs/uart/uart_rx.asm fed by the reference UART transmitter
    test_alu_and_timing     every ALU operation, runtime COND write, TIME (T, S, U, measure
                            into X, wait until t), timed SET @t / @t+ edges on the pins
    test_timed_input        sub-clock edges on a uio pin after reference calibration settles,
                            checked against the true instant within 2 taps
    test_code_density       raw mode: each edge's tap code, a host table from their density against
                            the chip's conversion, judged on edges at known phases
    test_timed_output       sub-clock edges on a timed uo_out pin (OUT_TIMED), measured in ps
                            relative to the clock edge and checked against T within 2 taps
    test_selftest           programs/selftest on uio[4] looped back to itself: an edge at every
                            fraction of both polarities, placed and read back by the chip
    test_pins_10_to_15      SET on pins 10-15 (uo_out[2..7]), read back through ui_in[3..7]
                            by SM 0, and flag 0 on HOST_IRQ

At gate level the cells' functional models have no delay, so the delay lines have no taps to
measure with: the timed tests and the self-test need the routed delays (GL_SDF=1, an
SDF-annotated run) and are skipped otherwise.
"""
import os
import sys
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, First, RisingEdge, Timer
from cocotb.utils import get_sim_time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "sim" / "model"), str(ROOT / "test" / "shared"), str(ROOT / "programs" / "selftest")]
from asm import assemble                                       # noqa: E402
from chip import (CTRL, E_HI, E_LO, ID, IRQ, OP_IMEM_RD, OP_REG_RD, OP_REG_WR, OP_RX_POP,  # noqa: E402
                  OP_TX_PUSH, OUT_TIMED, PADS_BIDIR, PADS_IN, PADS_OUT, PC, PINBASE, PINS_OE,
                  REF_FALL, REF_RISE, STATUS, T_HI, T_LO, TICK_CFG, TICK_PINS, UNIT, WRAP,
                  Chip, header, sm_register)
from devices import UartRx, UartTx                             # noqa: E402
from host import Host                                          # noqa: E402
from seeds import seeded                                       # noqa: E402
from selftest import RUNS, delays, fit, for_pin                # noqa: E402

HALF = 3                    # clocks of each SCLK phase: SCLK = clk / 6, HOST.md's limit
CLK_NS = 20.0               # 50 MHz system clock
CLK_PS = 20_000.0
CLK_FS = 20_000_000
TICK_PS = CLK_PS / 256.0    # 78.125 ps per tick


class Recorder:
    """A Chip for host.Host that records its SPI transactions (to play them on the pins) and
    answers its reads as a stopped chip after reset would."""

    def __init__(self) -> None:
        self.transactions: list[tuple[int, list[int]]] = []

    def spi(self, hdr: int, words=()) -> list[int]:
        self.transactions.append((hdr, list(words)))
        op, addr = hdr >> 13, hdr & 0x3F
        if op == OP_REG_RD:
            return [0] + [{PADS_BIDIR: 0x00FF}.get(addr + k, 0) for k in range(len(words))]
        return [0] * (len(words) + 1)


class Board:
    """The chip's pins: the SPI host on ui_in, devices on the 16 pin positions."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.devices = []
        self.pullups = 0
        self.t = 0
        self.t0_fs = 0                              # sim time (fs) of the rising edge where now = 0
        self.spi_pins = 0b100                       # CS_N high
        self.ui_loop = False                        # uo_out[7:3] wired to ui_in[7:3]
        self.uio_force_mask = 0                     # pins driven directly (e.g. sub-clock edges)
        self.uio_force_val = 0

    async def start(self) -> None:
        dut = self.dut
        cocotb.start_soon(Clock(dut.clk, 20, unit="ns").start())
        dut.ena.value = 1
        dut.ui_in.value = self.spi_pins
        dut.uio_in.value = 0
        dut.rst_n.value = 0
        await ClockCycles(dut.clk, 10)
        dut.rst_n.value = 1
        self.t0_fs = get_sim_time("fs")
        cocotb.start_soon(self._pins())

    def set_uio_pin(self, pin: int, val: int) -> None:
        """Drive a uio input pin immediately (at any sub-clock instant) and hold it across clocks."""
        bit = 1 << pin
        self.uio_force_mask |= bit
        if val:
            self.uio_force_val |= bit
        else:
            self.uio_force_val &= ~bit
        cur = int(self.dut.uio_in.value)
        self.dut.uio_in.value = (cur & ~bit) | ((val & 1) << pin)

    async def _pins(self) -> None:
        """Every clock: resolve pins 0..7 (chip, devices, pull-ups), let the devices see them."""
        dut = self.dut
        while True:
            await RisingEdge(dut.clk)
            out, oe = int(dut.uio_out.value), int(dut.uio_oe.value)
            low = high = 0
            for d in self.devices:
                for pin, lv in d.drive.items():
                    if lv:
                        high |= 1 << pin
                    else:
                        low |= 1 << pin
            low |= oe & ~out
            high |= oe & out
            levels = ~low & (high | self.pullups) & 0xFF
            levels = (levels & ~self.uio_force_mask) | (self.uio_force_val & self.uio_force_mask)
            for d in self.devices:
                d.tick(self.t, levels)
            dut.uio_in.value = levels
            loop = int(dut.uo_out.value) & 0xF8 if self.ui_loop else 0
            dut.ui_in.value = loop | self.spi_pins
            self.t += 1

    async def spi(self, hdr: int, words=(), lead: int = HALF, idle: int = 2 * HALF) -> list[int]:
        """One transaction, mode 0, MSB first: the MISO words (header first). CS_N falls
        lead + HALF clocks before the first SCLK edge and stays high idle clocks after."""
        miso = []
        self.spi_pins = 0b000                       # CS_N low
        await ClockCycles(self.dut.clk, lead)
        for word in [hdr, *words]:
            got = 0
            for bit in range(15, -1, -1):
                mosi = word >> bit & 1
                self.spi_pins = mosi << 1
                await ClockCycles(self.dut.clk, HALF)
                got = got << 1 | int(self.dut.uo_out.value) & 1
                self.spi_pins = mosi << 1 | 1       # SCLK rises: both sides sample
                await ClockCycles(self.dut.clk, HALF)
            miso.append(got)
        self.spi_pins = 0b100
        await ClockCycles(self.dut.clk, idle)
        return miso

    async def read(self, sm: int, addr: int, count: int = 1) -> list[int]:
        return (await self.spi(header(OP_REG_RD, sm, addr), [0] * count))[1:]

    async def write(self, sm: int, addr: int, *words: int) -> None:
        await self.spi(header(OP_REG_WR, sm, addr), words)

    async def load(self, sm: int, source: str, **cfg) -> None:
        """What host.Host.load does: IMEM, registers, RESET, PC / X / Y; the SM stays stopped."""
        rec = Recorder()
        Host(rec).load(sm, assemble(source), **cfg)
        for hdr, words in rec.transactions:
            await self.spi(hdr, words)


@cocotb.test()
async def test_id_and_registers(dut):
    board = Board(dut)
    await board.start()
    assert await board.read(0, ID) == [0x1154], "ISA v1, 1 SM, 'T'"
    assert await board.read(0, PADS_OUT, 3) == [0xFCFF, 0xF8FF, 0x00FF]
    assert await board.read(0, PINS_OE) == [0xFC00]
    assert await board.read(0, TICK_CFG) == [0xC080]                # placer gain 770
    model = Chip(1)
    got_lo = await board.read(0, 1, 31)                         # registers 0x01..0x1F
    want_lo = [sm_register(model.sms[0], a, 0xFF) for a in range(1, 32)]
    assert got_lo == want_lo, f"SM 0 0x01..0x1F after reset: {[hex(v) for v in got_lo]}"
    got_hi = await board.read(0, 0x30, 16)                      # registers 0x30..0x3F
    want_hi = [sm_register(model.sms[0], a, 0xFF) for a in range(0x30, 0x40)]
    assert got_hi == want_hi, f"SM 0 0x30..0x3F after reset: {[hex(v) for v in got_hi]}"
    prog = list(assemble("set x, 5\nset y, 3\nmov isr, x\nloop:\njmp loop"))     # words of every kind
    assert len(set(prog)) == 4 and 0 not in prog
    await board.load(0, "set x, 5\nset y, 3\nmov isr, x\nloop:\njmp loop")
    assert (await board.spi(header(OP_IMEM_RD, 0), [0] * 5))[2:] == prog          # from address 0
    assert (await board.spi(header(OP_IMEM_RD, 0), [2, 0, 0]))[2:] == prog[2:]    # from address 2
    await board.write(0, WRAP, 0x2A05, 0xFFFF, 0x3421)          # WRAP, reserved 0x02, PINBASE
    assert await board.read(0, WRAP, 3) == [0x2A05, 0x0000, 0x3421]
    await board.write(0, UNIT, 0x0005, 0x1312, 0x1B1A)          # UNIT, TICK_PINS, OUT_TIMED
    assert await board.read(0, UNIT, 3) == [0x0005, 0x1312, 0x1B1A]
    # the header's MISO is STATUS at CS_N fall: bit 5 = enabled (0 before CTRL=1, 1 after)
    assert (await board.spi(header(OP_REG_WR, 0, CTRL), [0b01]))[0] >> 5 & 1 == 0
    assert (await board.spi(header(OP_REG_RD, 0, STATUS), [0]))[0] >> 5 & 1 == 1


@cocotb.test()
async def test_cs_n_timing(dut):
    """HOST.md's CS_N limits: CS_N falls 5 clocks before the first SCLK edge and the header's
    MISO is already STATUS (its MSB first); CS_N high for 2 clocks between transactions."""
    board = Board(dut)
    await board.start()
    await board.write(0, PC, 0xA5)                             # STATUS[15:8] = PC: MSB 1
    want = (await board.read(0, STATUS))[0]
    assert want >> 8 == 0xA5
    for _ in range(3):
        await board.spi(header(OP_RX_POP, 0, 1), [0, 0], idle=2)   # MISO ends at 0
        got = await board.spi(header(OP_REG_RD, 0, STATUS), [0], lead=5 - HALF, idle=2)
        assert got == [want, want], [hex(v) for v in got]
        await board.write(0, PC, 0x3C)                         # a write, then a read 2 clocks on
        await board.spi(header(OP_REG_WR, 0, PC), [0xA5], idle=2)
        assert await board.read(0, PC) == [0xA5]


@cocotb.test()
@cocotb.parametrize(split=[0, 1, 31])
async def test_fifo_echo(dut, split):
    """150 words through an echo program: the SRAM rings fill (128 words each, or TX 8 and RX
    248, or TX 248 and RX 8); RX_POP of a count."""
    board = Board(dut)
    await board.start()
    await board.load(0, "loop:\npull block\nmov isr, osr\npush block\njmp loop", fifo_split=split)
    await board.write(0, CTRL, 0b01)
    words = seeded(1).choices(range(1 << 16), k=150)
    for k in range(0, len(words), 30):
        await board.spi(header(OP_TX_PUSH, 0), words[k:k + 30])
    got = []
    while len(got) < len(words):
        k = min(64, len(words) - len(got))
        got += (await board.spi(header(OP_RX_POP, 0, k & 63), [0] * k))[1:]
    assert got == words
    await board.spi(header(OP_TX_PUSH, 0), [0xBEEF, 0xCAFE])
    await ClockCycles(dut.clk, 50)
    assert (await board.spi(header(OP_RX_POP, 0, 1), [0, 0, 0]))[1:] == [0xBEEF, 0, 0], \
        "one pop: the words beyond it read 0"
    assert (await board.spi(header(OP_RX_POP, 0, 1), [0]))[1:] == [0xCAFE], "none lost"


@cocotb.test()
async def test_uart_tx(dut):
    board = Board(dut)
    board.pullups = 1
    await board.start()
    bit_clocks = 24
    rx = UartRx(0, bit_clocks)
    board.devices.append(rx)
    # uart_tx.asm has .unit 1 (2 ticks/unit): X = bit_clocks * 256 / 2
    await board.load(0, (ROOT / "programs/uart/uart_tx.asm").read_text(), x=bit_clocks * 128)
    data = seeded(2).choices(range(256), k=12)
    await board.spi(header(OP_TX_PUSH, 0), data)
    await board.write(0, CTRL, 0b01)
    await ClockCycles(dut.clk, bit_clocks * 10 * (len(data) + 2))
    assert rx.frames == data, rx.frames
    assert rx.errors == []
    assert (await board.read(0, STATUS))[0] >> 6 & 1 == 0, "no late timed write"


@cocotb.test()
async def test_uart_rx(dut):
    board = Board(dut)
    board.pullups = 1 << 3
    await board.start()
    bit_clocks = 32
    # uart_rx.asm has .unit 1 (2 ticks/unit): X = bit, Y = half-bit
    await board.load(0, (ROOT / "programs/uart/uart_rx.asm").read_text(),
                     x=bit_clocks * 128, y=bit_clocks * 64)
    await board.write(0, CTRL, 0b01)
    data = seeded(3).choices(range(256), k=12)
    tx = UartTx(3, bit_clocks, data, start=board.t + 20)
    board.devices.append(tx)
    await ClockCycles(dut.clk, tx.end - board.t + 100)
    got = (await board.spi(header(OP_RX_POP, 0, len(data)), [0] * len(data)))[1:]
    assert [w >> 8 for w in got] == data
    assert int(dut.uo_out.value) >> 1 & 1 == 0, "no framing error: HOST_IRQ low"
    status = (await board.read(0, STATUS))[0]
    assert status >> 6 & 3 == 0, f"no late or overrun: STATUS={status:#06x}"


ALU_AND_TIMING = """
.unit 4
.set_pins 0 1
.x 0x1234
.y 0x00F0
    set pindirs, 1
    set pins, 0
    mov isr, x
    push
    rev isr, x
    push
    mov isr, x
    and isr, y
    push
    mov isr, x
    or isr, y
    push
    mov isr, x
    xor isr, y
    push
    mov isr, x
    xnor isr, y
    push
    mov isr, x
    add isr, y
    push
    mov isr, x
    sub isr, y
    push
    time now + 0            ; T = c0 * 256 (U = 4 -> 16 units/clock)
    nop
    nop
    nop
    time x, now             ; (4 clocks) >> 4 = 64
    mov isr, x
    push
    time + 320              ; T = (c0 + 20) * 256
    time - 64               ; T = (c0 + 16) * 256
    wait until t            ; completes at c0 + 16
    time x, now             ; next clock c0 + 17 -> (1 clock) >> 4 = 16
    mov isr, x
    push
    time step 160           ; S = 160 units = 10 clocks
    time at least now + 80  ; T = now + 5 clocks
    set pins, 1 @t+         ; rising edge at T0, T += 10 clocks
    set pins, 0 @t+         ; falling edge at T0 + 10, T += 10 clocks
    set pins, 1 @t          ; rising edge at T0 + 20
    pull block
    mov cond, osr           ; slot 1 = bit 0 of Y (0x0150)
    set x, 0x42
    set y, 1
    jmp cond1, one
    set x, 2
one:
    mov isr, x
    push
    set y, 0
    jmp cond1, wrong
    set x, 3
wrong:
    mov isr, x
    push
halt:
    jmp halt
"""


class PinWatcher:
    """Minimal device that records (clock, level) transitions on one pin."""

    def __init__(self, pin: int) -> None:
        self.pin = pin
        self.drive = {}
        self.edges: list[tuple[int, int]] = []
        self._prev: int | None = None

    def tick(self, t: int, levels: int) -> None:
        lv = levels >> self.pin & 1
        if self._prev is not None and lv != self._prev:
            self.edges.append((t, lv))
        self._prev = lv


@cocotb.test()
async def test_alu_and_timing(dut):
    """Eight ALU ops on X = 0x1234 and Y = 0x00F0, TIME (T, S, U = 4, measure into X, wait
    until t), timed SET @t / @t+ edges judged on pin 0 by clock count, and a runtime COND write."""
    board = Board(dut)
    watcher = PinWatcher(0)
    board.devices.append(watcher)
    await board.start()
    await board.load(0, ALU_AND_TIMING)
    await board.spi(header(OP_TX_PUSH, 0), [0x0150])            # COND1 = bit 0 of Y
    await board.write(0, CTRL, 0b01)
    await ClockCycles(dut.clk, 200)
    got = (await board.spi(header(OP_RX_POP, 0, 12), [0] * 12))[1:]
    assert got == [0x1234, 0x2C48, 0x0030, 0x12F4, 0x12C4, 0xED3B, 0x1324, 0x1144,
                   64, 16, 0x0042, 3], [hex(w) for w in got]
    assert len(watcher.edges) == 3, watcher.edges
    t0 = watcher.edges[0][0]
    rel = [(t - t0, lv) for t, lv in watcher.edges]
    assert rel == [(0, 1), (10, 0), (20, 1)], f"timed SET @t/@t+ edges: {rel}"
    assert (await board.read(0, STATUS))[0] >> 6 & 1 == 0, "no late timed write"


TIMED_IN_PROG = """
.unit 0
.tick_a 4
loop:
    pull block              ; host arms one measurement window
    time now + 0            ; T = exact rising clock edge
    wait event a            ; capture next edge on channel A into E
    time x                  ; X = (E - T) in ticks (U = 0)
    mov isr, x
    push block
    jmp loop
"""


NO_TAPS = os.environ.get("GATES") == "yes" and os.environ.get("GL_SDF") != "1"   # zero-delay cells
ROUTED = os.environ.get("GL_SDF") == "1"


def latency_fit(name: str, pts: list[tuple[str, int, float, float]], tol_ps: float,
                scaled: bool) -> tuple[float, dict[int, float]]:
    """pts: (label, level, x, y) in ps, y measured for x. Silicon adds a fixed latency per edge
    polarity (pad, clock tree, line entry), so y = x * s + a[level]: fit the scale s (1 unless
    `scaled`) and the latencies, log them, and assert every point within tol_ps of the fit."""
    a, s = {}, 1.0
    by = {lv: [q for q in pts if q[1] == lv] for lv in (0, 1)}
    mean = {lv: (sum(q[2] for q in g) / len(g), sum(q[3] for q in g) / len(g)) for lv, g in by.items()}
    if scaled:
        num = sum((q[2] - mean[q[1]][0]) * (q[3] - mean[q[1]][1]) for q in pts)
        den = sum((q[2] - mean[q[1]][0]) ** 2 for q in pts)
        s = num / den
    for lv in (0, 1):
        a[lv] = mean[lv][1] - s * mean[lv][0]
    bad = []
    for label, lv, x, y in pts:
        r = y - (s * x + a[lv])
        cocotb.log.info(f"{name} {label} lvl={lv}: off the fit by {r:+.1f} ps")
        if abs(r) > tol_ps:
            bad.append(f"{label}: {r:+.1f} ps off the fit (> {tol_ps:.1f} ps)")
    cocotb.log.info(f"{name}: scale {s:.4f}, latency rising {a[1]:+.1f} ps, falling {a[0]:+.1f} ps")
    assert not bad, "; ".join(bad)
    return s, a


@cocotb.test(skip=NO_TAPS)
async def test_timed_input(dut):
    """Sub-clock rising and falling edges on uio[4] across both clock halves after >= 2 reference
    windows settle; check E and the SM's measured (E - T) against the true instant: each reading's
    offset into its half against the true one, a line within 2 taps (3 at gate level, where each
    tap has its own delay) of slope 1 (the input lines' taps against the reference's)."""
    board = Board(dut)
    await board.start()
    board.set_uio_pin(4, 0)
    await board.load(0, TIMED_IN_PROG)
    # Wait >= 2 reference windows (2 x 256 clocks) + 40 clocks for divider settlement
    await ClockCycles(dut.clk, 2 * 256 + 40)
    ref_r, ref_f = await board.read(0, REF_RISE, 2)
    tap_ps = CLK_PS / ((ref_r + ref_f + 768) / 256)                  # the lines' mean tap
    cocotb.log.info(f"timed_input REF_RISE={ref_r:#06x} REF_FALL={ref_f:#06x}: {tap_ps:.1f} ps a tap")
    if ROUTED:                       # 48..192 taps a half clock: 52..208 ps, past every corner
        assert 0x3000 <= ref_r <= 0xC000 and 0x3000 <= ref_f <= 0xC000, \
            f"REF_RISE={ref_r:#06x} REF_FALL={ref_f:#06x}"
    else:
        assert ref_r == 0x9100 and ref_f == 0x9100, f"REF_RISE={ref_r:#06x} REF_FALL={ref_f:#06x}"
    await board.write(0, CTRL, 0b01)

    # Offsets (ns) spanning both halves of the 20 ns clock, alternating rising/falling edges;
    # E against the instant the edge was driven: in time, not against the test's clock count
    offsets_ns = [1.35, 4.80, 8.75, 11.40, 15.25, 18.90]
    level = 0
    pts = []
    for off_ns in offsets_ns:
        await board.spi(header(OP_TX_PUSH, 0), [0])             # arm T = now
        await ClockCycles(dut.clk, 8)
        await RisingEdge(dut.clk)
        await Timer(round(off_ns * 1000), unit="ps")
        level ^= 1
        board.set_uio_pin(4, level)
        true_fs = get_sim_time("fs")
        true_ticks = (true_fs - board.t0_fs) * 256.0 / CLK_FS
        await ClockCycles(dut.clk, 10)
        meas = (await board.spi(header(OP_RX_POP, 0, 1), [0]))[1]
        t_lo, t_hi, e_lo, e_hi = await board.read(0, T_LO, 4)
        t_cur = t_lo | (t_hi << 16)
        e_cur = e_lo | (e_hi << 16)
        assert ((e_cur - t_cur) & 0xFFFFFFFF) == meas, f"E-T mismatch: {e_cur - t_cur} vs {meas}"
        cocotb.log.info(f"timed_input off={off_ns:5.2f}ns lvl={level}: E={e_cur} true={true_ticks:.2f}")
        x = off_ns * 1000 - (CLK_PS / 2 if off_ns * 1000 >= CLK_PS / 2 else 0)   # into its half
        pts.append((f"off={off_ns:5.2f}ns", level, x, (e_cur - true_ticks) * TICK_PS + x))
    assert (await board.read(0, STATUS))[0] >> 7 & 1 == 0, "no event overrun"
    s, a = latency_fit("timed_input", pts, (3 if ROUTED else 2) * tap_ps, scaled=True)
    # routed (ts18): 0.97 / 0.95 / 1.01, the input lines' first taps slower than the reference's
    assert abs(s - 1) <= (0.06 if ROUTED else 0.005), f"scale {s:.4f}: the input lines' taps"
    if not ROUTED:                                                  # the model's line: no latency
        assert abs(a[0]) <= 2 * tap_ps and abs(a[1]) <= 2 * tap_ps, a


TIMED_OUT_PROG = """
.unit 0
.set_pins 10 1
.timed_out 10
    set pins, 0
    pull block              ; initial delay from now (ticks)
    time now + osr          ; T = now + d0
loop:
    set pins, 1 @t          ; rising edge at T
    pull block
    time + osr              ; next T (falling)
    set pins, 0 @t          ; falling edge at T
    pull block
    time + osr              ; next T (rising)
    jmp loop
"""


TIMED_OD_PROG = TIMED_OUT_PROG.replace(".set_pins 10 1\n.timed_out 10\n",
                                       ".set_pins 3 1\n.timed_out 3\n.open_drain 3\n"
                                       ).replace("    set pins, 0\n", "    set pins, 0\n    set pindirs, 1\n", 1)


RAW_IN_PROG = """
.unit 0
.tick_a 4
.shift_in left
.push_thresh 16
.fifo_split 1
.wrap_target
    wait event a
    time x                  ; raw mode, T = 0: X = the code {bank, k}
    in x, 16 auto
.wrap
"""


@cocotb.test(skip=NO_TAPS)
async def test_code_density(dut):
    """The timed input's linearity corrected from the host by code density (board/density.py on
    the routed netlist): in raw mode (TICK_CFG[0]) the chip reports each edge's code {bank, k};
    edges alternately rising and falling, each level's two halves at phases spread evenly
    through the clock (a golden-ratio sequence each). Half of them build a table from code to time per level (each code's share
    of the codes seen is its share of the clock); the other half are judged against their true
    instants, converted as the chip does (raw_offset with REF_RISE, REF_FALL) and with the table.
    Logged: INL peak to peak and the error's spread, both ways. The table must not be worse.
    DENSITY_EDGES edges (default 1536: an hour a corner at gate level)."""
    from host import raw_offset
    n_edges = int(os.environ.get("DENSITY_EDGES", "1536"))
    board = Board(dut)
    await board.start()
    board.set_uio_pin(4, 0)
    await board.write(0, TICK_CFG, (await board.read(0, TICK_CFG))[0] | 1)
    await board.load(0, RAW_IN_PROG)
    await ClockCycles(dut.clk, 2 * 256 + 40)                        # two reference windows
    await board.write(0, CTRL, 0b01)
    golden = (5 ** 0.5 - 1) / 2
    edges, level = [], 0                                            # (level, true ticks, code)
    for start in range(0, n_edges, 240):                            # the RX FIFO holds 248
        batch = []
        for j in range(start, min(n_edges, start + 240)):
            group, m = j % 4, j // 4                                # level, half; each its own sequence
            phase_fs = round(((m + 0.5) * golden + group / 4) % 1 * CLK_FS) or 1
            await RisingEdge(dut.clk)
            await Timer(phase_fs, unit="fs")
            level ^= 1
            board.set_uio_pin(4, level)
            batch.append((level, phase_fs * 256 / CLK_FS))
            await ClockCycles(dut.clk, 6)
        await ClockCycles(dut.clk, 6)
        codes = []
        while len(codes) < len(batch):                              # RX_POP pops up to 64
            k = min(64, len(batch) - len(codes))
            codes += (await board.spi(header(OP_RX_POP, 0, k & 63), [0] * k))[1:]
        edges += [(lv, t, c & 0x1FF) for (lv, t), c in zip(batch, codes)]
    ref = dict(zip((1, 0), await board.read(0, REF_RISE, 2)))
    assert (await board.read(0, STATUS))[0] >> 7 & 1 == 0, "no event overrun"
    train, test = [e for j, e in enumerate(edges) if j % 4 < 2], [e for j, e in enumerate(edges) if j % 4 >= 2]
    table = {}
    for lv in (0, 1):
        counts = {b: [0] * 256 for b in (0, 1)}
        for l, _, c in train:
            if l == lv:
                counts[c >> 8][c & 0xFF] += 1
        n = {b: sum(counts[b]) for b in (0, 1)}
        w1 = 256 * n[1] / (n[0] + n[1])
        for b, first, width in ((1, 0.0, w1), (0, w1 - 128, 256 - w1)):
            below, table[lv, b] = 0, []
            for k in range(256):
                table[lv, b].append(first + width * (below + counts[b][k] / 2) / n[b])
                below += counts[b][k]
    result = {}
    for name, offset in (("chip", lambda lv, c: raw_offset(c, ref[lv])),
                         ("table", lambda lv, c: table[lv, c >> 8][c & 0xFF])):
        for lv in (1, 0):
            err = [((128 * (c >> 8) - offset(l, c)) - t + 128) % 256 - 128 for l, t, c in test if l == lv]
            mean = sum(err) / len(err)
            err = [((e - mean + 128) % 256) - 128 for e in err]
            bins = [[] for _ in range(16)]
            for (l, t, c), e in zip([x for x in test if x[0] == lv], err):
                bins[int(t) % 256 // 16].append(e)
            inl = [sum(v) / len(v) for v in bins if v]
            sd = (sum(e * e for e in err) / len(err)) ** 0.5
            result[name, lv] = (max(inl) - min(inl), sd)
            cocotb.log.info(f"code_density {name:5} {'rise' if lv else 'fall'}: INL "
                            + " ".join(f"{x:+.1f}" for x in inl)
                            + f"; peak to peak {max(inl) - min(inl):.1f} ticks "
                            f"({(max(inl) - min(inl)) * TICK_PS:.0f} ps), error sd {sd:.2f} ticks "
                            f"({sd * TICK_PS:.0f} ps), {len(err)} edges")
    cocotb.log.info(f"code_density REF_RISE {ref[1] / 256:.1f} REF_FALL {ref[0] / 256:.1f} taps a half clock")
    for lv in (0, 1):
        assert result["table", lv][1] <= result["chip", lv][1] * 1.05, result


@cocotb.test(skip=NO_TAPS)
async def test_timed_output(dut):
    """Sub-clock rising and falling edges on pin 10 (uo_out[2], OUT_TIMED) across 0..255 ticks;
    measure each edge time in ps relative to the rising clock edge and check against T within 2 taps."""
    await timed_output(dut, TIMED_OUT_PROG, lambda: int(dut.uo_out.value) >> 2 & 1)


@cocotb.test(skip=NO_TAPS)
async def test_timed_output_gain_0(dut):
    """The fallback: with the placers' gain at 0 (TICK_CFG = 0) the same edges leave on their
    clock's edge, every fraction at one latency per polarity (within 2 taps): a clocked chip."""
    await timed_output(dut, TIMED_OUT_PROG, lambda: int(dut.uo_out.value) >> 2 & 1, gain_0=True)


@cocotb.test(skip=NO_TAPS)
async def test_timed_open_drain(dut):
    """The same edges on pin 3 (uio[3]) as an open-drain output, as I2C, 1-Wire, PS/2 and ISO 7816
    use it: the placed level drives the pad's enable (low while 0, released while 1), so the
    line's edges, read as the inverse of uio_oe[3], fall where the ticks say."""
    await timed_output(dut, TIMED_OD_PROG, lambda: 1 - (int(dut.uio_oe.value) >> 3 & 1),
                       lambda: int(dut.uio_out.value) >> 3 & 1, skip=1)


async def timed_output(dut, prog, level, never=None, skip=0, gain_0=False):
    """Run prog's edges and check them; level() reads the line, never() must stay 0 throughout.
    The first `skip` changes are the program's setup (an open-drain pin's enable), not its edges.
    gain_0: the placers' gain written 0 first; every edge then on its clock's edge."""
    board = Board(dut)
    await board.start()
    await board.load(0, prog)
    if gain_0:
        await board.write(0, TICK_CFG, 0)
    # Wait >= 2 reference windows so REF_RISE / REF_FALL and G have settled
    await ClockCycles(dut.clk, 2 * 256 + 40)
    ref_r, ref_f = await board.read(0, REF_RISE, 2)
    g = ((ref_r + ref_f + 768) * 770 + 8192) >> 14                  # G of the reset gain
    tap_ps = TICK_PS * 2048 / g                                     # a coarse placer tap
    cocotb.log.info(f"timed_output REF_RISE={ref_r:#06x} REF_FALL={ref_f:#06x}: G={g}, "
                    f"{tap_ps:.1f} ps a tap")

    # Target sub-clock tick positions (0..255), alternating rising and falling edges
    fracs = [0, 17, 64, 128, 191, 239, 255, 93]
    # Build tick deltas (>= 4 clocks each so every write is well ahead and line settles cleanly)
    deltas = [4 * 256 + fracs[0]]
    for prev_f, cur_f in zip(fracs, fracs[1:]):
        deltas.append(4 * 256 + ((cur_f - prev_f) & 0xFF))
    await board.spi(header(OP_TX_PUSH, 0), deltas)

    # Record every edge on uo_out[2] (pin 10) with sub-ps resolution
    edges: list[tuple[float, int]] = []

    driven = []                                         # an open-drain pad's value must stay 0

    async def watch_uo():
        prev = level()
        while True:
            if never is None:
                await dut.uo_out.value_change
            else:
                await First(dut.uio_oe.value_change, dut.uio_out.value_change)
            if never is not None and never():
                driven.append(get_sim_time("fs") / 1000.0)
            cur = level()
            if cur != prev:
                edges.append((get_sim_time("fs") / 1000.0, cur))
                prev = cur

    watcher = cocotb.start_soon(watch_uo())
    await board.write(0, CTRL, 0b01)
    await ClockCycles(dut.clk, 6 * len(fracs) + 40)
    watcher.cancel()

    assert not driven, f"the open-drain pad drove 1 at {driven[:4]} ps"
    edges = edges[skip:]
    assert len(edges) == len(fracs), f"expected {len(fracs)} edges, got {len(edges)}: {edges}"
    # each edge's offset into its launch clock, from the first edge: T_i - f_i is a whole clock
    # after T_0 - f_0, so the edges' times less those clocks leave f_i plus a fixed latency
    pts, launch = [], 0
    for i, ((t_edge_ps, lv), f) in enumerate(zip(edges, fracs)):
        assert lv == ((i + 1) & 1), f"edge {i}: expected level {(i + 1) & 1}, got {lv}"
        launch += deltas[i] - (f - fracs[i - 1] if i else f)        # ticks, a multiple of 256
        y = t_edge_ps - edges[0][0] - (launch - deltas[0] + fracs[0]) * TICK_PS
        pts.append((f"edge {i} f={f:3d}", lv, f * TICK_PS, y))
    assert (await board.read(0, STATUS))[0] >> 6 & 1 == 0, "no late timed write"
    if gain_0:                                          # y: the edge's offset into its clock
        for lv in (0, 1):
            ys = [y for _, l, _, y in pts if l == lv]
            assert max(ys) - min(ys) <= 2 * tap_ps, f"gain 0, level {lv}: offsets {ys} ps"
        return
    s, a = latency_fit("timed_output", pts, 2 * tap_ps, scaled=True)
    cocotb.log.info(f"timed_output: the gain for these taps is {770 / s:.0f} (TICK_CFG[15:6])")
    # the default gain is the routed layouts' (ts17, ts18: 768-773 over the corners; ts16 ~796)
    assert abs(s - 1) <= (0.05 if ROUTED else 0.005), f"scale {s:.4f}: the default gain is off"
    if not ROUTED:                                                  # the model's line: no latency
        assert abs(a[1] - a[0]) <= 2 * tap_ps, a


@cocotb.test(skip=NO_TAPS)
async def test_selftest(dut):
    """programs/selftest on uio[4], its pad looped back with no delay: the timed output places a
    rising and a falling edge at every fraction, the timed input on the same pad reads them back.
    Per polarity, the delays against the fraction are a line of slope 1 within the placer's and
    the input line's tolerances (test_timed_output, test_timed_input: 5 % and 6 %, 2 placer and
    3 input taps), behind a latency of the netlist's own (no pad delays at gate level)."""
    pin = 4
    board = Board(dut)
    await board.start()

    async def pad():                                    # the pad: what the chip drives, it reads
        while True:
            await First(dut.uio_out.value_change, dut.uio_oe.value_change)
            if int(dut.uio_oe.value) >> pin & 1:
                board.set_uio_pin(pin, int(dut.uio_out.value) >> pin & 1)

    board.set_uio_pin(pin, 0)
    cocotb.start_soon(pad())
    await ClockCycles(dut.clk, 2 * 256 + 40)            # two reference windows: REF and G settle
    ref_r, ref_f = await board.read(0, REF_RISE, 2)
    g = ((ref_r + ref_f + 768) * 770 + 8192) >> 14
    tap_out, tap_in = 2048 / g, 256 / ((ref_r + ref_f + 768) / 256)    # in ticks
    runs = {}
    for f0 in RUNS:
        await board.load(0, for_pin(pin), x=f0)
        await board.write(0, CTRL, 0b01)
        await ClockCycles(dut.clk, 32 + 64 * 24 + 200)
        assert (await board.read(0, STATUS))[0] >> 6 & 1 == 0, "no late timed write"
        runs[f0] = [w for _ in range(2) for w in (await board.spi(header(OP_RX_POP, 0, 64), [0] * 64))[1:]]
    for name, ys in delays(runs).items():
        lat, scale, res = fit(ys)
        worst = max(range(256), key=lambda f: abs(res[f]))
        cocotb.log.info(f"selftest {name}: latency {lat * TICK_PS:.0f} ps, scale {scale:.4f}, "
                        f"residual within {abs(res[worst]) * TICK_PS:.0f} ps (f = {worst})")
        assert abs(scale - 1) <= 0.11, f"{name}: scale {scale:.4f}"
        assert abs(res[worst]) <= 2 * tap_out + 3 * tap_in, f"{name}: {res[worst]:+.1f} ticks at f = {worst}"
        assert 0 < lat * TICK_PS < 17_000, f"{name}: latency {lat * TICK_PS:.0f} ps"


PINS_10_TO_15 = """
.unit 4
.set_pins 10 6
.in_pins 11
.shift_in left
    set pins, 0b101011      ; pin 10 = 1, pins 11..15 = 1, 0, 1, 0, 1 (uo_out[7:2])
    time now + 1024ticks    ; wait 4 clocks through ui_loop + 2-FF synchronizer
    wait until t
    in pins, 5              ; pins 11..15 through ui_in[3..7]
    push block
    irq 0                   ; HOST_IRQ
halt:
    jmp halt
"""


@cocotb.test()
async def test_pins_10_to_15(dut):
    """Pins 10-15 are uo_out[2..7] and pins 11-15 read from ui_in[3..7] (wired out to in here).
    SM 0 sets them, reads pins 11-15 back through ui_in, and raises HOST_IRQ."""
    board = Board(dut)
    board.ui_loop = True
    await board.start()
    await board.load(0, PINS_10_TO_15)
    assert int(dut.uo_out.value) >> 1 & 1 == 0, "HOST_IRQ low"
    await board.write(0, CTRL, 0b01)
    await ClockCycles(dut.clk, 40)
    assert int(dut.uo_out.value) >> 2 == 0b101011, f"uo_out {int(dut.uo_out.value):#04x}"
    assert (await board.spi(header(OP_RX_POP, 0, 1), [0]))[1:] == [0b10101]
    assert int(dut.uo_out.value) >> 1 & 1 == 1, "SM 0's flag 0 on HOST_IRQ"
    await board.write(0, IRQ, 0x0001)
    await ClockCycles(dut.clk, 10)
    assert int(dut.uo_out.value) >> 1 & 1 == 0, "HOST_IRQ cleared"
