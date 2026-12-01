#!/usr/bin/env python3
"""show.py - The demos live, for a screen recording: a page with the webcam's view of the board
beside each demo's numbers and plots, drawn as the chip measures.

    python3 board/show.py                    # then open http://localhost:8000 in Chrome
    python3 board/show.py --cable-m 3.89     # the cable's length: its speed, as a fraction of c

The page (board/show.html) picks the demo; this runs it on the board and sends what it measures:

- cable: the cable's delay (board/cable.py, its zero kept in .scratch/) and the reference line's
  taps a clock, a thermometer: warm the board and the taps fall while the delay holds.
- latency: the Pico's answer to an edge (board/latency.py), a histogram, at a PIO clock and with
  or without its input synchronizer.
- margin: the bauds the Pico's UART reads (board/margin.py), swept once.
- remote: the IR receiver's keys (programs/nec/nec_rx.asm on pio 1) drive the WS2812 ring
  (programs/ws2812/ws2812.asm on pio 0). The chip has one state machine: it listens, and after
  each key the host swaps in the ring's program, then the receiver again, some 70 ms away from
  the remote (the LEDs take 0.36 ms of it; the rest is loading the programs over SPI).
- usb: the board as a low-speed USB device (board/usb_device.py, programs/usb/usb_dev.asm on
  pio 6 and 7): plug its cable into the PC, and the page shows each control request as the chip
  receives it, the PC kernel's own lines about the device, and what `lsusb` then reports.
- ethernet: 10BASE-T link pulses (board/ethernet_link.py, programs/ethernet/eth_tx.asm on pio 6
  and 7) into a PC's Ethernet port, on for 12 s and off for 8 s, over and over: the page shows
  the pulses beside the link the PC's port reports, and the kernel's lines.

Only one demo holds the board at a time; between demos the Pico's pins are inputs again.
Nothing is written.
"""

from __future__ import annotations

import argparse
import colorsys
import json
import queue
import random
import re
import statistics
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cable
import ethernet_link
import latency
import margin
import usb_device
from baud import divided
from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402

PAGE = Path(__file__).resolve().parent / "show.html"
LEDS, BRIGHT = 12, 40                                    # the ring, dim: under 0.2 A
NEC_KEYS = {0x45: "1", 0x46: "2", 0x47: "3", 0x44: "4", 0x40: "5", 0x43: "6", 0x07: "7",
            0x15: "8", 0x09: "9", 0x19: "0", 0x16: "*", 0x0D: "#", 0x18: "up", 0x52: "down",
            0x08: "left", 0x5A: "right", 0x1C: "OK"}     # the 17-key remote of IR receiver kits


def run_cable(args, stop, send):
    rig = cable.Rig(args.port, args.hz, args.clock_hz)
    try:
        zero = json.loads(cable.ZERO.read_text()) if cable.ZERO.exists() else None
        if zero is None:
            send({"error": "no zero: run `cable.py zero` with B wired like A first"})
            return
        t0 = time.time()
        while not stop.is_set():
            skews, ref = rig.sample(2), rig.refs()
            cal = [statistics.mean(skews[lv]) - zero[k] for lv, k in ((1, "rise"), (0, "fall"))]
            ns = statistics.mean(cal) * rig.tick_ps / 1000
            send({"t": time.time() - t0, "delay_ns": ns, "taps": ref[1] + ref[0],
                  "speed_c": args.cable_m / ns / 0.299792458 if args.cable_m else None})
    finally:
        rig.ask("x")
        rig.port.close()


def run_latency(args, stop, send, mhz=150.0, bypass=False):
    rig = latency.Rig(args.port, args.hz)
    ns = 1e9 / (args.clock_hz * 256)
    try:
        while not stop.is_set():
            got, sys_hz = rig.answers(int(mhz * 1e6), bypass, 1)
            send({"mhz": mhz, "bypass": bypass, "cycle_ns": 1e3 / mhz,
                  "answers_ns": [round(t * ns, 3) for t in got]})
    finally:
        rig.ask("x")
        rig.port.close()


def run_margin(args, stop, send, baud=921_600, span=7.0, step=0.25):
    rig = margin.Rig(args.port, args.hz, args.clock_hz)
    rnd = random.Random(1)
    data = bytes([0x00, 0xFF] * 8 + [rnd.randrange(256) for _ in range(240)])
    real = divided(baud, int(args.peri_hz))
    try:
        rig.ask("u", baud)
        n, good = round(span / step), []
        send({"baud": baud, "real": real, "span": span, "step": step, "bytes": len(data)})
        for k in range(-n, n + 1):
            if stop.is_set():
                return
            off = k * step
            bad = rig.errors(baud * (1 + off / 100), data)
            good += [off] * (bad == 0)
            send({"off": off, "bad": bad})
        if good:
            lo, hi = ((1 + x / 100) * baud / real - 1 for x in (min(good), max(good)))
            send({"done": True, "lo": lo * 100, "hi": hi * 100, "late_bit": -9.5 * (lo + hi) / 2})
    finally:
        rig.ask("x")
        rig.port.close()


