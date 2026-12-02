#!/usr/bin/env python3
"""Bridges on one SM, two protocols at once. uart_spi: frames from the reference UART
transmitter (back to back, 3 % fast and slow, a framing error dropped and flagged by IRQ 0) go
out to the reference SPI target, mode 0, at 115200 baud with SCK at 4 MHz and at 2.94 Mbaud with
SCK at 2.5 MHz; the host gets each byte too. spi_uart: words from the reference SPI master, a
frame time apart, go out to the reference UART receiver at 115200 baud and 3 Mbaud, every edge on
the tick grid; the host gets each byte too. sigrok's SPI and UART decoders read the same bytes
on both sides of each bridge."""
import random
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
from bench import Bench                                         # noqa: E402
from devices import SpiMaster, SpiSlave, UartRx, UartTx         # noqa: E402
from sigrok import spi as sigrok_spi, uart as sigrok_uart       # noqa: E402

CLK = 50e6


class UartSpiTest(unittest.TestCase):
    SCK, MOSI, CS, RX = 0, 1, 2, 3

    def run_bridge(self, baud, half, fast=1.0, stop_low=frozenset(), n=40):
        data = random.Random(int(baud)).choices(range(256), k=n)
        bit = CLK / baud * fast
        b = Bench(pullups=1 << self.CS)
        src = (HERE / "uart_spi.asm").read_text().replace("baud=115200", f"baud={int(baud)}")
        b.load(0, src, y=half)
        b.add(UartTx(self.RX, bit, data, start=200, stop_low=stop_low))
        target = b.add(SpiSlave(self.SCK, self.MOSI, 4, cs=self.CS, setup=half // 256))
        b.start(1)
        b.run(int(200 + (n + 2) * 10 * bit + 2000))
        return b, data, target, bit

    def check(self, baud, half, fast=1.0):
        b, data, target, bit = self.run_bridge(baud, half, fast)
        self.assertEqual(target.words, data)
        self.assertEqual([w >> 8 for w in b.received[0]], data)
        self.assertEqual(b.errors(), [])
        self.assertEqual(sigrok_spi(b, self.MOSI, self.SCK, self.CS, 4)[0], data, "sigrok SPI")
        self.assertEqual(sigrok_uart(b, self.RX, bit), data, "sigrok UART")

    def test_115200_4mhz(self):
        self.check(115200, 1600)

    def test_fast_and_slow(self):
        for fast in (0.97, 1.03):
            with self.subTest(fast=fast):
                self.check(115200, 1600, fast)

    def test_2_94mbaud_2_5mhz(self):
        self.check(2.94e6, 2560)

    def test_framing_error(self):
        b, data, target, _ = self.run_bridge(115200, 1600, stop_low={5}, n=12)
        self.assertEqual(target.words, data[:5] + data[6:])
        self.assertTrue(b.chip.sms[0].irq_flags[0], "IRQ 0 raised")


class SpiUartTest(unittest.TestCase):
    SCK, MOSI, CS, MISO, TX = 0, 1, 2, 3, 4

    def check(self, baud, sck_half, n=32):
        data = random.Random(int(baud)).choices(range(256), k=n)
        bit = CLK / baud
        b = Bench(pullups=1 << self.CS | 1 << self.TX | 1 << self.MISO)
        b.load(0, (HERE / "spi_uart.asm").read_text(), pau_half=round(bit * 128))
        gap = int(11 * bit)                              # a frame time between words
        m = b.add(SpiMaster(self.SCK, self.MOSI, self.MISO, self.CS, [[d] for d in data],
                            half=sck_half, start=100, lead=sck_half, gap=gap))
        rx = b.add(UartRx(self.TX, round(bit)))
        b.start(1)
        b.run(int(m.end + 12 * bit + 200))
        self.assertEqual(rx.frames, data)
        self.assertEqual([w & 0xFF for w in b.received[0]], data)
        self.assertEqual(b.errors(), [])
        h2 = 2 * round(bit * 128)                        # the PAU's bit, in ticks
        edges = b.ticks(self.TX)
        start = None
        for k, (t, v) in enumerate(edges):              # each frame's edges on its bit grid
            if v == 0 and (start is None or t - start > 10 * h2):
                start = t
            self.assertEqual((t - start) % h2, 0, f"UART edge at {t} off its frame's bit grid")
        self.assertEqual(sigrok_spi(b, self.MOSI, self.SCK, self.CS, self.MISO)[0], data, "sigrok SPI")
        self.assertEqual(sigrok_uart(b, self.TX, bit), data, "sigrok UART")

    def test_115200(self):
        self.check(115200, 28)

    def test_3mbaud(self):
        self.check(3e6, 14)


if __name__ == "__main__":
    unittest.main()
