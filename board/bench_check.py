#!/usr/bin/env python3
"""bench_check.py - Is the bench ready? The checks a session runs before it uses the board, one
line each: the FPGA loaded with the current RTL, the bridge (bringup.py), every wire alone and
the Pico's peripherals (peripherals.py), the pad loopback (loopback.py), the I2C pull-ups, a
timed input on every pio pin from the chip's own pad and from the Pico, and the Pico's
IC_SDA_HOLD.

Wiring: the bridge and the peripherals' wires (board/README.md), ~5 kohm pull-ups from SCL and
SDA to 3V3. Before and after each check every Pico pin is an input again (main.py's x) and
every chip pin released, so the two never drive a wire together.

    python3 board/bench_check.py              # build the bitstream if a source is newer, load it
    python3 board/bench_check.py --no-load    # the FPGA as it is
    python3 board/bench_check.py pullups      # some checks only
"""

from __future__ import annotations

import argparse
import contextlib
import io
import random
import subprocess
import sys
import time
from pathlib import Path

from board import Board, Serial
import bringup
import loopback
import peripherals
from loopback import PULSE_MEASURE, release
from peripherals import Pico
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import PINS_IN, REF_FALL, REF_RISE             # noqa: E402
from host import Host                                    # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FPGA = ROOT / "fpga" / "tang_nano_20k"
TICK_NS = 1e9 / 27e6 / 256                               # a tick of the board's 27 MHz clock

# The Pico's registers by SYSINFO CHIP_ID's part (RP2040 2, RP2350 4): SIO GPIO_OUT_SET,
# GPIO_OUT_CLR and GPIO_OE, I2C1, PADS_BANK0
REGS = {2: dict(set=0xD0000014, clr=0xD0000018, oe=0xD0000020, i2c=0x40048000, pads=0x4001C000),
        4: dict(set=0xD0000018, clr=0xD0000020, oe=0xD0000030, i2c=0x40098000, pads=0x40038000)}

SKEW = """
.program skew
.unit 0
.wrap_target
    wait event a
    time event + 0
    time - 256              ; T = E_A - 1 clock
    wait event b
    time x                  ; X = E_B - E_A + 256 ticks
    mov isr, x
    push block
.wrap
"""


class Failed(Exception):
    pass


def regs(pico: Pico) -> dict:
    part = int(pico.ask("m", "40000000"), 16) >> 12 & 0xFFFF
    if part not in REGS:
        raise Failed(f"SYSINFO part {part:#x}: neither an RP2040 nor an RP2350")
    return REGS[part]


def check_fpga(board: Board, host: Host, pico: Pico, load: bool) -> str:
    """The bitstream rebuilt in the container if a source is newer, loaded into SRAM; the chip's
    ID read back (LED 5's heartbeat is not visible from here)."""
    said = "the FPGA as it was"
    if load:
        fs = FPGA / "build" / "tang_top.fs"
        sources = [*ROOT.glob("src/*.v"), *FPGA.glob("*.v"), *FPGA.glob("*.cst"), FPGA / "build.sh"]
        said = "bitstream up to date"
        if not fs.exists() or fs.stat().st_mtime < max(p.stat().st_mtime for p in sources):
            t = time.time()
            run = subprocess.run([str(ROOT / "scripts" / "dev.sh"), str(FPGA / "build.sh")],
                                 cwd=ROOT, capture_output=True, text=True)
            if run.returncode:
                raise Failed(f"build: {(run.stderr or run.stdout).strip().splitlines()[-1:]}")
            said = f"bitstream rebuilt in {time.time() - t:.0f} s"
        run = subprocess.run(["openFPGALoader", "-b", "tangnano20k", str(fs)],
                             capture_output=True, text=True)
        if run.returncode:
            raise Failed(f"openFPGALoader: {(run.stderr or run.stdout).strip().splitlines()[-1:]}")
        said += ", loaded"
    error = bringup.check_id(board, host)
    if error:
        raise Failed(f"{said}; {error}")
    rise, fall = host.read(0, REF_RISE)[0], host.read(0, REF_FALL)[0]
    return f"{said}; ID ok, REF_RISE {rise / 256:.1f} taps, REF_FALL {fall / 256:.1f} a half clock"