class Ring:
    """The WS2812 ring: a colour, a count of LEDs lit, a turn; `light` sends its 16-bit words."""

    def __init__(self, light) -> None:
        self.light, self.hue, self.count, self.turn, self.level = light, 0.0, LEDS, 0, 1.0

    def colours(self) -> list[tuple[int, int, int]]:
        on = colorsys.hsv_to_rgb(self.hue % 1, 1, 1)
        lit = {(self.turn + i) % LEDS for i in range(self.count)}
        return [tuple(round(c * BRIGHT * self.level) for c in on) if i in lit else (0, 0, 0)
                for i in range(LEDS)]

    def show(self) -> list[tuple[int, int, int]]:
        rgb = self.colours()
        bits = "".join(f"{g:08b}{r:08b}{b:08b}" for r, g, b in rgb)
        bits += "0" * (-len(bits) % 16)
        self.light([int(bits[i:i + 16], 2) for i in range(0, len(bits), 16)])
        return rgb

    def key(self, name: str) -> None:
        if name.isdigit():
            self.count = int(name) or LEDS
        elif name in ("left", "right"):
            self.turn += 1 if name == "right" else -1
        elif name in ("up", "down"):
            self.level = min(1.0, max(0.2, self.level + (0.2 if name == "up" else -0.2)))
        elif name in ("*", "#", "OK"):
            self.hue += {"*": -1, "#": 1, "OK": 3}[name] / 12
        else:
            self.hue += 5 / 12


def run_remote(args, stop, send):
    board = Board(Serial(args.port), args.hz)
    host = Host(board)
    mhz = f".clock {args.clock_hz / 1e6:g}MHz"
    nec = (ROOT / "programs/nec/nec_rx.asm").read_text()
    for a, b in ((".clock 50MHz", mhz), (".in_pins 0\n", ".in_pins 1\n"),
                 (".tick_a 0\n", ".tick_a 1\n")):              # the receiver on pio 1
        nec = nec.replace(a, b)
    ws = (ROOT / "programs/ws2812/ws2812.asm").read_text().replace(".unit 2", mhz + "\n.unit 2")
    nec, ws = assemble(nec), assemble(ws)

    def run(program):
        host.write(0, CTRL, 0x10)                               # stop, reset: FIFOs emptied
        host.load(0, program)
        host.start(0b01)

    def light(words):                                           # the ring's program, a moment
        run(ws)
        host.push(0, words)
        while host.tx_level(0):
            pass
        time.sleep(0.001)                                       # the last word out, the latch
        run(nec)

    ring = Ring(light)
    try:
        board.port.ask("x")
        send({"ring": ring.show()})
        words = []
        while not stop.is_set():
            time.sleep(0.03)
            words += host.drain(0)
            while len(words) >= 2:
                (a, c), words = words[:2], words[2:]
                ok = (a ^ a >> 8) & 0xFF == 0xFF and (c ^ c >> 8) & 0xFF == 0xFF
                name = NEC_KEYS.get(c & 0xFF, f"0x{c & 0xFF:02x}")
                ring.key(name)
                send({"key": name, "address": a & 0xFF, "command": c & 0xFF, "ok": ok,
                      "ring": ring.show()})
            if host.flags(0) & 1:
                host.clear_flags(0)
                send({"repeat": True})
    finally:
        ring.count = 0
        ring.show()
        time.sleep(0.01)
        board.port.ask("x")
        board.port.close()


def run_usb(args, stop, send):
    board = Board(Serial(args.port), args.hz)
    host = Host(board)
    board.port.ask("x")                                  # the Pico's pins: inputs
    usb_device.release(host)
    host.load(0, usb_device.program(6), pau_half=usb_device.HALF, x=usb_device.BIT)
    kernel = subprocess.Popen(["journalctl", "-k", "-f", "-n", "0", "-o", "cat"],
                              stdout=subprocess.PIPE, text=True)

    def kernel_lines():                                  # the PC's side: its own USB stack
        for line in kernel.stdout:
            line = line.strip()
            if re.match(r"usb \d+-[\d.]+: |usb \d+-port\d+: |usb usb\d+-port\d+: ", line):
                send({"kernel": line})
            if "Manufacturer: Ticksplitter" in line:
                threading.Thread(target=lsusb, daemon=True).start()

    def lsusb():
        time.sleep(0.3)
        out = subprocess.run(["lsusb", "-d", "1209:0001", "-v"], capture_output=True, text=True).stdout
        field = lambda k: (re.search(rf"^\s*{k}\s+\S+\s+(.*)$", out, re.M) or [None, ""])[1].strip()
        speed = re.search(r"Negotiated speed: (.*)", out)
        send({"lsusb": next((l for l in out.splitlines() if l.strip()), ""), "manufacturer": field("iManufacturer"),
              "product": field("iProduct"), "speed": speed[1] if speed else ""})

    threading.Thread(target=kernel_lines, daemon=True).start()
    fn, shown = usb_device.UsbFunction(), 0
    host.start(1)
    try:
        while not stop.is_set():
            for w in host.drain(0):
                fn.feed(w)
            while shown < len(fn.requests):
                send({"request": usb_device.describe(fn.requests[shown]), "n": shown + 1})
                shown += 1
            if fn.ready() and not host.flags(0) & 1:
                host.push(0, fn.next_words())
                host.write(0, usb_device.IRQ, 1 << 8)
    finally:
        kernel.terminate()
        usb_device.release(host)
        board.port.close()


