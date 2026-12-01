"""Tests for the RP2350 MicroPython driver (ticksplitter.py) and image builder (image.py)."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (HERE, ROOT / "sim" / "model"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import image                                             # noqa: E402
spec = importlib.util.spec_from_file_location("selftest_pins", HERE / "selftest_pins.py")
sys.modules[spec.name] = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sys.modules[spec.name])
import ticksplitter                                      # noqa: E402
from asm import assemble                                 # noqa: E402
from chip import CTRL, Chip as ModelChip                 # noqa: E402
from host import Host                                    # noqa: E402

PROGRAMS = (
    ("skew", ROOT / "programs" / "skew" / "skew.asm"),
    ("edges", ROOT / "programs" / "logic" / "edges.asm"),
    ("uart_tx", ROOT / "programs" / "uart" / "uart_tx.asm"),
)

FILL_RX_ASM = """
.x 75
loop:
    in x, 16 auto
    jmp x--, loop
halt:
    jmp halt
"""


def _words_to_bytes(words: Sequence[int]) -> bytes:
    return bytes(b for w in words for b in (w >> 8 & 0xFF, w & 0xFF))


class _FakeCS:
    """Fake CS_N pin that brackets SPI transactions on a _FakeSPI."""

    def __init__(self, spi: _FakeSPI) -> None:
        self._spi = spi
        self.level = 1

    def __call__(self, value: int | None = None) -> int:
        if value is None:
            return self.level
        prev = self.level
        self.level = 1 if value else 0
        if prev == 1 and self.level == 0:
            self._spi.begin()
        elif prev == 0 and self.level == 1:
            self._spi.end()
        return self.level

    value = __call__


class _FakeSPI:
    """Fake machine.SPI forwarding transactions to a model Chip and recording bytes."""

    def __init__(self, model: ModelChip) -> None:
        self.model = model
        self.txns: list[bytes] = []
        self._buf: bytearray | None = None

    def begin(self) -> None:
        assert self._buf is None, "CS_N lowered twice"
        self._buf = bytearray()

    def write_readinto(self, out: bytes | bytearray, got: bytearray) -> None:
        assert self._buf is not None, "SPI transfer while CS_N is high"
        assert len(out) == len(got) and len(out) % 2 == 0
        self._buf.extend(out)
        words = [out[i] << 8 | out[i + 1] for i in range(0, len(out), 2)]
        miso = self.model.spi(words[0], words[1:]) if words else []
        got[:] = _words_to_bytes(miso)

    def end(self) -> None:
        assert self._buf is not None, "CS_N raised without lowering"
        self.txns.append(bytes(self._buf))
        self._buf = None


class _HostSpy:
    """Wrap a model Chip for Host, recording the wire bytes of each SPI transaction."""

    def __init__(self, model: ModelChip) -> None:
        self.model = model
        self.txns: list[bytes] = []

    def spi(self, hdr: int, words: Sequence[int] = ()) -> list[int]:
        self.txns.append(_words_to_bytes((hdr, *words)))
        return self.model.spi(hdr, words)


class WireCompatibility(unittest.TestCase):
    """Compare ticksplitter.Chip's SPI bytes against sim/model/host.py."""

    def _pair(self) -> tuple[ticksplitter.Chip, _FakeSPI, Host, _HostSpy]:
        m_rp, m_host = ModelChip(n_sm=1), ModelChip(n_sm=1)
        spi = _FakeSPI(m_rp)
        cs = _FakeCS(spi)
        spy = _HostSpy(m_host)
        return ticksplitter.Chip(spi, cs), spi, Host(spy), spy

    def test_default_images_match_host_load(self) -> None:
        for name, asm_path in PROGRAMS:
            with self.subTest(program=name):
                rp, spi, host, spy = self._pair()
                img = ticksplitter.load_image(HERE / "images" / f"{name}.json")
                rp.load(img)
                host.write(0, CTRL, 0x10)
                host.load(0, assemble(asm_path.read_text()))
                self.assertEqual(spi.txns, spy.txns)

    def test_start_push_read_write(self) -> None:
        rp, spi, host, spy = self._pair()
        rp.start(0b01)
        host.start(0b01)
        rp.push(0, [0x1234, 0xABCD, 0x0001])
        host.push(0, [0x1234, 0xABCD, 0x0001])
        rp.start(0)
        host.start(0)
        self.assertEqual(rp.read(0, ticksplitter.ID)[0], host.read(0, ticksplitter.ID)[0])
        self.assertEqual(spi.txns, spy.txns)

    def test_rx_level_pop_drain_and_wait_rx(self) -> None:
        rp, spi, host, spy = self._pair()
        prog = assemble(FILL_RX_ASM)
        for model in (spi.model, spy.model):
            Host(model).load(0, prog)
            Host(model).start(1)
            model.step(200)
            Host(model).start(0)

        self.assertTrue(rp.wait_rx(0, 76, polls=5))
        self.assertTrue(host.wait_rx(0, 76, polls=5))
        self.assertEqual(rp.rx_level(0), 76)
        self.assertEqual(host.rx_level(0), 76)

        self.assertEqual(rp.pop(0), host.pop(0))
        self.assertEqual(rp.pop(0, 5), host.pop(0, 5))
        self.assertEqual(rp.pop(0, 0), host.pop(0, 0))
        self.assertEqual(rp.drain(0), host.drain(0))
        self.assertEqual(rp.rx_level(0), 0)
        self.assertEqual(host.rx_level(0), 0)
        self.assertEqual(rp.drain(0), host.drain(0))
        self.assertFalse(rp.wait_rx(0, 1, polls=3))
        self.assertFalse(host.wait_rx(0, 1, polls=3))
        self.assertEqual(spi.txns, spy.txns)

    def test_image_cli_with_field_overrides(self) -> None:
        src = ROOT / "programs" / "skew" / "skew.asm"
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "custom.json"
            rc = image.main([str(src), "set_base=4", "tick_pins=0x1415", "-o", str(out)])
            self.assertEqual(rc, 0)
            rp, spi, host, spy = self._pair()
            rp.load(ticksplitter.load_image(out))
            host.write(0, CTRL, 0x10)
            host.load(0, assemble(src.read_text()), set_base=4, tick_pins=0x1415)
            self.assertEqual(spi.txns, spy.txns)