def checks_of(checks: list, host: Host, pico: Pico, *args) -> str:
    """Another script's checks, check(*args) each, their prints swallowed; the Pico's pins made
    inputs and the chip's released before each."""
    bad = []
    for check in checks:
        pico.ask("x")
        release(host)
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                error = check(*args)
            except IOError as e:
                error = str(e)
        if error:
            bad.append(f"{check.__name__[6:]}: {error}")
    if bad:
        raise Failed("; ".join(bad))
    return ", ".join(c.__name__[6:] for c in checks) + " ok"


def check_bridge(board, host, pico, load) -> str:
    return checks_of(bringup.CHECKS, host, pico, board, host)


def check_wires(board, host, pico, load) -> str:
    return checks_of([peripherals.check_wires], host, pico, host, pico)


def check_peripherals(board, host, pico, load) -> str:
    return checks_of([c for c in peripherals.CHECKS if c is not peripherals.check_wires],
                     host, pico, host, pico)


def check_loopback(board, host, pico, load) -> str:
    return checks_of(loopback.CHECKS, host, pico, host)


def widths(host: Host, pin: int, open_drain: bool = False, n: int = 8) -> list[int]:
    """Low pulses of whole clocks placed on `pin` and timed back on its own pad by channel A
    (loopback's pulse_measure): each width measured minus the width placed, in ticks."""
    release(host)
    host.load(0, assemble(PULSE_MEASURE), set_base=pin, out_base=pin, out_timed=0x10 | pin,
              tick_pins=0x10 | pin, pin_mask=1 << pin, open_drain_mask=open_drain << pin)
    host.start(0b01)
    sent = [random.Random(pin).randrange(20, 200) * 64 for _ in range(n)]   # 4-tick units
    host.push(0, sent)
    if not host.wait_rx(0, n, 3000):
        raise Failed(f"pio {pin}{' open drain' if open_drain else ''}: "
                     f"{host.rx_level(0)} of {n} pulses timed back")
    return [4 * (g - w) for g, w in zip(host.drain(0), sent)]


def check_pad_edges(board, host, pico, load) -> str:
    """Each pio pin, the Pico's pin an input: pulses the chip drives on the pad, timed back on
    the same pad, within a clock of their width."""
    worst = {pin: max(widths(host, pin), key=abs) for pin in range(8)}
    pin = max(worst, key=lambda p: abs(worst[p]))
    said = (f"pio 0-7, widths back within {abs(worst[pin])} ticks "
            f"({abs(worst[pin]) * TICK_NS:.1f} ns, pio {pin}): "
            + " ".join(f"{worst[p]:+d}" for p in range(8)))
    if abs(worst[pin]) > 256:
        raise Failed(said)
    return said


def check_pullups(board, host, pico, load) -> str:
    """SCL and SDA released by both read high; then each one's rise after the chip lets it go
    (open drain) against its rise when the chip drives it (push-pull), both timed on the pad:
    ~5 kohm and the pins' capacitance rise in tens of ns, the weak internal pull-ups alone in
    microseconds."""
    chip_reads = host.read(0, PINS_IN)[0] >> 6 & 3
    pico_reads = int(pico.ask("g", "00", "00"), 16) >> 6 & 3
    if chip_reads != 3 or pico_reads != 3:
        raise Failed(f"released, SCL/SDA read {chip_reads & 1}/{chip_reads >> 1} by the chip, "
                     f"{pico_reads & 1}/{pico_reads >> 1} by the Pico")
    r = regs(pico)
    pulls = []
    for gp in (15, 14):
        pad = int(pico.ask("m", f"{r['pads'] + 4 + 4 * gp:x}"), 16)
        pulls.append({0: "none", 4: "down", 8: "up", 12: "both"}[pad & 12])
    rise = []
    for pin in (6, 7):
        od, pp = widths(host, pin, True), widths(host, pin, False)
        rise.append((sum(od) - sum(pp)) / len(od) * TICK_NS)
    said = (f"both high when released; the rise after a release, past a driven one: "
            f"SCL {rise[0]:.0f} ns, SDA {rise[1]:.0f} ns (the Pico's own pulls: {pulls[0]}, "
            f"{pulls[1]})")
    if max(rise) > 500:
        raise Failed(said + ": only weak pull-ups, the ~5 kohm missing?")
    return said


