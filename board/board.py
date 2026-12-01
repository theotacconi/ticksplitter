"""board.py - The chip on a board, driven from the PC through the Pico bridge (pico/main.py).

Board has the SPI method of the model's Chip, so the reference driver runs on it unchanged:

    board = Board(Serial("/dev/ttyACM0"))
    host = Host(board)
    host.load(0, assemble(source))

Serial is the Pico's USB port (Linux and macOS, standard library only). Model is the same
bridge over the Python model of the chip, with the board's pads and maybe recordings played
on its pins, for running the bring-up checks and listen.py without hardware.
"""

from __future__ import annotations

import os
import select
import sys
import termios
import tty
from pathlib import Path
from typing import Callable, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "sim" / "model"))
sys.path.insert(0, str(HERE.parent / "sim" / "learn"))
sys.path.insert(0, str(HERE / "pico"))
from chip import TT_PADS, Chip                           # noqa: E402
from learn import Capture                                # noqa: E402
import main as bridge                                    # noqa: E402


class Serial:
    """A USB serial port in raw mode: one line out, one line back."""

    def __init__(self, port: str, timeout: float = 2.0) -> None:
        self.fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(self.fd)
        termios.tcflush(self.fd, termios.TCIOFLUSH)
        self.timeout, self.buf = timeout, b""

    def ask(self, line: str) -> str:
        os.write(self.fd, line.encode() + b"\n")
        while b"\n" not in self.buf:
            if not select.select([self.fd], [], [], self.timeout)[0]:
                raise TimeoutError(f"no answer to {line[:40]!r}: is pico/main.py on the Pico?")
            self.buf += os.read(self.fd, 4096)
        answer, _, self.buf = self.buf.partition(b"\n")
        return answer.decode(errors="replace").strip()

    def close(self) -> None:
        os.close(self.fd)


class Pads(Chip):
    """The model chip on the board (1 SM, as taped out): a bidirectional pin it drives reads its
    own value back (including sub-clock timed-output edges), an undriven one the recording played
    on it, else its pull-up (tang_top.v, the cst file); an input-only pin (11-15) the recording,
    else 0. The recordings start at clock `t0`, once
    it is set; until then they hold their first level."""

    def __init__(self, play: dict[int, Capture] | None = None) -> None:
        super().__init__(n_sm=1)
        self.play = play or {}
        self.played = sum(1 << k for k in self.play)
        self.t0: int | None = None
        self._pending_in: list[tuple[int, int, int]] = []
        self._last_in: int | None = None

    def _pad_in(self, out: int, oe: int, ext: int) -> int:
        bidir = TT_PADS[2]                                # pins 11-15 read ui_in alone
        return (out & oe | ~oe & (bidir & ~self.played | ext)) & bidir | ext & ~bidir

    def _run_clock(self) -> None:
        out, oe = self.pins
        t = -1 if self.t0 is None else self.cycle - self.t0
        ext = sum(c.level_at(t) << k for k, c in self.play.items())
        in_0 = self._pad_in(out, oe, ext)
        edges = list(self._pending_in)
        self._pending_in.clear()
        if self._last_in is not None:
            diff = in_0 ^ self._last_in
            for pin in range(16):
                if diff >> pin & 1:
                    edges.append((self.now, pin, in_0 >> pin & 1))
        self.pin_in = in_0
        self.edges_in = edges
        prev = in_0
        sub: dict[int, list[tuple[int, int, int]]] = {}
        for inst, pin, val, p_oe in self.edges_out:
            d = (inst - self.now) % 0x100000000
            if 0 < d < 256:
                sub.setdefault(inst, []).append((pin, val, p_oe))
        for inst in sorted(sub):
            for pin, val, p_oe in sub[inst]:
                mask = 1 << pin
                out = (out & ~mask) | (val << pin)
                oe = (oe & ~mask) | (p_oe << pin)
            in_i = self._pad_in(out, oe, ext)
            diff = in_i ^ prev
            for pin in range(16):
                if diff >> pin & 1:
                    self._pending_in.append((inst, pin, in_i >> pin & 1))
            prev = in_i
        self._last_in = prev
        super()._run_clock()


class Model:
    """The bridge's firmware over the model chip, in place of Serial; `play`: recordings
    (times in clocks) on pins, from `chip.t0`."""

    def __init__(self, play: dict[int, Capture] | None = None) -> None:
        self.chip = Pads(play)

    def xfer(self, out: bytes) -> bytes:
        words = [out[i] << 8 | out[i + 1] for i in range(0, len(out), 2)]
        miso = self.chip.spi(words[0], words[1:])
        return bytes(b for w in miso for b in (w >> 8, w & 0xFF))

    def ask(self, line: str) -> str:
        return bridge.reply(line, self.xfer, lambda: self.chip.host_irq, lambda hz: None)


class Board:
    """The chip behind the bridge, with Chip's SPI method for Host."""

    def __init__(self, port: Serial | Model, hz: int = 1_000_000) -> None:
        self.port = port
        self.ask("?", lambda a: a == "ticksplitter-bridge 1", "not the Ticksplitter bridge")
        self.ask(f"f {hz}")

    def ask(self, line: str, ok: Callable[[str], bool] = lambda a: True,
            what: str = "") -> str:
        answer = self.port.ask(line)
        if answer.startswith("e ") or not ok(answer):         # an error: "e <reason>"
            raise IOError(f"bridge: {line[:40]!r} -> {answer[:60]!r} {what}".rstrip())
        return answer

    def spi(self, hdr: int, words: Sequence[int] = ()) -> list[int]:
        """One SPI transaction: the MISO words, the header's first (Chip.spi)."""
        line = " ".join(f"{w & 0xFFFF:04x}" for w in (hdr, *words))
        miso = [int(w, 16) for w in self.ask(line).split()]
        if len(miso) != 1 + len(words):
            raise IOError(f"bridge: {len(miso)} MISO words for {1 + len(words)}")
        return miso

    @property
    def host_irq(self) -> int:
        return int(self.ask("i", lambda a: a in ("0", "1")))
