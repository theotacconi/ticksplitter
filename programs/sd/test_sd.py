#!/usr/bin/env python3
"""SD card commands in SPI mode through the PAU (4 MHz, fractional 12.5 clocks/bit, timed MOSI/SCK),
judged by the reference SPI slave in all 4 modes: SCK at CPOL between commands, MOSI setup and hold
around every sampling edge, every in-command SCK half-period exact to a tick (1600 ticks, 0 ppm),
CS_N around each command, CRC-7 checked against CRC-7/SD (CMD0 -> 0x95, CMD8 0x1AA -> 0x87).
sigrok's SPI decoder reads the same bytes in each mode.
Not covered: the card's response (R1 and data are not read), the 74 clocks with CS_N high at
power-up, the 400 kHz identification rate; these are the commands only, sent to an SPI target."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from asm import assemble                                 # noqa: E402
from bench import Bench                                  # noqa: E402
from devices import SpiSlave, crc7_sd                    # noqa: E402
from sigrok import spi as sigrok_spi                     # noqa: E402

MOSI, SCK, CS, MISO = 0, 1, 2, 3
COMMANDS = [(0, 0), (8, 0x1AA), (55, 0), (41, 0x40000000), (17, 0x00012345)]
HALF_TICKS = 1600                                        # 125 ns = 6.25 clocks -> 4 MHz SCK exact


def command_bytes(index: int, arg: int) -> list[int]:
    head = [0x40 | index, *(arg >> s & 0xFF for s in (24, 16, 8, 0))]
    return head + [crc7_sd(head) << 1 | 1]


class SdCommands(unittest.TestCase):

    def test_commands_in_every_spi_mode(self):
        prog = assemble((HERE / "sd_command.asm").read_text())
        for mode in range(4):
            with self.subTest(mode=mode):
                bench = Bench(pullups=1 << CS)            # CS_N pulled up on the board
                bench.load(0, prog, pau_mode=prog.cfg["pau_mode"] | (mode >> 1) << 5 | (mode & 1) << 6)
                slave = bench.add(SpiSlave(SCK, MOSI, MISO, mode=mode, bits=8, cs=CS, setup=6))
                bench.start(1)
                for index, arg in COMMANDS:
                    bench.send(0, [b << 8 for b in command_bytes(index, arg)[:5]])
                    bench.run(13 * 6 * 8 + 60)
                self.assertEqual(slave.words, [b for c in COMMANDS for b in command_bytes(*c)])
                self.assertEqual(slave.words[5], 0x95, "CMD0")
                self.assertEqual(slave.words[11], 0x87, "CMD8 with 0x1AA")
                self.assertEqual(sigrok_spi(bench, MOSI, SCK, CS, MISO, mode)[0], slave.words, "sigrok")
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late, "no late writes")
                idle = {s for s, c in zip(bench.wave(SCK, 10), bench.wave(CS, 10)) if c == "1"}
                self.assertEqual(idle, {str(mode >> 1)}, "SCK at CPOL while CS_N is high")
                # Every SCK half-period inside each 48-bit command is exact to a tick (0 ppm)
                sck_edges = [t for t, _ in bench.ticks(SCK)]
                offset = mode >> 1                        # CPOL 1 has one startup idle-high edge
                self.assertEqual(len(sck_edges), 96 * len(COMMANDS) + offset)
                for c in range(len(COMMANDS)):
                    c_edges = sck_edges[offset + 96 * c:offset + 96 * (c + 1)]
                    halves = [b - a for a, b in zip(c_edges, c_edges[1:])]
                    self.assertEqual(halves, [HALF_TICKS] * 95, f"command {c} SCK half-periods")


if __name__ == "__main__":
    unittest.main()