def check_pico_edges(board, host, pico, load) -> str:
    """GP8-GP15 rise in one store to SIO's GPIO_OUT_SET and fall in one to GPIO_OUT_CLR, the
    chip's pins released: channel A on pio 0 and B on each other pio time both edges, each
    pin's skew from pio 0 in ticks (rise / fall)."""
    r = regs(pico)
    skews = []
    for q in range(1, 8):
        pico.ask("g", "ff", "00")                        # outputs, low
        oe = int(pico.ask("m", f"{r['oe']:x}"), 16)
        if oe >> 8 & 0xFF != 0xFF:
            raise Failed(f"GPIO_OE {oe:#010x} after g ff 00: the wrong SIO address?")
        host.load(0, assemble(SKEW), tick_pins=0x1000 | q << 8 | 0x10)
        host.start(0b01)
        for reg, level in ((r["set"], 0xFF), (r["clr"], 0)):
            pico.ask("m", f"{reg:x}", "ff00")
            pins = host.read(0, PINS_IN)[0] & 0xFF
            if not host.wait_rx(0, 1, 300) or pins != level:
                raise Failed(f"pio 0 and {q}, edge to {level & 1}: PINS_IN {pins:#04x}, "
                             f"{host.rx_level(0)} edges timed")
            skews.append(host.pop(0)[0] - 256)
        pico.ask("x")
        release(host)
    worst = max(skews, key=abs)
    said = (f"pio 0-7 all see the edge; skew from pio 0, worst {worst:+d} ticks "
            f"({worst * TICK_NS:+.1f} ns): "
            + " ".join(f"{skews[i]:+d}/{skews[i + 1]:+d}" for i in range(0, 14, 2)))
    if abs(worst) >= 256:                   # -256: X clamped at 0, pio q a clock or more early
        raise Failed(said)
    return said


def check_sda_hold(board, host, pico, load) -> str:
    """The Pico's I2C1 controller (machine.I2C): IC_SDA_HOLD written while it runs, and with
    IC_ENABLE = 0 as the SDK does; read back each time, then restored."""
    r = regs(pico)
    enable, hold = r["i2c"] + 0x6C, r["i2c"] + 0x7C

    def m(addr: int, *value: int) -> int:
        return int(pico.ask("m", f"{addr:x}", *(f"{v:x}" for v in value)), 16)

    pico.ask("c", 100000)
    old, on = m(hold), m(enable)
    want = old & ~0xFFFF | (old + 10) & 0xFFFF
    running = m(hold, want)
    m(enable, 0)
    stopped = m(hold, want)
    m(hold, old)
    m(enable, on)
    said = (f"IC_SDA_HOLD {old:#010x}, {want:#010x} written: read {running:#010x} running, "
            f"{stopped:#010x} disabled")
    if stopped != want:
        raise Failed(said)
    return said


CHECKS = [check_fpga, check_bridge, check_wires, check_peripherals, check_loopback,
          check_pullups, check_pad_edges, check_pico_edges, check_sda_hold]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("checks", nargs="*", help="names of checks to run (default: all)")
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="the bridge's SCLK")
    ap.add_argument("--no-load", action="store_true", help="leave the FPGA as it is")
    args = ap.parse_args()
    names = {c.__name__[6:]: c for c in CHECKS}
    unknown = set(args.checks) - set(names)
    if unknown:
        ap.error(f"unknown checks {sorted(unknown)}: {', '.join(names)}")
    board = Board(Serial(args.port), args.hz)
    host, pico = Host(board), Pico(board)
    print(f"the Pico: MicroPython {pico.ask('pv')}")
    failed = 0
    for name, check in names.items():
        if args.checks and name not in args.checks:
            continue
        try:
            pico.ask("x")
            if check is not check_fpga:
                release(host)
            said, error = check(board, host, pico, not args.no_load), False
        except (Failed, IOError, OSError, subprocess.SubprocessError) as e:
            said, error = str(e), True
        finally:
            pico.ask("x")
            with contextlib.suppress(IOError, OSError):
                release(host)
        print(f"{'FAIL' if error else 'ok':4}  {name:11} {said}", flush=True)
        failed += error
        if error and check is check_fpga:
            break                                          # nothing else can work
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
