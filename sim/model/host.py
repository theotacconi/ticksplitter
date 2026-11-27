"""host.py - The host side of HOST.md: loads, configures and runs the SMs only through SPI
transactions (Chip.spi), as the firmware of the board's microcontroller would.

    host = Host(chip)
    host.load(0, assemble(source), in_base=3)   # IMEM, every register, RESET, PC / X / Y
    host.start(0b01)
"""

from __future__ import annotations

from typing import Sequence

from asm import CONFIG_RESET, Program
from chip import (COND_CFG, CTRL, FIFO_LEVEL, GPIO, IRQ, OP_IMEM_WR, OP_REG_RD, OP_REG_WR, OP_RX_POP,
                  OP_TX_PUSH, PADS_BIDIR, PAU_CODE, PAU_MODE, PC, PIN_INV, PINBASE, WRAP, Chip, header)


class Host:
    """SPI master of the chip (HOST.md)."""

    def __init__(self, chip: Chip) -> None:
        self.chip = chip

    def write(self, n: int, addr: int, *words: int) -> None:
        """REG_WR burst from `addr` of SM n (chip registers: any n)."""
        self.chip.spi(header(OP_REG_WR, n, addr), words)

    def read(self, n: int, addr: int, count: int = 1) -> list[int]:
        """REG_RD burst of `count` registers from `addr`."""
        return self.chip.spi(header(OP_REG_RD, n, addr), [0] * count)[1:]

    def load(self, n: int, program: Program, **over) -> None:
        """Stop SM n, write its IMEM from 0 and every configuration register from the program
        (keyword arguments override its fields; jmp_pin moves the `pin` condition), RESET it and
        preset PC, X and Y. The SM is left stopped; the program's open-drain and inverted pins are
        added to GPIO and PIN_INV. Open drain on a pin without a bidirectional pad is refused
        (PADS_BIDIR)."""
        unknown = set(over) - set(CONFIG_RESET) - {"jmp_pin"}
        if unknown:
            raise TypeError(f"unknown configuration fields: {sorted(unknown)}")
        c = {**program.config(), **over}
        cond = list(c["cond_cfg"])
        if "jmp_pin" in over and program.pin_slot is not None:
            cond[program.pin_slot] = cond[program.pin_slot] & 0xF0 | over["jmp_pin"] & 15
        if c["open_drain_mask"] & ~self.read(0, PADS_BIDIR)[0]:
            raise ValueError(f"open drain on pins without a bidirectional pad: {c['open_drain_mask']:#06x}")
        en = self.read(0, CTRL)[0] & ~(1 << n)
        self.write(0, CTRL, en)
        self.chip.spi(header(OP_IMEM_WR, n), [0, *program])
        self.write(n, WRAP, c["wrap_top"] << 8 | c["wrap_bottom"])
        self.write(n, PINBASE,                                   # PINBASE .. MISC
                   c["set_count"] << 12 | c["set_base"] << 8 | c["out_base"] << 4 | c["in_base"],
                   c["pin_mask"],
                   (c["pull_thresh"] & 0xF) << 12 | (c["push_thresh"] & 0xF) << 8
                   | c["shift_out_right"] << 1 | c["shift_in_right"])
        for slot, byte in enumerate(cond):
            self.write(n, COND_CFG, slot << 8 | byte)
        self.write(n, PAU_MODE, c["pau_mode"], c["crc_cfg"], c["crc_poly"] & 0xFFFF,   # .. CRC_RES_HI
                   c["crc_poly"] >> 16, c["crc_res"] & 0xFFFF, c["crc_res"] >> 16)
        self.write(n, PAU_CODE, c["pau_code"], c["pau_cfg"], c["fifo_split"], c["unit"],  # .. PAU_HALF_HI
                   c["tick_pins"], c["out_timed"], c["pau_half"] & 0xFFFF, c["pau_half"] >> 16)
        if c["open_drain_mask"]:
            self.write(0, GPIO, self.read(0, GPIO)[0] | c["open_drain_mask"])
        if c["pin_inv"]:
            self.write(0, PIN_INV, self.read(0, PIN_INV)[0] | c["pin_inv"])
        self.write(0, CTRL, en | 1 << (4 + n))                   # RESET
        self.write(n, PC, c["start"], c["x"], c["y"])            # PC, X, Y

    def start(self, mask: int) -> None:
        """Run the SMs of `mask` (bit i = SM i) from the same clock; stop the others."""
        self.write(0, CTRL, mask)

    def push(self, n: int, words: Sequence[int]) -> None:
        """TX_PUSH burst (words beyond a full FIFO are dropped)."""
        self.chip.spi(header(OP_TX_PUSH, n), words)

    def pop(self, n: int, count: int = 1) -> list[int]:
        """RX_POP burst (0 for each word the FIFO did not have)."""
        words: list[int] = []
        while len(words) < count:                    # RX_POP pops `Addr` words, up to 64
            k = min(count - len(words), 64)
            words += self.chip.spi(header(OP_RX_POP, n, k & 63), [0] * k)[1:]
        return words

    def rx_level(self, n: int) -> int:
        """Words in SM n's RX FIFO."""
        return self.read(n, FIFO_LEVEL)[0] >> 8

    def tx_level(self, n: int) -> int:
        """Words in SM n's TX FIFO."""
        return self.read(n, FIFO_LEVEL)[0] & 0xFF

    def drain(self, n: int) -> list[int]:
        """Every word in SM n's RX FIFO."""
        return self.pop(n, self.rx_level(n))

    def wait_rx(self, n: int, count: int, polls: int = 5000) -> bool:
        """Poll until SM n's RX FIFO holds `count` words; every poll is a few SPI words of chip
        time."""
        return any(self.rx_level(n) >= count for _ in range(polls))

    def flags(self, n: int) -> int:
        """SM n's IRQ flags."""
        return self.read(n, IRQ)[0] & 0xFF

    def clear_flags(self, n: int) -> None:
        self.write(n, IRQ, 0x00FF)


def raw_offset(code: int, ref: int) -> int:
    """A raw mode code {bank, k} as the chip converts it (ISA.md, Timed inputs): the ticks the
    edge came before its bank closed, from the reference `ref` of its level (REF_RISE for a
    rising edge, REF_FALL for a falling one, Q8.8 taps a half clock). Bank 1 closes 128 ticks
    after bank 0, so the edge's instant is (close of its bank) - offset."""
    r = min((1 << 26) // (ref + 384), 4095)
    return min(((2 * (code & 0xFF) + 3) * r + (1 << 11)) >> 12, 128)


def raw_skew(a: int, b: int, ref: int, guess: float) -> int:
    """E_B - E_A in ticks from two raw codes of one level (raw_offset), the whole half clocks
    between them chosen nearest `guess`: the codes keep only the instants within a clock."""
    p = (b >> 8 ^ a >> 8) & 1                            # an odd count of half clocks between
    fine = raw_offset(a, ref) - raw_offset(b, ref)
    m = 2 * round((guess - fine - 128 * p) / 256) + p
    return 128 * m + fine
