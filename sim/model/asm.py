"""asm.py - Assembler for the Ticksplitter ISA v1 (ISA.md).

Converts assembly text into 16-bit instruction words (max 256, one SM IMEM), plus the per-SM
configuration the program needs as Program.cfg: every register host.Host.load writes comes from the
source. Configuration directives (a field not set keeps its reset value, HOST.md):

    .clock <f>[Hz|kHz|MHz]          system clock for duration/baud conversions (default 50 MHz)
    .unit <0..15 | duration>        UNIT: scale factor U (durations scale by 2^U ticks)
    .tick_a <pin>, .tick_b <pin>    TICK_PINS: timed input channels A / B (enabled)
    .timed_out <pin>[, <pin>]       OUT_TIMED: timed outputs 0 / 1 (enabled)
    .in_pins / .out_pins <pin>      PINBASE in_base / out_base
    .set_pins <pin> [<count>]       PINBASE set_base, set_count (1..7)
    .pin_mask <pin>, <pin> ...      PIN_MASK
    .open_drain <pin>, <pin> ...    GPIO open drain (chip-wide: the host adds these pins)
    .pin_inv <pin>, <pin> ...       PIN_INV output polarity (chip-wide: the host adds these pins)
    .shift_in / .shift_out left|right, .push_thresh / .pull_thresh <1..16>       MISC
    .fifo_split <1..31>             FIFO_SPLIT: TX ring 8 n words, RX ring 256 - 8 n (16: 128 each)
    .cond0 .. .cond3 <condition>    COND_CFG (other conditions get a free slot)
    .pau ..., .crc ...   PAU_MODE, PAU_CODE, PAU_CFG, PAU_HALF, CRC_CFG, CRC_POLY, CRC_RES
    .wrap_target, .wrap             WRAP
    .start <label>, .x <v>, .y <v>  PC, X, Y preset after RESET (.x/.y accept durations)
"""

from __future__ import annotations

import argparse
from fractions import Fraction
import re
import struct
import sys


class AssemblerError(Exception):
    """Raised when an error occurs during assembly."""

    def __init__(self, message: str, line_num: int | None = None, line_text: str | None = None) -> None:
        self.message = message
        self.line_num = line_num
        self.line_text = line_text
        prefix = f"Line {line_num}: " if line_num is not None else ""
        context = f"\n  --> {line_text}" if line_text is not None else ""
        super().__init__(f"{prefix}{message}{context}")


IMEM_WORDS = 256
DEFAULT_CLOCK_HZ = Fraction(50_000_000)

# Opcodes (bits [15:13])
OP_JMP, OP_TIME, OP_IN, OP_OUT, OP_ALU, OP_WAIT, OP_CTRL, OP_SET = range(8)

# Control (opcode 110) types, bits [7:6]
CT_IRQ, CT_FIFO, CT_FLUSH, CT_PAU = 0, 1, 2, 3

# JMP conditions (bits [12:10]); 1 is reserved (NOP), 4..7 = COND0..COND3
JC_ALWAYS, JC_XDEC, JC_YDEC = 0, 2, 3

# Operand codes (IN source, OUT destination, ALU source / destination, TIME register duration)
R_PINS, R_PINDIRS, R_X, R_Y, R_ISR, R_OSR, R_NULL, R_SPECIAL = range(8)
IN_SRC = {"pins": R_PINS, "x": R_X, "y": R_Y, "isr": R_ISR, "osr": R_OSR,
          "null": R_NULL, "status": R_SPECIAL}
OUT_DEST = {"pins": R_PINS, "pindirs": R_PINDIRS, "x": R_X, "y": R_Y, "isr": R_ISR,
            "null": R_NULL, "pc": R_SPECIAL}
ALU_DEST = {"pins": R_PINS, "pindirs": R_PINDIRS, "x": R_X, "y": R_Y, "isr": R_ISR, "osr": R_OSR,
            "null": R_NULL, "cond": R_SPECIAL}
ALU_SRC = {**ALU_DEST, "status": R_SPECIAL}
del ALU_SRC["cond"]
TIME_SRC = {"x": R_X, "y": R_Y, "osr": R_OSR, "null": R_NULL}

REV_IN_SRC = {v: k for k, v in IN_SRC.items()}
REV_OUT_DEST = {v: k for k, v in OUT_DEST.items()}
REV_ALU_DEST = {v: k for k, v in ALU_DEST.items()}
REV_ALU_SRC = {v: k for k, v in ALU_SRC.items()}
REV_TIME_SRC = {v: k for k, v in TIME_SRC.items()}

ALU_OPS = ["mov", "rev", "and", "or", "xor", "xnor", "add", "sub"]
TIME_FMT = {0: "+ ", 1: "- ", 2: "now + ", 3: "event + ", 4: "at least now + ", 5: "half ", 7: "step "}

WAIT_CH = {"a": 0, "b": 1, "any": 2}
REV_WAIT_CH = ["a", "b", "any"]
WAIT_POLARITY = {"1": 1, "high": 1, "hi": 1, "0": 0, "low": 0, "lo": 0}

FLUSH_FLAGS = {"writes": 1, "a": 2, "b": 4}

SET_DEST = {"pins": 0, "pindirs": 1, "x": 2, "y": 3, "pau_ctl": 4}
REV_SET_DEST = ["pins", "pindirs", "x", "y", "pau_ctl"]
PAU_CTL_FLAGS = {"tx": 1, "rx": 2, "stuff": 4, "crc": 8, "monitor": 16}

PAU_ACTIONS = {"crc_reset": 0, "crc_append": 1, "tx_abort": 2, "crc_feed": 3}
REV_PAU_ACTIONS = ["crc_reset", "crc_append", "tx_abort", "crc_feed"]

# Condition sources (bits [6:4] of a condition) and named status indices
CS_GPIO, CS_INBASE, CS_IRQ, CS_PEER, CS_XBIT, CS_YBIT, CS_STATUS, CS_PAU = range(8)
COND_SRC = {"gpio": CS_GPIO, "pin": CS_GPIO, "in_base": CS_INBASE, "base": CS_INBASE,
            "irq": CS_IRQ, "peer_irq": CS_PEER, "peer": CS_PEER, "sm_peer_irq": CS_PEER,
            "x": CS_XBIT, "y": CS_YBIT, "status": CS_STATUS, "pau": CS_PAU}
