#!/usr/bin/env python3
"""ethernet_link.py - A PC's Ethernet port brings a 10BASE-T link up on the board's link pulses:
SM 0 runs programs/ethernet/eth_tx.asm unchanged but for the clock, the pins and the pulse
interval, and while no frame is loaded it sends a normal link pulse (NLP, 100 ns) every
16 ms. The PC's own PHY is the judge: its port reports carrier, 10 Mbit/s.

    python3 board/ethernet_link.py                   # the Pico on /dev/ttyACM0; Ctrl-C to stop
    python3 board/ethernet_link.py --port /dev/ttyACM1 --iface enp5s0

Wiring: a cut Ethernet cable, its plug in a free Ethernet port of the PC. One pair (green and
white-green, or orange and white-orange: the PC's receive pair, or either with auto MDI-X) goes
to pio 6 (Tang Nano pin 42, TD+) and pio 7 (pin 48, TD-), each through about 50 ohm. No ground:
the PC's port is transformer coupled. Idle, both pins are low, so no current flows.

At 27 MHz a 100 ns pulse is 2.7 clocks, and the FPGA build places no output edge between clocks
(fpga/tang_nano_20k/README.md: tick_out is a pass-through): the pulse is 2 or 3 clocks long, which
the PC accepts. Frames are out of reach at
27 MHz (a 10 Mbit/s bit is 2.7 clocks, under the PAU's 4); the chip's 50 MHz is in the tests.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test" / "shared"))
from asm import assemble                                 # noqa: E402  (board put it on the path)
from host import Host                                    # noqa: E402
from loopback import release                             # noqa: E402

# 24 x 0xFFFF units of 128 ticks is 15.7 ms at 50 MHz; at 27 MHz 13 of them are 15.8 ms
LOOPS_27MHZ = 12


def program(base: int, clock_mhz: float = 27.0, loops: int = LOOPS_27MHZ):
    """eth_tx.asm with TD+ on pio `base`, TD- on base + 1, at `clock_mhz`."""
    src = (ROOT / "programs" / "ethernet" / "eth_tx.asm").read_text()
    src = src.replace(".program eth_tx\n", f".program eth_tx\n.clock {clock_mhz:g}MHz\n", 1)
    for a, b in ((".out_pins 0 ", f".out_pins {base} "), (".set_pins 0 2", f".set_pins {base} 2"),
                 (".timed_out 0, 1", f".timed_out {base}, {base + 1}"),
                 ("    set x, 23\n", f"    set x, {loops}\n")):
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    return assemble(src)


def ports() -> dict[str, str]:
    """Wired Ethernet ports with no carrier now: the ones a test cable can go into."""
    out = {}
    for p in sorted(Path("/sys/class/net").iterdir()):
        if (p / "device").exists() and not (p / "wireless").exists() and p.name != "lo":
            try:
                out[p.name] = (p / "carrier").read_text().strip()
            except OSError:
                out[p.name] = "0"                        # down: no carrier to read
    return {k: v for k, v in out.items() if v != "1"}


def carrier(iface: str) -> bool:
    try:
        return (Path("/sys/class/net") / iface / "carrier").read_text().strip() == "1"
    except OSError:
        return False


def speed(iface: str) -> str:
    out = subprocess.run(["ethtool", iface], capture_output=True, text=True).stdout
    keep = [l.strip() for l in out.splitlines() if l.strip().startswith(("Speed", "Duplex", "Link detected"))]
    return ", ".join(keep)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--base", type=int, default=6, help="the pio of TD+ (TD- next)")
    ap.add_argument("--iface", action="append", help="the PC's port(s) to watch (default: every wired one without carrier now)")
    args = ap.parse_args()
    watch = args.iface or list(ports())
    host = Host(Board(Serial(args.port), args.hz))
    release(host)
    host.load(0, program(args.base))
    host.start(1)
    print(f"eth_tx.asm on SM 0: TD+ pio {args.base}, TD- pio {args.base + 1}, a link pulse every 15.8 ms;"
          f" watching {', '.join(watch)}", flush=True)
    up: dict[str, bool] = {i: carrier(i) for i in watch}
    t0 = time.time()
    try:
        while True:
            time.sleep(0.2)
            for i in watch:
                now = carrier(i)
                if now != up[i]:
                    up[i] = now
                    print(f"{time.time() - t0:7.1f} s  {i}: {'link up: ' + speed(i) if now else 'link down'}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        release(host)
    return 0


if __name__ == "__main__":
    sys.exit(main())
