#!/usr/bin/env python3
"""usb_device.py - The board as a low-speed USB device that the PC enumerates: SM 0 runs
programs/usb/usb_dev.asm (every packet, CRC16, ACK, NAK, within the 7.5 bit times USB allows),
this script answers the requests through the Pico (programs/usb/usb_function.py), and the PC's
own USB stack is the judge: `lsusb -d 1209:0001` lists "Ticksplitter".

    python3 board/usb_device.py               # the Pico on /dev/ttyACM0; Ctrl-C to stop
    python3 board/usb_device.py --echo        # once enumerated, a vendor write and read back
                                              # from this PC through the chip (pyusb, and
                                              # access to the device: root or a udev rule)

Wiring (fpga/tang_nano_20k/WIRING.md, "6. A USB device"): a USB cable to the PC, its D-
(white) to pio 6 (Tang Nano pin 42), D+ (green) to pio 7 (pin 48), each through about 50 ohm;
1.5 kohm from D- to a Tang Nano 3V3 pin; 10 kohm from D+ to GND (against the FPGA pin's own pull-up); the
cable's GND to GND; its 5 V not connected. Start the script, then plug the cable into the PC:
the pull-up on D- tells the PC a low-speed device arrived. (The program also drives CONNECT,
the pin after D+: with --base 3 a 1.5 kohm from pio 5 to D- connects and disconnects by itself;
with pio 6 and 7 it falls on pin 8, which has no pad.) A port of the PC itself, not a hub with
other low-speed devices: the device answers every address.
"""

from __future__ import annotations

import argparse
import sys
import threading
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test" / "shared"))
sys.path.insert(0, str(ROOT / "programs" / "usb"))
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import IRQ                                      # noqa: E402
from host import Host                                    # noqa: E402
from usb_function import UsbFunction                     # noqa: E402
from loopback import release                             # noqa: E402

HALF, BIT = 2304, 4608          # 1.5 Mbit/s at the Tang Nano's 27 MHz: 18 clocks a bit, exact
NAMES = {(0x80, 6): "GET_DESCRIPTOR", (0x00, 5): "SET_ADDRESS", (0x00, 9): "SET_CONFIGURATION",
         (0x80, 8): "GET_CONFIGURATION", (0x80, 0): "GET_STATUS", (0x40, 1): "vendor write",
         (0xC0, 2): "vendor read"}
KINDS = {1: "device", 2: "configuration", 3: "string", 6: "qualifier", 15: "BOS"}


def program(base: int):
    """usb_dev.asm with D- on pio `base`, D+ on base + 1, CONNECT on base + 2."""
    src = (ROOT / "programs" / "usb" / "usb_dev.asm").read_text()
    for a, b in ((".in_pins 0", f".in_pins {base}"), (".out_pins 0", f".out_pins {base}"),
                 (".set_pins 0 3", f".set_pins {base} 3"), (".tick_a 0", f".tick_a {base}"),
                 (".timed_out 0, 1", f".timed_out {base}, {base + 1}")):
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    return assemble(src)


def describe(r) -> str:
    req_type, req, value, index, length = r
    name = NAMES.get((req_type, req), f"request {req_type:#04x}/{req}")
    if name == "GET_DESCRIPTOR":
        name += f" {KINDS.get(value >> 8, value >> 8)}" + (f" {value & 0xFF}" if value >> 8 == 3 else "")
    elif name in ("SET_ADDRESS", "SET_CONFIGURATION"):
        name += f" {value}"
    return f"{name}, {length} bytes" if length else name


def serve(host: Host, fn: UsbFunction, stop: threading.Event) -> None:
    shown = 0
    while not stop.is_set():
        for w in host.drain(0):
            fn.feed(w)
        while shown < len(fn.requests):
            print(f"  {describe(fn.requests[shown])}", flush=True)
            shown += 1
        if fn.ready() and not host.flags(0) & 1:
            host.push(0, fn.next_words())
            host.write(0, IRQ, 1 << 8)                      # the packet is in: IRQ 0


def echo() -> str:
    import usb.core                                      # pyusb
    for _ in range(100):
        dev = usb.core.find(idVendor=0x1209, idProduct=0x0001)
        if dev is not None:
            break
        time.sleep(0.1)
    else:
        return "not enumerated"
    msg = b"time is data"
    dev.ctrl_transfer(0x40, 1, 0, 0, msg)
    back = bytes(dev.ctrl_transfer(0xC0, 2, 0, 0, len(msg)))
    return f"wrote {msg!r}, read back {back!r}: {'ok' if back == msg else 'DIFFERENT'}"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--base", type=int, default=6, help="the pio of D- (D+ next, then CONNECT)")
    ap.add_argument("--echo", action="store_true", help="a vendor write and read back (pyusb)")
    args = ap.parse_args()
    host = Host(Board(Serial(args.port), args.hz))
    release(host)
    host.load(0, program(args.base), pau_half=HALF, x=BIT)
    fn, stop = UsbFunction(), threading.Event()
    print(f"usb_dev.asm on SM 0: D- pio {args.base}, D+ pio {args.base + 1}; plug the cable into the PC")
    host.start(1)
    worker = threading.Thread(target=serve, args=(host, fn, stop), daemon=True)
    worker.start()
    said = False
    try:
        while True:
            time.sleep(0.5)
            if fn.configuration and not said:
                said = True
                print(f"configured at address {fn.address}: lsusb -d 1209:0001 -v", flush=True)
                if args.echo:
                    print(echo(), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        worker.join(1)
        release(host)                                        # CONNECT released: unplugged
    return 0


if __name__ == "__main__":
    sys.exit(main())