REV_COND_SRC = ["gpio", "in_base", "irq", "peer_irq", "x", "y", "status", "pau"]
STATUS_NAMES = {
    "x_zero": 0, "y_zero": 1, "x_eq_y": 2, "timeout": 3,
    "osr_empty": 4, "isr_full": 5, "tx_empty": 6, "rx_full": 7,
    "pin_changed": 8, "pins_changed": 8,
    "event_level": 9, "event_b": 10, "late": 11, "overrun": 12, "passed": 13,
}
PAU_STATUS_NAMES = {
    "tx_idle": 0, "rx_idle": 1, "tx_ready": 2, "rx_ready": 3,
    "crc_ok": 4, "stuff_err": 6, "overrun": 7,
    "line_00": 8, "line_01": 9, "line_10": 10, "line_11": 11,   # in_base + 1, in_base
    "bit_err": 12,
}

# Short condition aliases: (inverted, source, index); all STATUS_NAMES also work bare (with optional !)
NAMED_CONDS = {
    "!x": (0, CS_STATUS, 0), "not_x": (0, CS_STATUS, 0),
    "!y": (0, CS_STATUS, 1), "not_y": (0, CS_STATUS, 1),
    "x==y": (0, CS_STATUS, 2), "x!=y": (1, CS_STATUS, 2),
    "!osre": (1, CS_STATUS, 4), "not_osre": (1, CS_STATUS, 4), "osre": (0, CS_STATUS, 4),
}

# Chip reset values of COND_CFG (ISA.md, Conditions)
COND_RESET = [0x60, 0x61, 0x00, 0xE4]
JMP_PLAIN = {"": JC_ALWAYS, "always": JC_ALWAYS,
             "x--": JC_XDEC, "x-": JC_XDEC, "y--": JC_YDEC, "y-": JC_YDEC}

# PAU line codes (ISA.md, Line code): PAU_CODE values
PAU_CODES = {"nrz": 0x00FA, "nrzi": 0x0005, "manchester": 0xFAAF, "bmc": 0x5055,
             "biphase_mark": 0x5055, "fm0": 0x0555, "diff_manchester": 0x5505, "miller": 0x5001,
             "mfm": 0x5001}
# A named code's own alignment and run (ISA.md, Receiver); `align=` and `run=` override them.
PAU_CODE_RX = {"manchester": ("mid", 2), "diff_manchester": ("mid", 2), "miller": ("edge", 4),
               "mfm": ("edge", 4)}
PIN2_ROLES = {"none": 0, "complement": 1, "clock": 2}
STUFF_MODES = {"ones": 0, "equal": 1}
PAU_KEYS = {"code", "inv", "pin2", "align", "ext", "cpol", "cpha", "stuff", "stuff_mode",
            "baud", "half", "run"}
NOP_WORD = (OP_ALU << 13) | (R_NULL << 5) | R_NULL      # mov null, null

TIME_UNITS = {
    "ps": Fraction(1, 10**12),
    "ns": Fraction(1, 10**9),
    "us": Fraction(1, 10**6),
    "ms": Fraction(1, 10**3),
    "s": Fraction(1),
}
FREQ_UNITS = {"": Fraction(1), "hz": Fraction(1), "khz": Fraction(10**3), "mhz": Fraction(10**6)}
_DUR_RE = re.compile(r"^(\d+(?:\.\d+)?)(ps|ns|us|ms|s|ticks)$", re.IGNORECASE)
_FREQ_RE = re.compile(r"^(\d+(?:\.\d+)?)(hz|khz|mhz)?$", re.IGNORECASE)
_NUM_RE = re.compile(r"^\d+(?:\.\d+)?$")


def cond_byte(inv: int, src: int, idx: int) -> int:
    return ((inv & 1) << 7) | ((src & 7) << 4) | (idx & 0xF)


def cond_text(c: int) -> str:
    src, idx = (c >> 4) & 7, c & 0xF
    names = STATUS_NAMES if src == CS_STATUS else PAU_STATUS_NAMES if src == CS_PAU else {}
    idx_str = next((n for n, v in names.items() if v == idx), str(idx))
    return f"{'!' if c & 0x80 else ''}{REV_COND_SRC[src]} {idx_str}"


# Configuration of an SM at reset (HOST.md), by Program field
CONFIG_RESET = dict(
    wrap_bottom=0, wrap_top=IMEM_WORDS - 1, in_base=0, out_base=0, set_base=0, set_count=5,
    pin_mask=0xFFFF, shift_in_right=True, shift_out_right=True, push_thresh=0, pull_thresh=0,
    cond_cfg=tuple(COND_RESET), pau_mode=0, pau_code=0x00FA, pau_cfg=0, pau_half=256,
    crc_cfg=0, crc_poly=0, crc_res=0, fifo_split=0, unit=0, tick_pins=0, out_timed=0, strict=False,
    open_drain_mask=0, pin_inv=0, start=0, x=0, y=0)


class Program(list[int]):
    """Assembled program: a list of 16-bit words with the configuration it needs.

    cfg: the CONFIG_RESET fields the source sets (wrap and cond_cfg always); start, x and y are
    preset by the host after RESET. pin_slot: slot of the `pin` condition, whose pin a loader
    may override (jmp_pin).
    """

    def __init__(self, words: list[int], name: str = "program", pin_slot: int | None = None,
                 **cfg) -> None:
        super().__init__(words)
        self.name = name
        self.pin_slot = pin_slot
        self.cfg = cfg

    def config(self) -> dict:
        """Every configuration field: the program's over the reset values."""
        return {**CONFIG_RESET, **self.cfg}

    def to_bytes(self) -> bytes:
        """Return raw little-endian 16-bit words."""
        return struct.pack(f"<{len(self)}H", *self)