class SkewOnModel(unittest.TestCase):
    """Run the prebuilt skew image through ticksplitter.Chip on the model."""

    def test_skew_returns_one_word_per_edge(self) -> None:
        pin_a, pin_b = 5, 4
        model = ModelChip(n_sm=1)
        model.pin_in = 1 << pin_a | 1 << pin_b
        spi = _FakeSPI(model)
        rp = ticksplitter.Chip(spi, _FakeCS(spi))

        rp.load(ticksplitter.load_image(HERE / "images" / "skew.json"))
        rp.start(1)
        model.step(20)

        level = 1
        expected: list[tuple[int, int]] = []
        for delay in (0, 256, 0, 256, 120, 256, 60, 0):
            level ^= 1
            if delay == 0:
                model.pin_in = (level << pin_a) | (level << pin_b)
                model.step(1)
            elif delay == 256:
                model.pin_in ^= 1 << pin_a
                model.step(1)
                model.pin_in ^= 1 << pin_b
                model.step(1)
            else:
                t_a = model.now - 200
                model.edges_in.append((t_a, pin_a, level))
                model.edges_in.append((t_a + delay, pin_b, level))
                model.pin_in = (level << pin_a) | (level << pin_b)
                model.step(1)
            expected.append((level, delay))
            model.step(20)

        self.assertTrue(rp.wait_rx(0, len(expected), polls=50))
        words = rp.drain(0)
        self.assertEqual(len(words), len(expected))
        self.assertEqual([w >> 15 for w in words], [lvl for lvl, _ in expected])
        for word, (_, delay) in zip(words, expected):
            self.assertLessEqual(abs((word & 0x7FFF) - (delay + 255)), 1, (word, delay))
        self.assertEqual(rp.rx_level(0), 0)


class SelfTestOnModel(unittest.TestCase):
    """The RP2350's self-test runs give the delays board/selftest_run.py measures, on the model."""

    def test_same_delays_as_the_pc(self) -> None:
        sys.path[:0] = [str(ROOT / "board"), str(ROOT / "programs" / "selftest")]
        import selftest_run as pc
        from board import Board, Model, Pads
        from selftest import delays
        rp_run = importlib.import_module("selftest_pins")
        for pin in (0, 5):
            with self.subTest(pin=pin):
                spi = _FakeSPI(Pads())
                with contextlib.chdir(HERE):
                    runs = rp_run.run(ticksplitter.Chip(spi, _FakeCS(spi)), pin)
                want = pc.run(Host(Board(Model())), pin)
                self.assertEqual(delays({int(x): w for x, w in runs.items()}), want)


class PowerOnOnModel(unittest.TestCase):
    """power_on.py on the model: every check ok, every pin's runs, the REF line; the PC turns its
    output into what test/silicon/compare.py reads."""

    def test_every_step(self) -> None:
        spec = importlib.util.spec_from_file_location("power_on", HERE / "power_on.py")
        power_on = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(power_on)
        from board import Pads
        spi = _FakeSPI(Pads())
        out = io.StringIO()
        with contextlib.chdir(HERE), contextlib.redirect_stdout(out):
            power_on.main(ticksplitter.Chip(spi, _FakeCS(spi)), 50_000_000)
        lines = out.getvalue().splitlines()
        self.assertEqual([l.split()[0] for l in lines[:7]], ["ok"] * 7, lines[:7])
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "out.txt").write_text(out.getvalue())
            subprocess.run([sys.executable, str(ROOT / "board" / "selftest_run.py"), "--words",
                            str(Path(d) / "out.txt"), "--json", str(Path(d) / "m.json")],
                           check=True, capture_output=True)
            m = json.loads((Path(d) / "m.json").read_text())
        self.assertEqual(sorted(m["delays"]), [str(p) for p in range(8)])
        self.assertEqual(m["clock_hz"], 50_000_000)
        self.assertGreater(m["ref_rise"], 0)


if __name__ == "__main__":
    unittest.main()