ETH_PORTS: list[str] = []                               # the PC's free wired ports, at start


def run_ethernet(args, stop, send, on_s=12.0, off_s=8.0):
    board = Board(Serial(args.port), args.hz)
    host = Host(board)
    board.port.ask("x")                                  # the Pico's pins: inputs
    usb_device.release(host)
    watch = ETH_PORTS
    prog = ethernet_link.program(6)
    kernel = subprocess.Popen(["journalctl", "-k", "-f", "-n", "0", "-o", "cat"],
                              stdout=subprocess.PIPE, text=True)

    def kernel_lines():
        for line in kernel.stdout:
            if any(f" {i}: " in line for i in watch):
                send({"kernel": line.strip()})

    threading.Thread(target=kernel_lines, daemon=True).start()
    up = {i: ethernet_link.carrier(i) for i in watch}
    send({"ports": watch, "link": any(up.values())})
    t0, pulses = time.time(), None
    try:
        while not stop.is_set():
            on = (time.time() - t0) % (on_s + off_s) < on_s
            if on != pulses:
                pulses = on
                if on:
                    host.load(0, prog)
                    host.start(1)
                else:
                    usb_device.release(host)
                send({"pulses": on})
            for i in watch:
                now = ethernet_link.carrier(i)
                if now != up[i]:
                    up[i] = now
                    speed = ethernet_link.speed(i) if now else ""
                    send({"link": now, "iface": i, "speed": speed,       # what the port reports, as read
                          "kernel": f"{i}: carrier {int(now)}" + (f" · {speed}" if speed else "")})
            time.sleep(0.05)
    finally:
        kernel.terminate()
        usb_device.release(host)
        board.port.close()


DEMOS = {"cable": run_cable, "latency": run_latency, "margin": run_margin, "remote": run_remote, "usb": run_usb, "ethernet": run_ethernet}


class Show:
    """One demo at a time on the board; its messages to every open page."""

    def __init__(self, args) -> None:
        self.args, self.pages, self.lock = args, [], threading.Lock()
        self.stop, self.thread, self.name = threading.Event(), None, None

    def send(self, msg: dict) -> None:
        msg = {"demo": self.name, **msg}
        with self.lock:
            for q in self.pages:
                q.put(msg)

    def switch(self, name: str | None, **opts) -> None:
        if self.thread:
            self.stop.set()
            self.thread.join()
        self.stop, self.thread, self.name = threading.Event(), None, name
        if name:
            self.thread = threading.Thread(target=self.run, args=(DEMOS[name], opts), daemon=True)
            self.thread.start()
        self.send({"started": True, "options": opts})

    def run(self, demo, opts) -> None:
        try:
            demo(self.args, self.stop, self.send, **opts)
        except Exception as e:                           # the page says what went wrong
            self.send({"error": f"{type(e).__name__}: {e}"})


def handler(show: Show):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/":
                body = PAGE.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif url.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                q = queue.Queue()
                with show.lock:
                    show.pages.append(q)
                try:
                    while True:
                        try:
                            msg = q.get(timeout=10)
                            self.wfile.write(f"data: {json.dumps(msg)}\n\n".encode())
                        except queue.Empty:
                            self.wfile.write(b": still here\n\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    with show.lock:
                        show.pages.remove(q)
            else:
                self.send_error(404)

        def do_POST(self):
            url = urlparse(self.path)
            name = url.path.strip("/").split("/")[-1]
            if name not in DEMOS and name != "stop":
                self.send_error(404)
                return
            q = parse_qs(url.query)
            opts = {}
            if "mhz" in q:
                opts["mhz"] = float(q["mhz"][0])
            if "bypass" in q:
                opts["bypass"] = q["bypass"][0] == "1"
            show.switch(None if name == "stop" else name, **opts)
            self.send_response(204)
            self.end_headers()

    return Handler


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", default="/dev/ttyACM0")
    ap.add_argument("--hz", type=int, default=1_000_000, help="SCLK (at most clk / 6)")
    ap.add_argument("--clock-hz", type=float, default=27e6, help="the chip's clock")
    ap.add_argument("--peri-hz", type=float, default=48e6, help="the Pico's UART clock")
    ap.add_argument("--cable-m", type=float, help="the cable's length in metres")
    ap.add_argument("--http", type=int, default=8000, help="the page's port")
    ap.add_argument("--eth-iface", action="append", help="the PC's port(s) the ethernet demo watches"
                    " (default: every wired one without carrier at start)")
    args = ap.parse_args()
    ETH_PORTS[:] = args.eth_iface or list(ethernet_link.ports())
    show = Show(args)
    server = ThreadingHTTPServer(("127.0.0.1", args.http), handler(show))
    server.daemon_threads = True                         # open pages do not hold Ctrl-C
    print(f"open http://localhost:{args.http} (Ctrl-C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        show.switch(None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
