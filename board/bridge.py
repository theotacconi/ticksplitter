#!/usr/bin/env python3
"""bridge.py - programs/bridge on the board: two protocols at once on one SM, with the bench's
wiring (README.md, Against the Pico's own peripherals) and a logic analyzer, D0-D7 on pio 0-7.

- spi_uart: the Pico's SPI1 controller (GP10 SCK, GP11 MOSI, GP13 CS_N) into pio 0, 1, 2, one
  byte a transfer; the chip's UART on pio 4 into the Pico's UART1 RX (GP9). Judges: the Pico's
  UART and the chip's RX FIFO.
- uart_spi: the Pico's UART1 TX (GP8) into pio 5, 64 bytes back to back; the chip's SPI master on
  pio 0, 1, 2 (SCK 1 MHz). Judges: sigrok's SPI decoder on the analyzer's recording and the
  chip's RX FIFO.

    python3 board/bridge.py                 # both; the Pico on /dev/ttyACM0
    python3 board/bridge.py spi_uart

Prints one line a trial; writes nothing (the recording goes to a temporary directory).
"""
from __future__ import annotations

import argparse
import random
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from board import Board, Serial

ROOT = Path(__file__).resolve().parents[1]
from asm import assemble                                 # noqa: E402  (board put it on the path)
from chip import CTRL                                    # noqa: E402
from host import Host                                    # noqa: E402
from loopback import release                             # noqa: E402
from peripherals import CLK, Pico                        # noqa: E402

PROGRAMS = ROOT / "programs" / "bridge"


def spi_uart(host: Host, pico: Pico) -> list[bool]:
    prog = assemble((PROGRAMS / "spi_uart.asm").read_text())
    out = []
    for hz in (250_000, 500_000, 900_000):
        for baud in (115200, 1_000_000, 3_000_000):
            data = random.Random(hz + baud).choices(range(256), k=64)
            pico.ask("x")
            pico.ask("u", baud)
            pico.ask("ur")
            release(host)
            host.load(0, prog, pau_half=round(CLK / baud * 128))
            host.start(0b01)
            real = int(pico.ask("s", hz))
            for d in data:
                pico.ask("sx", f"{d:02x}")
            time.sleep(0.05)
            got, fifo = pico.bytes("ur"), [w & 0xFF for w in host.drain(0)]
            ok = got == data and fifo == data
            print(f"{'ok' if ok else 'FAIL':4}  spi_uart  SCK {real / 1e3:5.0f} kHz -> UART {baud / 1e6:5.3f} Mbaud:"
                  f" UART {len(got)}/64, FIFO {len(fifo)}/64" + ("" if ok else f" ({sum(a == b for a, b in zip(got, data))} equal)"),
                  flush=True)
            out.append(ok)
    return out


def uart_spi(host: Host, pico: Pico) -> list[bool]:
    src = (PROGRAMS / "uart_spi.asm").read_text()
    for a, b in ((".in_pins 3\n", ".in_pins 5\n"), (".tick_a 3\n", ".tick_a 5\n")):
        assert src.count(a) == 1, a
        src = src.replace(a, b)
    prog = assemble(src)
    half = round(CLK / 1e6 / 2 * 256)                    # SCK 1 MHz: the analyzer samples at 24 MHz
    out = []
    for baud in (115200, 500_000, 1_000_000):
        data = random.Random(baud).choices(range(256), k=64)
        pico.ask("x")
        pico.ask("u", baud)
        release(host)
        host.load(0, prog, y=half, pau_half=round(CLK / baud * 128))
        host.start(0b01)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "uart_spi.sr"
            rec = subprocess.Popen(["sigrok-cli", "-d", "fx2lafw", "--config", "samplerate=24m",
                                    "--time", "1500", "-o", str(path)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(0.7)
            pico.ask("ut", bytes(data).hex())
            rec.wait()
            fifo = [w >> 8 for w in host.drain(0)]
            dec = subprocess.run(["sigrok-cli", "-i", str(path), "-P",
                                  "spi:clk=D0:mosi=D1:cs=D2:cpol=0:cpha=0", "-A", "spi=mosi-data"],
                                 capture_output=True, text=True).stdout.split()
            spi = [int(w, 16) for w in dec if len(w) == 2]
        ok = spi == data and fifo == data
        print(f"{'ok' if ok else 'FAIL':4}  uart_spi  UART {baud / 1e6:5.3f} Mbaud -> SPI 1 MHz: "
              f"sigrok {len(spi)}/64, FIFO {len(fifo)}/64" + ("" if ok else f" ({sum(a == b for a, b in zip(spi, data))} equal)"),
              flush=True)
        out.append(ok)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("which", nargs="*", default=["spi_uart", "uart_spi"])
    ap.add_argument("--port", default="/dev/ttyACM0")
    args = ap.parse_args()
    board = Board(Serial(args.port))
    host, pico = Host(board), Pico(board)
    results = []
    for name in args.which:
        results += {"spi_uart": spi_uart, "uart_spi": uart_spi}[name](host, pico)
    release(host)
    pico.ask("x")
    print(f"{sum(results)} / {len(results)} ok")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