class _At:
    """A source line, for the errors found on it."""

    def __init__(self, line_num: int, text: str) -> None:
        self.line_num, self.text = line_num, text

    def error(self, message: str) -> AssemblerError:
        return AssemblerError(message, self.line_num, self.text)

    def int(self, token: str) -> int:
        try:
            return int(token, 0)
        except ValueError:
            raise self.error(f"Invalid integer literal '{token}'") from None

    def int_in(self, token: str, lo: int, hi: int, message: str) -> int:
        """An integer from lo to hi; `message`, with {} for the value, if out of range."""
        n = self.int(token)
        if not lo <= n <= hi:
            raise self.error(message.format(n))
        return n


def disassemble(word: int) -> str:
    """Disassemble a 16-bit instruction word into assembly text."""
    word &= 0xFFFF
    if word == NOP_WORD:
        return "nop"
    op = word >> 13
    if op == OP_JMP:
        cond = (word >> 10) & 7
        if cond == 1 or word & 0x0300:
            return f".word 0x{word:04x}"
        cond_str = ["", "", "x--", "y--", "cond0", "cond1", "cond2", "cond3"][cond]
        return f"jmp {cond_str + ', ' if cond_str else ''}{word & 0xFF}"
    if op == OP_TIME:
        top = (word >> 10) & 7
        if top in TIME_FMT:
            if word & (1 << 9):
                d_str = str(word & 0x1FF)
            elif not (word & 0x01F8) and (word & 7) in REV_TIME_SRC:
                d_str = REV_TIME_SRC[word & 7]
            else:
                return f".word 0x{word:04x}"
            return f"time {TIME_FMT[top]}{d_str}"
        if top == 6 and not (word & 0x0277):
            ref = (word >> 7) & 3
            if ref < 2:
                dest = "y" if word & 8 else "x"
                return f"time {dest}{', now' if ref else ''}"
        return f".word 0x{word:04x}"
    if op in (OP_IN, OP_OUT):
        if word & 0x0700:
            return f".word 0x{word:04x}"
        at_t, plus = (word >> 12) & 1, (word >> 11) & 1
        if plus and not at_t:
            return f".word 0x{word:04x}"
        operand = (word >> 5) & 7
        names = REV_IN_SRC if op == OP_IN else REV_OUT_DEST
        if operand not in names:
            return f".word 0x{word:04x}"
        name = names[operand]
        if at_t and (name != "pins" if op == OP_IN else name not in ("pins", "pindirs")):
            return f".word 0x{word:04x}"
        count = (word & 0xF) or 16
        auto = " auto" if word & 0x10 else ""
        t_str = " @t+" if plus else (" @t" if at_t else "")
        return f"{'in' if op == OP_IN else 'out'} {name}, {count}{auto}{t_str}"
    if op == OP_ALU:
        if word & 0x0318:
            return f".word 0x{word:04x}"
        aop = ALU_OPS[(word >> 10) & 7]
        return f"{aop} {REV_ALU_DEST[(word >> 5) & 7]}, {REV_ALU_SRC[word & 7]}"
    if op == OP_WAIT:
        u = (word >> 12) & 1
        kind = (word >> 10) & 3
        if kind == 0:
            return "wait until t" if not (word & 0x13FF) else f".word 0x{word:04x}"
        if kind == 1:
            ch, after = (word >> 8) & 3, (word >> 7) & 1
            if ch == 3 or (u and after) or (word & 0x7F):
                return f".word 0x{word:04x}"
            tail = " until t" if u else (" after t" if after else "")
            return f"wait event {REV_WAIT_CH[ch]}{tail}"
        if kind == 2:
            if word & 0x037C:
                return f".word 0x{word:04x}"
            return f"wait {(word >> 7) & 1} cond{word & 3}{' until t' if u else ''}"
        return f".word 0x{word:04x}"
    if op == OP_CTRL:
        if word & 0x1F00:
            return f".word 0x{word:04x}"
        ctype, a = (word >> 6) & 3, word & 0x3F
        if ctype == CT_IRQ:
            parts = ["irq"] + [n for n, b in (("clear", 5), ("wait", 4), ("peer", 3)) if a >> b & 1]
            return f"{' '.join(parts)} {a & 7}"
        if ctype == CT_FIFO and not a & 7:
            is_pull = a >> 5 & 1
            parts = ["pull" if is_pull else "push"]
            if not a >> 4 & 1:
                parts.append("noblock")
            if a >> 3 & 1:
                parts.append("ifempty" if is_pull else "iffull")
            return " ".join(parts)
        if ctype == CT_FLUSH and not (a & 0x38) and (a & 7):
            parts = [n for n, b in (("writes", 0), ("a", 1), ("b", 2)) if a >> b & 1]
            return f"flush {', '.join(parts)}"
        if ctype == CT_PAU:
            action = REV_PAU_ACTIONS[a >> 4]
            if action == "crc_feed":
                return f"pau crc_feed, {a & 0xF or 16}"
            if not a & 0xF:
                return f"pau {action}"
        return f".word 0x{word:04x}"
    # OP_SET
    at_t, plus, dest = (word >> 12) & 1, (word >> 11) & 1, (word >> 8) & 7
    if (plus and not at_t) or dest >= len(REV_SET_DEST) or (at_t and dest in (2, 3)):
        return f".word 0x{word:04x}"
    t_str = " @t+" if plus else (" @t" if at_t else "")
    return f"set {REV_SET_DEST[dest]}, {word & 0xFF}{t_str}"


class _Conditions:
    """Allocates COND0..COND3 for the conditions a program uses (ISA.md, Conditions).

    Explicit .condN directives are fixed; others take the slot that already holds them, then a
    slot whose reset value matches, then the first free slot.
    """

    def __init__(self) -> None:
        self.cfg = list(COND_RESET)
        self.used = [False] * 4
        self.pin_slot: int | None = None

    def fix(self, slot: int, c: int) -> None:
        self.cfg[slot] = c
        self.used[slot] = True

    def slot_for(self, c: int, any_polarity: bool, at: _At, pin: bool = False) -> tuple[int, int]:
        """Slot holding condition c; with any_polarity also an inverted copy. Returns (slot, inverted)."""
        if not pin:
            for s in range(4):
                if self.used[s] and s != self.pin_slot:
                    if self.cfg[s] == c:
                        return s, 0
                    if any_polarity and self.cfg[s] ^ 0x80 == c:
                        return s, 1
        elif self.pin_slot is not None:
            return self.pin_slot, (self.cfg[self.pin_slot] ^ c) >> 7
        order = [s for s in range(4) if COND_RESET[s] == c] + list(range(4))
        for s in order:
            if not self.used[s]:
                self.fix(s, c)
                if pin:
                    self.pin_slot = s
                return s, 0
        raise at.error("More than 4 different conditions in one program")


