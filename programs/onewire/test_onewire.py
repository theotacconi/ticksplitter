#!/usr/bin/env python3
"""1-Wire master judged by a reference 1-Wire device: reset and presence, written bytes, read
bytes (a ROM with its CRC8), slot timing exact to a tick at both 1 MHz and 50 MHz (zero late
writes). sigrok's 1-Wire decoders read the same reset, presence, commands and bytes with zero
link-layer warnings.
Not covered: Search ROM over several devices on one wire (the host can drive it bit by bit,
untested), overdrive speed."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "test" / "shared"))
sys.path.insert(0, str(HERE.parents[1] / "sim" / "model"))
from bench import Bench                                  # noqa: E402
from devices import OneWireDevice, crc8_maxim            # noqa: E402
from sigrok import onewire as sigrok_onewire             # noqa: E402

DQ, RESET, CRC_RESET = 4, 0x8000, 0x4000
ROM = [0x28, 0xFF, 0x4C, 0x21, 0x93, 0x16, 0x04]
ROM = ROM + [crc8_maxim(ROM)]                            # family, serial, CRC8
Y_1MHZ = 6 * 256 >> 4                                    # 6 us at 1 MHz (U = 4 -> 16 ticks/unit)


def run(device, commands, y=Y_1MHZ, clocks=None):
    bench = Bench(pullups=1 << DQ)
    cfg = {} if y is None else {"y": y}
    bench.load(0, (HERE / "onewire.asm").read_text(), **cfg)
    if device:
        bench.add(device)
    bench.send(0, commands)
    bench.start(1)
    n = clocks or (1100 * sum(1 for c in commands if c == RESET) + 600 * len(commands))
    bench.run(n)
    return bench, bench.received[0]


class OneWire(unittest.TestCase):

    def test_read_rom(self):
        dev = OneWireDevice(DQ, replies={0x33: ROM})
        bench, words = run(dev, [RESET, 0x33, CRC_RESET | 0xFF] + [0xFF] * 7)
        got = [w >> 8 for w in words]
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(got[0] >> 7, 0, "presence")
        self.assertEqual((dev.resets, dev.written), (1, [0x33]))
        self.assertEqual(got[1:], [0x33] + ROM)
        self.assertEqual([w & 1 for w in words[2:]], [0] * 7 + [1], "CRC8 right after the 8th byte")
        rom = sum(b << 8 * k for k, b in enumerate(ROM))
        self.assertEqual(sigrok_onewire(bench, DQ, 1e6),
                         (["Reset/presence: true", "ROM command: 0x33 'Read ROM'", f"ROM: {rom:#018x}"], []),
                         "sigrok")

    def test_bad_crc(self):
        dev = OneWireDevice(DQ, replies={0x33: ROM[:-1] + [ROM[-1] ^ 0x01]})
        bench, words = run(dev, [RESET, 0x33, CRC_RESET | 0xFF] + [0xFF] * 7)
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(words[-1] & 1, 0, "CRC8 flags the corrupted ROM")

    def test_no_device(self):
        bench, words = run(None, [RESET])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(words[0] >> 15, 1, "no presence pulse")
        self.assertEqual(sigrok_onewire(bench, DQ, 1e6), (["Reset/presence: false"], []), "sigrok")

    def test_write_bytes(self):
        dev = OneWireDevice(DQ)
        bench, got = run(dev, [RESET, 0xCC, 0x44, 0xA5, 0x00])
        self.assertEqual(bench.errors(), [])
        self.assertFalse(bench.chip.sms[0].late)
        self.assertEqual(dev.written, [0xCC, 0x44, 0xA5, 0x00])
        self.assertEqual(sigrok_onewire(bench, DQ, 1e6),
                         (["Reset/presence: true", "ROM command: 0xcc 'Skip ROM'", "Data: 0x44",
                           "Data: 0xa5", "Data: 0x00"], []), "sigrok")

    def test_tick_exact_timing(self):
        """At 50 MHz (default .y 6us, no override) and at a non-integer rate (1.37 MHz, sub-clock
        edges), every reset pulse, write-0/write-1 low time and slot period is exact to the tick."""
        for label, us_ticks, y in [("50MHz", 50 * 256, None), ("1.37MHz", round(1.37 * 256), round(6 * 1.37 * 256 / 16))]:
            with self.subTest(rate=label):
                unit_ticks = (4800 if y is None else y) * 16
                clocks = (960 + 2 * 8 * 72 + 200) * (50 if y is None else 2)
                bench, words = run(None, [RESET, 0xCC, 0xA5], y=y, clocks=clocks)
                self.assertEqual(bench.errors(), [])
                self.assertFalse(bench.chip.sms[0].late)
                self.assertEqual(len(words), 3)
                edges = bench.ticks(DQ)
                # Reset: fall then rise 80*Y later; first bit starts 162*Y after reset fall
                self.assertEqual(edges[0][1], 0)
                self.assertEqual(edges[1][1], 1)
                self.assertEqual(edges[1][0] - edges[0][0], 80 * unit_ticks, "reset low exact to a tick")
                self.assertEqual(edges[2][0] - edges[0][0], 162 * unit_ticks, "reset slot exact to a tick")
                # 16 data bits: 0xCC then 0xA5, LSB first
                bits = [b >> i & 1 for b in (0xCC, 0xA5) for i in range(8)]
                t0 = edges[2][0]
                for k, b in enumerate(bits):
                    fall_t, fall_lv = edges[2 + 2 * k]
                    rise_t, rise_lv = edges[2 + 2 * k + 1]
                    self.assertEqual((fall_lv, rise_lv), (0, 1))
                    self.assertEqual(fall_t - t0, k * 12 * unit_ticks, f"slot {k} start exact to a tick")
                    self.assertEqual(rise_t - fall_t, (1 if b else 11) * unit_ticks, f"slot {k} low exact to a tick")
                if y is None:
                    self.assertEqual(sigrok_onewire(bench, DQ, 50e6),
                                     (["Reset/presence: false", "ROM command: 0xcc 'Skip ROM'", "Data: 0xa5"], []),
                                     "sigrok at 50 MHz")


if __name__ == "__main__":
    unittest.main()
