"""ticksplitter.py - MicroPython SPI driver for the Ticksplitter chip on the RP2350.

Drives the chip over a mode-0 8-bit MSB-first SPI bus using prebuilt JSON program images
from image.py. Also importable by CPython for tests.
"""

import json

# SPI commands and registers (sim/model/chip.py)
OP_NOP, OP_REG_WR, OP_REG_RD, OP_TX_PUSH, OP_RX_POP, OP_IMEM_WR, OP_IMEM_RD = 0, 2, 3, 4, 5, 6, 7
STATUS = 0x00
IRQ = 0x10
FIFO_LEVEL = 0x1C
CTRL, GPIO, PINS, PINS_OE, PINS_IN, IRQ_SUM, ID = range(0x20, 0x27)
TICK_CFG, REF_RISE, REF_FALL, NOW_LO, NOW_HI, PIN_INV = range(0x2A, 0x30)


def header(op, sm=0, addr=0):
    """Build a 16-bit SPI transaction header."""
    return (op & 7) << 13 | (sm & 3) << 11 | (addr & 0x3F)


def load_image(path):
    """Read a JSON program image file as a list of SPI transactions."""
    with open(path) as f:
        return json.load(f)


class Chip:
    """SPI master for the Ticksplitter chip over a machine.SPI bus and CS_N pin."""

    def __init__(self, spi, cs, irq=None):
        self.spi = spi
        self.cs = cs
        self.irq = irq

    def xfer(self, words):
        """Send 16-bit words in one SPI transaction and return the MISO words."""
        out = bytearray()
        for w in words:
            out.append(w >> 8 & 0xFF)
            out.append(w & 0xFF)
        got = bytearray(len(out))
        self.cs(0)
        try:
            self.spi.write_readinto(out, got)
        finally:
            self.cs(1)
        return [got[i] << 8 | got[i + 1] for i in range(0, len(got), 2)]

    def write(self, n, addr, *words):
        """Write a burst of registers starting at `addr` of SM `n`."""
        self.xfer((header(OP_REG_WR, n, addr),) + words)

    def read(self, n, addr, count=1):
        """Read `count` registers starting at `addr` of SM `n`."""
        return self.xfer([header(OP_REG_RD, n, addr)] + [0] * count)[1:]

    def load(self, image):
        """Stop every SM, reset SM 0, and replay an image's SPI transactions."""
        self.write(0, CTRL, 0x10)
        for txn in image:
            self.xfer(txn)

    def start(self, mask):
        """Run the SMs in `mask` (bit i = SM i) and stop the others."""
        self.write(0, CTRL, mask)

    def push(self, n, words):
        """Push `words` into SM `n`'s TX FIFO."""
        self.xfer([header(OP_TX_PUSH, n)] + list(words))

    def pop(self, n, count=1):
        """Pop `count` words from SM `n`'s RX FIFO."""
        words = []
        while len(words) < count:
            k = min(count - len(words), 64)
            words += self.xfer([header(OP_RX_POP, n, k & 63)] + [0] * k)[1:]
        return words

    def rx_level(self, n):
        """Return the number of words in SM `n`'s RX FIFO."""
        return self.read(n, FIFO_LEVEL)[0] >> 8

    def drain(self, n):
        """Pop and return every word currently in SM `n`'s RX FIFO."""
        return self.pop(n, self.rx_level(n))

    def wait_rx(self, n, count, polls=5000):
        """Poll until SM `n`'s RX FIFO holds at least `count` words."""
        for _ in range(polls):
            if self.rx_level(n) >= count:
                return True
        return False