def _parse_cond(tokens: list[str], at: _At) -> tuple[int | None, int, bool]:
    """Condition tokens -> (condition byte or None for an explicit slot, slot, is `pin`)."""
    first = tokens[0].lower() if tokens else ""
    if len(tokens) == 1 and re.fullmatch(r"cond[0-3]", first):
        return None, int(first[4]), False
    if len(tokens) == 1 and first in NAMED_CONDS:
        return cond_byte(*NAMED_CONDS[first]), 0, False
    inv = 0
    if first.startswith("!"):
        inv, first = 1, first[1:]
    if len(tokens) == 1:
        if first == "pin":
            return cond_byte(inv, CS_GPIO, 0), 0, True
        if first in STATUS_NAMES:
            return cond_byte(inv, CS_STATUS, STATUS_NAMES[first]), 0, False
    if len(tokens) != 2 or first not in COND_SRC:
        raise at.error(f"Invalid condition '{' '.join(tokens)}'")
    src = COND_SRC[first]
    names = STATUS_NAMES if src == CS_STATUS else PAU_STATUS_NAMES if src == CS_PAU else {}
    idx_tok = tokens[1].lower()
    idx = names[idx_tok] if idx_tok in names else at.int(idx_tok)
    limit = 7 if src in (CS_IRQ, CS_PEER) else 15
    if not 0 <= idx <= limit:
        raise at.error(f"Condition index out of range (0-{limit}): {idx}")
    return cond_byte(inv, src, idx), 0, False


def condition(text: str) -> int:
    """The condition byte (ISA.md, Conditions) written as in a program, for a host that loads one
    at run time (COND_CFG, or a word a program moves into COND): condition("!gpio 12") == 0x8C."""
    at = _At(0, text)
    c, _, _ = _parse_cond(text.replace(",", " ").split(), at)
    if c is None:
        raise at.error("A condition, not a slot")
    return c


def _pins(parts: list[str], at: _At) -> int:
    """A list of pins `0, 2, 5` (or `0 2 5`) as a mask."""
    mask = 0
    for p in re.split(r"[\s,]+", " ".join(parts).strip()):
        mask |= 1 << at.int_in(p, 0, 15, "Pin out of range (0-15): {}")
    return mask


def _kv(parts: list[str]) -> dict[str, str]:
    """`key=value` arguments (a bare `key` has the value "")."""
    return {key.lower(): val.lower() for key, _, val in (p.partition("=") for p in parts)}


def _split(text: str) -> list[str]:
    """An instruction's text -> mnemonic and argument tokens."""
    return [t for t in re.split(r"[\s,]+", text.strip()) if t]


def _parse_dur(token: str, clock_hz: Fraction) -> tuple[Fraction, bool] | None:
    """Parse a duration literal -> (ticks as Fraction, used_clock), or None if not a duration."""
    m = _DUR_RE.match(token)
    if not m:
        return None
    val, unit = Fraction(m.group(1)), m.group(2).lower()
    if unit == "ticks":
        return val, False
    return val * TIME_UNITS[unit] * 256 * clock_hz, True


BASE_PINS = {".in_pins": "in_base", ".out_pins": "out_base", ".set_pins": "set_base"}
PIN_LISTS = {".pin_mask": "pin_mask", ".open_drain": "open_drain_mask", ".pin_inv": "pin_inv"}


class _Assembler:
    """Pass 1 (line) reads directives, labels and instruction text; pass 2 (finish) gives the
    JMP conditions their slots, then encodes every instruction. Each directive and mnemonic has
    a method, found in DIRECTIVES and MNEMONICS at the end of the class."""

    def __init__(self) -> None:
        self.cfg: dict = {}
        self.name = "program"
        self.certify: tuple[int, _At] | None = None   # .certify: slots, and its line
        self.clock = DEFAULT_CLOCK_HZ
        self.unit = 0
        self.dur_clocks: set[Fraction] = set()
        self.dur_units: set[int] = set()
        self.conds = _Conditions()
        self.labels: dict[str, int] = {}
        self.lines: list[tuple[str, _At, Fraction, int]] = []
        self.start: tuple[str, _At] | None = None

    def _dur_units(self, token: str, lo: int, hi: int, at: _At, clock: Fraction | None = None,
                   unit: int | None = None) -> int | None:
        """If `token` is a duration literal, convert to units in lo..hi; else return None."""
        ck = self.clock if clock is None else clock
        u = self.unit if unit is None else unit
        parsed = _parse_dur(token, ck)
        if parsed is None:
            return None
        ticks, used_clock = parsed
        if used_clock:
            if clock is not None and clock != self.clock:
                raise at.error(".clock must come before durations that use it")
            self.dur_clocks.add(ck)
        if unit is not None and unit != self.unit:
            raise at.error(".unit must come before durations that use it")
        self.dur_units.add(u)
        val = round(ticks / (1 << u))
        if not lo <= val <= hi:
            raise at.error(f"Duration '{token}' ({val} units at U={u}) out of range ({lo}-{hi})")
        return val

    # Pass 1

    def line(self, line_num: int, raw: str) -> None:
        at = _At(line_num, raw)
        code = re.split(r";|//|#", raw, maxsplit=1)[0].strip()
        if code.startswith("."):
            parts = code.split()
            directive = self.DIRECTIVES.get(parts[0].lower())
            if directive is None:
                raise at.error(f"Unknown directive '{parts[0].lower()}'")
            directive(self, parts[0].lower(), parts[1:], at)
            return
        while (m := re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*:\s*(.*)$", code)):
            label = m.group(1).lower()
            if label in self.labels:
                raise at.error(f"Duplicate label '{label}'")
            self.labels[label] = len(self.lines)
            code = m.group(2).strip()
        if code:
            self.word(code, at)

    def word(self, text: str, at: _At) -> None:
        if len(self.lines) >= IMEM_WORDS:
            raise at.error(f"Program exceeds {IMEM_WORDS} instructions")
        self.lines.append((text, at, self.clock, self.unit))

    def d_program(self, d, args, at):
        if args:
            self.name = args[0]

    def d_clock(self, d, args, at):
        m = _FREQ_RE.match("".join(args)) if 1 <= len(args) <= 2 else None
        if not m:
            raise at.error(".clock expects <freq>[Hz|kHz|MHz]")
        hz = Fraction(m.group(1)) * FREQ_UNITS[(m.group(2) or "").lower()]
        if hz <= 0:
            raise at.error(".clock frequency must be positive")
        if any(c != hz for c in self.dur_clocks):
            raise at.error(".clock must come before durations that use it")
        self.clock = hz

    def d_unit(self, d, args, at):
        if len(args) != 1:
            raise at.error(".unit expects 0..15 or a duration (2^U ticks)")
        parsed = _parse_dur(args[0], self.clock)
        if parsed is not None:
            ticks, used_clock = parsed
            if used_clock:
                self.dur_clocks.add(self.clock)
            n = ticks.numerator if ticks.denominator == 1 else 0
            if n <= 0 or n & (n - 1):
                raise at.error(f".unit duration '{args[0]}' ({float(ticks):g} ticks) is not 2^U ticks")
            u = n.bit_length() - 1
            if not 0 <= u <= 15:
                raise at.error(f".unit duration '{args[0]}' gives U={u} out of range (0-15)")
        else:
            u = at.int_in(args[0], 0, 15, ".unit must be 0..15, got {}")
        if any(prev != u for prev in self.dur_units):
            raise at.error(".unit must come before durations that use it")
        self.unit = u
        self.cfg["unit"] = u

    def d_tick(self, d, args, at):
        if len(args) != 1:
            raise at.error(f"{d} requires a pin 0..15")
        pin = at.int_in(args[0], 0, 15, f"{d} pin out of range (0-15): {{}}")
        shift = 0 if d == ".tick_a" else 8
        cur = self.cfg.get("tick_pins", 0)
        self.cfg["tick_pins"] = (cur & ~(0x1F << shift)) | ((0x10 | pin) << shift)

    def d_timed_out(self, d, args, at):
        tokens = [t for t in re.split(r"[\s,]+", " ".join(args).strip()) if t]
        if not 1 <= len(tokens) <= 2:
            raise at.error(".timed_out takes 1 or 2 pins (0..15)")
        val = 0
        for i, tok in enumerate(tokens):
            pin = at.int_in(tok, 0, 15, "Pin out of range (0-15): {}")
            val |= (0x10 | pin) << (8 * i)
        self.cfg["out_timed"] = val

    def d_pin_list(self, d, args, at):
        if not args:
            raise at.error(f"{d} requires a pin list")
        self.cfg[PIN_LISTS[d]] = _pins(args, at)

    def d_base(self, d, args, at):
        message = f"{d} requires a base pin 0..15"
        if not args:
            raise at.error(message)
        self.cfg[BASE_PINS[d]] = at.int_in(args[0], 0, 15, message)
        if d == ".set_pins" and len(args) > 1:
            self.cfg["set_count"] = at.int_in(args[1], 1, 7, "SET pin count must be 1..7")

    def d_shift(self, d, args, at):
        if len(args) != 1 or args[0].lower() not in ("left", "right"):
            raise at.error(f"{d} left|right")
        self.cfg[d[1:] + "_right"] = args[0].lower() == "right"

    def d_preset(self, d, args, at):
        if len(args) != 1:
            raise at.error(f"{d} requires a value")
        val = self._dur_units(args[0], 0, 0xFFFF, at)
        self.cfg[d[1:]] = val if val is not None else at.int(args[0]) & 0xFFFF

    def d_start(self, d, args, at):
        if len(args) != 1:
            raise at.error(".start requires a label")
        self.start = args[0].lower(), at

    def d_certify(self, d, args, at):
        if len(args) > 1 or (args and args[0] not in ("1", "2", "4")):
            raise at.error(".certify takes the issue slots the SM holds of every 4: 1, 2 or 4")
        self.certify = (int(args[0]) if args else 4, at)

    def d_strict(self, d, args, at):
        if args:
            raise at.error(".strict takes no argument")
        self.cfg["strict"] = True

    def d_fifo_split(self, d, args, at):
        message = ".fifo_split takes 1..31 (the TX ring in 8 words)"
        if len(args) != 1:
            raise at.error(message)
        self.cfg["fifo_split"] = at.int_in(args[0], 1, 31, message)

    def d_thresh(self, d, args, at):
        if not args:
            raise at.error("Threshold must be 1..16")
        self.cfg[d[1:]] = at.int_in(args[0], 1, 16, "Threshold must be 1..16") & 0xF

    def d_cond(self, d, args, at):
        c, _, _ = _parse_cond(args, at)
        if c is None:
            raise at.error("A condition cannot be another slot")
        self.conds.fix(int(d[5]), c)

    def d_pau(self, d, args, at):
        # .pau [code=<name>|<value>] [inv] [pin2=none|complement|clock] [align=edge|mid] [ext]
        #      [cpol=0|1] [cpha=0|1] [stuff=1..16 [stuff_mode=ones|equal]]
        #      [baud=<bits/s> | half=<ticks|duration>] [run=2..5]
        kv = _kv(args)
        unknown = set(kv) - PAU_KEYS
        if unknown:
            raise at.error(f"Unknown .pau option(s): {', '.join(sorted(unknown))}")
        code = kv.get("code", "nrz")
        self.cfg["pau_code"] = PAU_CODES[code] if code in PAU_CODES else at.int(code) & 0xFFFF
        align, run = PAU_CODE_RX.get(code, ("edge", 2))
        align, run = kv.get("align", align), kv.get("run", str(run))
        pin2 = kv.get("pin2", "none")
        if pin2 not in PIN2_ROLES or align not in ("edge", "mid"):
            raise at.error(f"pin2= one of {list(PIN2_ROLES)}, align=edge|mid")
        mode = (PIN2_ROLES[pin2] | ("inv" in kv) << 2 | (align == "mid") << 3 | ("ext" in kv) << 4
                | (kv.get("cpol") == "1") << 5 | (kv.get("cpha") == "1") << 6)
        if "stuff" in kv:
            n, stuff_mode = at.int(kv["stuff"]), kv.get("stuff_mode", "ones")
            if not 1 <= n <= 16 or stuff_mode not in STUFF_MODES:
                raise at.error("stuff=1..16, stuff_mode=ones|equal")
            mode |= STUFF_MODES[stuff_mode] << 7 | (n & 0xF) << 8
        self.cfg["pau_mode"] = mode
        run = at.int_in(run, 2, 5, "run=2..5")
        self.cfg["pau_cfg"] = run - 2
        if "baud" in kv and "half" in kv:
            raise at.error(".pau cannot specify both baud= and half=")
        if "baud" in kv:
            if not _NUM_RE.match(kv["baud"]):
                raise at.error(f"Invalid .pau baud '{kv['baud']}'")
            baud = Fraction(kv["baud"])
            if baud <= 0:
                raise at.error(".pau baud must be positive")
            self.dur_clocks.add(self.clock)
            half = round(256 * self.clock / (2 * baud))
            if not 256 <= half <= 0xFFFFFFFF:
                raise at.error(f".pau baud={kv['baud']} gives PAU_HALF={half} out of range (256..2^32-1)")
            self.cfg["pau_half"] = half
        elif "half" in kv:
            parsed = _parse_dur(kv["half"], self.clock)
            if parsed is not None:
                ticks, used_clock = parsed
                if used_clock:
                    self.dur_clocks.add(self.clock)
                half = round(ticks)
            else:
                half = at.int(kv["half"])
            if not 256 <= half <= 0xFFFFFFFF:
                raise at.error(f".pau half={kv['half']} ({half} ticks) out of range (256..2^32-1)")
            self.cfg["pau_half"] = half

    def d_crc(self, d, args, at):
        kv = _kv(args)
        width = at.int(kv.get("width", "0"))
        if not 1 <= width <= 32 or "poly" not in kv:
            raise at.error(".crc width=1..32 poly=<value> [init=ones] [xorout=1] [res=<value>]")
        self.cfg["crc_cfg"] = (width - 1) | (kv.get("init") == "ones") << 5 | (kv.get("xorout") == "1") << 6
        # CRC_POLY and CRC_RES are MSB-aligned (ISA.md, PAU): the directive's values are not
        self.cfg["crc_poly"] = at.int(kv["poly"]) << (32 - width) & 0xFFFFFFFF
        self.cfg["crc_res"] = at.int(kv.get("res", "0")) << (32 - width) & 0xFFFFFFFF

    def d_wrap_target(self, d, args, at):
        self.cfg["wrap_bottom"] = len(self.lines)

    def d_wrap(self, d, args, at):
        self.cfg["wrap_top"] = max(0, len(self.lines) - 1)

    def d_word(self, d, args, at):
        if not args:
            raise at.error(".word requires a value argument")
        self.word(" ".join([d, *args]), at)

    # Pass 2

    def finish(self) -> Program:
        # JMP conditions take their slots first, in program order: a WAIT can use either polarity
        for text, at, _, _ in self.lines:
            tokens = _split(text)
            if tokens and tokens[0].lower() == "jmp" and len(tokens) > 2 and tokens[-1].lower() not in ("@t", "@t+") and not (
                    len(tokens) == 3 and tokens[1].lower() in JMP_PLAIN):
                c, _, pin = _parse_cond(tokens[1:-1], at)
                if c is not None:
                    self.conds.slot_for(c, False, at, pin)
        words = [self.encode(text, at, ck, u) for text, at, ck, u in self.lines]
        if self.start is not None:
            label, at = self.start
            if label not in self.labels:
                raise at.error(f"Unknown label '{label}'")
            self.cfg["start"] = self.labels[label]
        self.cfg.setdefault("wrap_bottom", 0)
        self.cfg.setdefault("wrap_top", max(0, len(self.lines) - 1))
        prog = Program(words, name=self.name, cond_cfg=self.conds.cfg, pin_slot=self.conds.pin_slot,
                       **self.cfg)
        prog.lines = [(at.line_num, text) for text, at, _, _ in self.lines]   # each word's source
        if self.certify is not None:
            certified(prog, *self.certify)
        return prog

    def encode(self, text: str, at: _At, clock: Fraction, unit: int) -> int:
        if text.startswith(".word "):
            return at.int(text.split()[1]) & 0xFFFF
        tokens = _split(text)
        if not tokens:
            raise at.error("Empty instruction line")
        low = [t.lower() for t in tokens]
        if any(t in ("@t", "@t+") for t in low[:-1]):
            raise at.error("@t must be the final token")
        at_t = 3 if low[-1] == "@t+" else (2 if low[-1] == "@t" else 0)
        if at_t:
            tokens = tokens[:-1]
            if not tokens:
                raise at.error("Empty instruction line")
        mnem, args = tokens[0].lower(), tokens[1:]
        if mnem not in self.MNEMONICS:
            raise at.error(f"Unknown instruction mnemonic: '{mnem}'")
        if at_t and mnem not in ("set", "in", "out"):
            raise at.error(f"@t is not valid on {mnem.upper()}")
        return self.MNEMONICS[mnem](self, mnem, args, at, at_t, clock, unit)

    def i_nop(self, mnem, args, at, at_t, clock, unit):
        if args:
            raise at.error("NOP takes no arguments")
        return NOP_WORD

    def i_jmp(self, mnem, args, at, at_t, clock, unit):
        if not args:
            raise at.error("JMP expects: jmp [condition,] target")
        tok = args[-1].lower()
        target = self.labels[tok] if tok in self.labels else at.int(args[-1])
        if not 0 <= target < IMEM_WORDS:
            raise at.error(f"JMP target out of range (0-{IMEM_WORDS - 1}): {target}")
        cond = args[:-1]
        key = cond[0].lower() if len(cond) == 1 else ("" if not cond else None)
        if key in JMP_PLAIN:
            code = JMP_PLAIN[key]
        else:
            c, slot, pin = _parse_cond(cond, at)
            if c is not None:
                slot, inverted = self.conds.slot_for(c, False, at, pin)
                if inverted:
                    raise at.error("`pin` used with both polarities in JMP")
            code = 4 + slot
        return OP_JMP << 13 | code << 10 | target

    def i_time(self, mnem, args, at, at_t, clock, unit):
        low = [a.lower() for a in args]
        if low in (["x"], ["y"], ["x", "now"], ["y", "now"]):
            dest = int(low[0] == "y")
            ref = int(len(low) == 2)
            return OP_TIME << 13 | 6 << 10 | ref << 7 | dest << 3
        if low == ["now"]:
            op, d_tok = 2, "0"
        elif low == ["event"]:
            op, d_tok = 3, "0"
        elif len(low) == 2 and low[0] == "+":
            op, d_tok = 0, args[1]
        elif len(low) == 2 and low[0] == "-":
            op, d_tok = 1, args[1]
        elif len(low) == 3 and low[0] == "now" and low[1] == "+":
            op, d_tok = 2, args[2]
        elif len(low) == 3 and low[0] == "event" and low[1] == "+":
            op, d_tok = 3, args[2]
        elif len(low) == 5 and low[:4] == ["at", "least", "now", "+"]:
            op, d_tok = 4, args[4]
        elif len(low) == 2 and low[0] == "half":
            op, d_tok = 5, args[1]
        elif len(low) == 2 and low[0] == "step":
            op, d_tok = 7, args[1]
        else:
            raise at.error(f"Invalid TIME syntax: 'time {' '.join(args)}'")
        dl = d_tok.lower()
        if dl in TIME_SRC:
            return OP_TIME << 13 | op << 10 | TIME_SRC[dl]
        imm = self._dur_units(d_tok, 0, 511, at, clock, unit)
        if imm is None:
            imm = at.int_in(d_tok, 0, 511, "TIME immediate out of range (0-511): {}")
        return OP_TIME << 13 | op << 10 | 1 << 9 | imm

    def i_in_out(self, mnem, args, at, at_t, clock, unit):
        auto = 0
        if args and args[-1].lower() == "auto":
            auto, args = 1, args[:-1]
        if len(args) != 2:
            raise at.error(f"{mnem.upper()} requires: {mnem} <operand>, <count> [auto] [@t]")
        table = IN_SRC if mnem == "in" else OUT_DEST
        name = args[0].lower()
        if name not in table:
            raise at.error(f"Invalid {mnem.upper()} operand: '{name}'")
        if at_t and (name != "pins" if mnem == "in" else name not in ("pins", "pindirs")):
            raise at.error(f"@t is not valid on {mnem.upper()} {name}")
        count = at.int_in(args[1], 1, 16, f"{mnem.upper()} bit count out of range (1-16): {{}}")
        op = OP_IN if mnem == "in" else OP_OUT
        return op << 13 | at_t << 11 | table[name] << 5 | auto << 4 | (count & 0xF)

    def i_alu(self, mnem, args, at, at_t, clock, unit):
        if mnem == "not":
            if len(args) != 1:
                raise at.error("NOT syntax: not <dest>")
            mnem, args = "xnor", [args[0], "null"]
        if len(args) != 2:
            raise at.error(f"{mnem} syntax: {mnem} <dest>, <src>")
        dest, src = args[0].lower(), args[1].lower()
        if dest not in ALU_DEST:
            raise at.error(f"Invalid ALU destination: '{dest}'")
        if src not in ALU_SRC:
            raise at.error(f"Invalid ALU source: '{src}'")
        op = ALU_OPS.index(mnem)
        return OP_ALU << 13 | op << 10 | ALU_DEST[dest] << 5 | ALU_SRC[src]

    def i_wait(self, mnem, args, at, at_t, clock, unit):
        low = [a.lower() for a in args]
        if low == ["until", "t"]:
            return OP_WAIT << 13
        if low and low[0] == "event":
            if len(low) < 2 or low[1] not in WAIT_CH:
                raise at.error("WAIT EVENT expects: wait event a|b|any [until t | after t]")
            tail = low[2:]
            if tail == []:
                u, after = 0, 0
            elif tail == ["until", "t"]:
                u, after = 1, 0
            elif tail == ["after", "t"]:
                u, after = 0, 1
            else:
                raise at.error("WAIT EVENT expects: wait event a|b|any [until t | after t]")
            return OP_WAIT << 13 | u << 12 | 1 << 10 | WAIT_CH[low[1]] << 8 | after << 7
        if len(args) < 2:
            raise at.error("WAIT expects: wait until t | wait event a|b|any ... | wait <0|1> <cond> [until t]")
        pol = WAIT_POLARITY.get(low[0])
        if pol is None:
            raise at.error(f"Invalid WAIT polarity: '{low[0]}'")
        rest, u = args[1:], 0
        if len(rest) >= 2 and [t.lower() for t in rest[-2:]] == ["until", "t"]:
            u, rest = 1, rest[:-2]
        c, slot, pin = _parse_cond(rest, at)
        if c is not None:
            slot, inverted = self.conds.slot_for(c & 0x7F, True, at, pin)
            pol ^= inverted ^ (c >> 7)
        return OP_WAIT << 13 | u << 12 | 2 << 10 | pol << 7 | slot

    def i_irq(self, mnem, args, at, at_t, clock, unit):
        bits, idx = 0, None
        for a in args:
            al = a.lower()
            if al in ("clear", "clr"):
                bits |= 1 << 5
            elif al in ("wait", "stall"):
                bits |= 1 << 4
            elif al in ("peer", "peersm", "peer_sm"):
                bits |= 1 << 3
            elif al in ("set", "cont", "nowait", "local"):
                pass
            elif idx is None:
                idx = at.int(a)
            else:
                raise at.error(f"Unexpected extra argument in IRQ: '{a}'")
        if idx is None or not 0 <= idx <= 7:
            raise at.error("IRQ instruction requires an IRQ index (0-7)")
        return OP_CTRL << 13 | CT_IRQ << 6 | bits | idx

    def i_fifo(self, mnem, args, at, at_t, clock, unit):
        is_pull, block, ifcond = int(mnem == "pull"), 1, 0
        for a in args:
            al = a.lower()
            if al in ("block", "blocking"):
                block = 1
            elif al in ("noblock", "nonblock", "nonblocking"):
                block = 0
            elif al in ("ifcond", "cond") or al in (("ifempty", "if_empty") if is_pull else ("iffull", "if_full")):
                ifcond = 1
            else:
                raise at.error(f"Invalid argument for {mnem}: '{a}'")
        return OP_CTRL << 13 | CT_FIFO << 6 | is_pull << 5 | block << 4 | ifcond << 3

    def i_flush(self, mnem, args, at, at_t, clock, unit):
        if not args:
            raise at.error("FLUSH requires at least one of: writes, a, b")
        mask = 0
        for a in args:
            al = a.lower()
            if al not in FLUSH_FLAGS:
                raise at.error(f"Invalid FLUSH target: '{a}'")
            mask |= FLUSH_FLAGS[al]
        return OP_CTRL << 13 | CT_FLUSH << 6 | mask

    def i_pau(self, mnem, args, at, at_t, clock, unit):
        action = args[0].lower() if args else ""
        count = 0
        if action == "crc_feed" and len(args) == 2:
            count = at.int_in(args[1], 1, 16, "CRC feed count out of range (1-16)")
        elif action not in PAU_ACTIONS or len(args) != 1:
            raise at.error(f"PAU action: one of {list(PAU_ACTIONS)}; crc_feed takes a count")
        return OP_CTRL << 13 | CT_PAU << 6 | PAU_ACTIONS[action] << 4 | (count & 0xF)

    def i_set(self, mnem, args, at, at_t, clock, unit):
        if len(args) < 2:
            raise at.error("SET requires: set <dest>, <val> [@t]")
        dest = args[0].lower()
        if dest not in SET_DEST:
            raise at.error(f"Invalid SET destination: '{dest}'")
        if at_t and dest not in ("pins", "pindirs", "pau_ctl"):
            raise at.error(f"@t is not valid on SET {dest}")
        if dest == "pau_ctl":                       # flags or a number, joined by |
            val = 0
            for part in "".join(args[1:]).lower().split("|"):
                val |= PAU_CTL_FLAGS[part] if part in PAU_CTL_FLAGS else at.int(part)
        else:
            if len(args) != 2:
                raise at.error("SET requires: set <dest>, <val> [@t]")
            tok = args[1].lower()
            val = self.labels[tok] if tok in self.labels else at.int(args[1])
        if not 0 <= val <= 255:
            raise at.error(f"SET value out of range (0-255): {val}")
        return OP_SET << 13 | at_t << 11 | SET_DEST[dest] << 8 | val

    DIRECTIVES = {
        ".program": d_program, ".clock": d_clock, ".unit": d_unit,
        ".tick_a": d_tick, ".tick_b": d_tick, ".timed_out": d_timed_out,
        **dict.fromkeys(PIN_LISTS, d_pin_list), **dict.fromkeys(BASE_PINS, d_base),
        ".shift_in": d_shift, ".shift_out": d_shift, ".x": d_preset, ".y": d_preset,
        ".start": d_start, ".fifo_split": d_fifo_split, ".strict": d_strict, ".certify": d_certify,
        ".push_thresh": d_thresh, ".pull_thresh": d_thresh,
        **dict.fromkeys((f".cond{s}" for s in range(4)), d_cond), ".pau": d_pau, ".crc": d_crc,
        ".wrap_target": d_wrap_target, ".wrap": d_wrap, ".word": d_word,
    }
    MNEMONICS = {
        "nop": i_nop, "jmp": i_jmp, "time": i_time, "in": i_in_out, "out": i_in_out,
        **dict.fromkeys(ALU_OPS + ["not"], i_alu), "wait": i_wait, "irq": i_irq,
        "push": i_fifo, "pull": i_fifo, "flush": i_flush, "pau": i_pau, "set": i_set,
    }


def certified(prog: Program, slots: int, at: _At | None = None) -> None:
    """Raise AssemblerError at the first instruction cert.py cannot prove on time when the SM
    issues in `slots` of every 4 clocks (ISA.md, Multiple state machines)."""
    from cert import certify                     # cert.py imports this module
    c = certify(prog, slots=slots)
    if c.ok:
        return
    pc, line_num, text, bound = c.failures[0]
    why = ("a jump to a computed address" if bound is None else
           "no bound on T - now" if bound == float("-inf") else f"T - now may be {bound} ticks")
    raise AssemblerError(f"not certified on time at {slots} slot(s) of 4: {why} "
                         f"(needs 512 ticks; cert.py)", line_num, text)


def assemble(source_code: str) -> Program:
    """Assemble source code text into a Program (list of 16-bit words, max 256)."""
    a = _Assembler()
    for line_num, raw in enumerate(source_code.splitlines(), 1):
        a.line(line_num, raw)
    return a.finish()


def main() -> None:
    """CLI entry point for asm.py."""
    parser = argparse.ArgumentParser(description="Ticksplitter Assembler (ISA v1)")
    parser.add_argument("input", help="Source assembly file (.asm)")
    parser.add_argument("-o", "--output", help="Output binary file (.bin)")
    parser.add_argument("--certify", type=int, choices=(1, 2, 4),
                        help="refuse a program not certified on time at this many issue slots of 4")
    args = parser.parse_args()

    with open(args.input, "r", encoding="utf-8") as f:
        src = f.read()
    try:
        words = assemble(src)
        if args.certify:
            certified(words, args.certify)
    except AssemblerError as e:
        sys.stderr.write(f"Assembly Error: {e}\n")
        sys.exit(1)

    out_path = args.output or args.input.rsplit(".", 1)[0] + ".bin"
    with open(out_path, "wb") as f:
        f.write(words.to_bytes())
    print(f"Assembled {len(words)} instructions to {out_path}")
    for s, c in enumerate(words.config()["cond_cfg"]):
        print(f"  cond{s} = 0x{c:02x}  {cond_text(c)}")


if __name__ == "__main__":
    main()
