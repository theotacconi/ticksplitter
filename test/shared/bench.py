"""bench.py - pin-level test bench around the chip model (sim/model/chip.py).

The chip drives its pins on a timeline in ticks (256 ticks per clock: chip.pins at 256 n, plus
chip.edges_out in [256 n, 256 n + 256)); devices on the board drive or pull them at clock edges
(Device.drive) and optionally at sub-clock instants (Device.edges). Each pin resolves per instant
to one level, which is what the chip and the devices see. A pin without a bidirectional pad has
two wires: the devices see the chip's output pad and drive its input pad. Tests judge a program
only by the levels on the pins and by the data it exchanges with the host.

    bench = Bench(pullups=0b11)
    bench.load(0, source, set_base=0)      # the program's configuration, set_base overridden
    dev = bench.add(SomeDevice(...))
    bench.start(0b01)
    bench.run(1000, until=lambda: ...)

Each clock n: the bench resolves all pin changes in [256 n, 256 n + 256) from the chip's pad
changes, the device drives set at clock n - 1 (applying from instant 256 n, so a device answers
one clock after what it sees), and any sub-clock device edges in [256 n, 256 n + 256). trace gets
the levels at 256 n, devices tick on them, chip.pin_in gets the input-pad levels at 256 n and
chip.edges_in gets the input-pad changes in (256 (n - 1), 256 n], then the chip steps.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "sim" / "model"))
from asm import assemble          # noqa: E402
from chip import OP_REG_WR, OP_RX_POP, OP_TX_PUSH, Chip     # noqa: E402
from host import Host             # noqa: E402


class Device:
    """Something on the board. `drive` maps pin -> level it drives (open-drain devices only
    ever drive 0); `edges` collects optional sub-clock drives (instant, pin, level or None)
    appended during tick(n) for instants in [256 (n + 1), 256 (n + 2)) (None releases);
    `errors` collects protocol violations it observed."""

    def __init__(self) -> None:
        self.drive: dict[int, int] = {}
        self.edges: list[tuple[int, int, int | None]] = []
        self.errors: list[str] = []

    def tick(self, t: int, levels: int) -> None:
        """See the pin levels of clock t (instant 256 * t); update self.drive / self.edges
        for clock t + 1."""

    def error(self, t: int, msg: str) -> None:
        self.errors.append(f"t={t}: {msg}")


class Script(Device):
    """Drives pins from a list of (clock, {pin: level or None}); None releases the pin."""

    def __init__(self, steps):
        super().__init__()
        self.steps = sorted(steps, key=lambda s: s[0])
        self.tick(-1, 0)                                  # levels of clock 0

    def tick(self, t, levels):
        while self.steps and self.steps[0][0] <= t + 1:
            for pin, lv in self.steps.pop(0)[1].items():
                if lv is None:
                    self.drive.pop(pin, None)
                else:
                    self.drive[pin] = lv


class EdgeScript(Device):
    """Drives pins from a list of (instant, {pin: level or None}) in ticks; None releases."""

    def __init__(self, steps):
        super().__init__()
        self.steps = sorted(steps, key=lambda s: s[0])
        self.tick(-1, 0)                                  # clock 0: [0, 256)

    def tick(self, t, levels):
        start, end = 256 * (t + 1), 256 * (t + 2)
        while self.steps and self.steps[0][0] < end:
            inst, pins = self.steps.pop(0)
            if inst <= start:
                for pin, lv in pins.items():
                    if lv is None:
                        self.drive.pop(pin, None)
                    else:
                        self.drive[pin] = lv
            else:
                for pin, lv in pins.items():
                    self.edges.append((inst, pin, lv))


class Bench:
    """Chip model + devices + host, clocked together on a tick timeline."""

    chip_class = Chip               # test/lockstep/ puts the RTL beside the model
    started: list[int] | None = None    # programs/report.py: the start masks of the test running

    def __init__(self, n_sm: int = 2, pullups: int = 0, host_word_clocks: int = 0) -> None:
        """host_word_clocks: clocks the host needs per FIFO word (an SPI host: about 100);
        0 = one word per clock."""
        self.chip = self.chip_class(n_sm)
        self.host = Host(self.chip)
        self.host_word_clocks = host_word_clocks
        self.pullups = pullups
        self.devices: list[Device] = []
        self.trace: list[int] = []                      # resolved levels at 256 * t, one per clock
        self._pin_ticks: list[list[tuple[int, int]]] = [[] for _ in range(16)]
        self._last_seen: int | None = None
        self._last_in: int | None = None
        self._pending_in: list[tuple[int, int, int]] = []   # (instant, pin, level) in (256*(t-1), 256*t)
        self.contention: list[str] = []
        self.to_send: list[list[int]] = [[] for _ in self.chip.sms]
        self.received: list[list[int]] = [[] for _ in self.chip.sms]
        self.writes: list[tuple[int, int, int]] = []    # register writes for the host
        self.t = 0

    # ------------------------------------------------------------------ setup

    def load(self, sm: int, program, **cfg):
        """Assemble (if text) and load a program into SM `sm` through the host's register
        writes; cfg overrides the program's configuration (host.Host.load)."""
        if isinstance(program, str):
            program = assemble(program)
        self.host.load(sm, program, **cfg)
        return program

    def add(self, device: Device) -> Device:
        self.devices.append(device)
        return device

    def start(self, mask: int = 1) -> None:
        if Bench.started is not None:
            Bench.started.append(mask)
        self.host.start(mask)

    def write(self, sm: int, addr: int, value: int) -> None:
        """A register write by the host (REG_WR): it lands at the end of the next run() clock."""
        self.writes.append((sm, addr, value))

    def send(self, sm: int, words: Sequence[int]) -> None:
        """Queue words for the host to push into the TX FIFO as soon as there is room."""
        self.to_send[sm].extend(w & 0xFFFF for w in words)

    # ------------------------------------------------------------------ running

    def _resolve(self, low: int, high: int, instant: int) -> int:
        """Levels of the 16 pins driven low / high by these masks: any 0 wins (and both is
        contention), an undriven pin has its pull-up."""
        both = low & high
        if both:
            for pin in range(16):
                if both >> pin & 1:
                    self.contention.append(f"t={instant}: pin {pin} driven 0 and 1")
        return ~low & (high | self.pullups) & 0xFFFF

    def _resolve_at(self, instant: int, out: int, oe: int) -> tuple[int, int]:
        """(levels the devices see, levels at the chip's input pads) of the 16 pins at
        `instant`, from chip outputs (out, oe) and every device's current `drive`."""
        dev_low = dev_high = 0
        for d in self.devices:
            for pin, lv in d.drive.items():
                if lv:
                    dev_high |= 1 << pin
                else:
                    dev_low |= 1 << pin
        chip_low, chip_high = oe & ~out, oe & out
        bidir, split = self.chip.pads_bidir, ~self.chip.pads_bidir
        one = self._resolve((dev_low | chip_low) & bidir, (dev_high | chip_high) & bidir, instant) & bidir
        seen = self._resolve(chip_low & split, chip_high & split, instant) & split        # two wires
        chip_in = self._resolve(dev_low & split, dev_high & split, instant) & split
        return one | seen, one | chip_in

    def levels(self) -> tuple[int, int]:
        """(levels the devices see, levels at the chip's input pads) of the 16 pins at the
        current clock."""
        return self._resolve_at(256 * self.t, *self.chip.pins)

    def _resolve_clock(self) -> tuple[int, int, list[tuple[int, int, int]]]:
        """Resolve every pin change in [256 * t, 256 * (t + 1)). Returns (seen_0, in_0,
        edges_in): levels at 256 * t and input-pad changes in (256 * (t - 1), 256 * t] in
        chip.now ticks."""
        t0, t1 = 256 * self.t, 256 * (self.t + 1)
        chip_now = self.chip.now

        chip_sub: dict[int, list[tuple[int, int, int]]] = {}
        for inst, pin, val, p_oe in self.chip.edges_out:
            d = (inst - chip_now) % 0x100000000
            if 0 < d < 256:
                chip_sub.setdefault(t0 + d, []).append((pin, val, p_oe))

        dev_sub: dict[int, list[tuple[Device, int, int | None]]] = {}
        for dev in self.devices:
            if not dev.edges:
                continue
            later = []
            for inst, pin, lv in dev.edges:
                if inst <= t0:
                    if lv is None:
                        dev.drive.pop(pin, None)
                    else:
                        dev.drive[pin] = lv
                elif inst < t1:
                    dev_sub.setdefault(inst, []).append((dev, pin, lv))
                else:
                    later.append((inst, pin, lv))
            dev.edges = later

        out, oe = self.chip.pins
        seen_0, in_0 = self._resolve_at(t0, out, oe)

        edges_in_bench = self._pending_in
        self._pending_in = []
        if self._last_seen is not None:
            diff = seen_0 ^ self._last_seen
            if diff:
                for pin in range(16):
                    if diff >> pin & 1:
                        self._pin_ticks[pin].append((t0, seen_0 >> pin & 1))
        if self._last_in is not None:
            diff_in = in_0 ^ self._last_in
            if diff_in:
                for pin in range(16):
                    if diff_in >> pin & 1:
                        edges_in_bench.append((t0, pin, in_0 >> pin & 1))
        prev_seen, prev_in = seen_0, in_0

        edges_in = [((chip_now + (inst - t0)) % 0x100000000, pin, lv)
                    for inst, pin, lv in edges_in_bench]

        if chip_sub or dev_sub:
            for inst in sorted(chip_sub.keys() | dev_sub.keys()):
                if inst in chip_sub:
                    for pin, val, p_oe in chip_sub[inst]:
                        mask = 1 << pin
                        out = (out & ~mask) | (val << pin)
                        oe = (oe & ~mask) | (p_oe << pin)
                if inst in dev_sub:
                    for dev, pin, lv in dev_sub[inst]:
                        if lv is None:
                            dev.drive.pop(pin, None)
                        else:
                            dev.drive[pin] = lv
                seen_i, in_i = self._resolve_at(inst, out, oe)
                diff = seen_i ^ prev_seen
                if diff:
                    for pin in range(16):
                        if diff >> pin & 1:
                            self._pin_ticks[pin].append((inst, seen_i >> pin & 1))
                diff_in = in_i ^ prev_in
                if diff_in:
                    for pin in range(16):
                        if diff_in >> pin & 1:
                            self._pending_in.append((inst, pin, in_i >> pin & 1))
                prev_seen, prev_in = seen_i, in_i

        self._last_seen, self._last_in = prev_seen, prev_in
        return seen_0, in_0, edges_in

    def run(self, cycles: int, until: Callable[[], bool] | None = None) -> int:
        """Run up to `cycles` clocks, stopping after the clock where until() is true. The host
        makes at most one access a clock (chip.host()): a register write (write()), else an
        RX_POP of a word the OUT register holds, else a TX_PUSH where the IN register is free,
        the SMs taken in turn."""
        for n in range(cycles):
            host_turn = not self.host_word_clocks or self.t % self.host_word_clocks == 0
            access = self._host_access() if host_turn else None
            lv, self.chip.pin_in, self.chip.edges_in = self._resolve_clock()
            self.trace.append(lv)
            for d in self.devices:
                d.tick(self.t, lv)
            if access is None:
                self.chip.step()
            elif access[0] == OP_REG_WR:
                self.chip.host(*access)
                self.writes.pop(0)
            elif access[0] == OP_RX_POP:
                self.received[access[1]].append(self.chip.host(*access))
            else:
                self.chip.host(*access)
                self.to_send[access[1]].pop(0)
            self.t += 1
            if until is not None and until():
                return n + 1
        return cycles

    def _host_access(self) -> tuple[int, int, int, int] | None:
        if self.writes:
            sm, addr, value = self.writes[0]
            return OP_REG_WR, sm, addr, value
        sms = self.chip.sms
        for k in range(len(sms)):
            sm = (self.t + k) % len(sms)
            if sms[sm].rx_out is not None:
                return OP_RX_POP, sm, 0, 0
        for k in range(len(sms)):
            sm = (self.t + k) % len(sms)
            if self.to_send[sm] and sms[sm].tx_room():
                return OP_TX_PUSH, sm, 0, self.to_send[sm][0]
        return None

    # ------------------------------------------------------------------ measurements

    def wave(self, pin: int, start: int = 0, end: int | None = None) -> str:
        """The levels of `pin` as a string of 0 / 1, one character per clock."""
        return "".join(str(lv >> pin & 1) for lv in self.trace[start:end])

    def runs(self, pin: int, start: int = 0, end: int | None = None) -> list[tuple[int, int]]:
        """[(level, clocks)] of consecutive equal levels of `pin`."""
        out: list[tuple[int, int]] = []
        for ch in self.wave(pin, start, end):
            b = int(ch)
            if out and out[-1][0] == b:
                out[-1] = (b, out[-1][1] + 1)
            else:
                out.append((b, 1))
        return out

    def edges(self, pin: int) -> list[tuple[int, int]]:
        """[(clock, new level)] of every change of `pin`."""
        w = self.wave(pin)
        return [(t, int(w[t])) for t in range(1, len(w)) if w[t] != w[t - 1]]

    def ticks(self, pin: int) -> list[tuple[int, int]]:
        """[(instant, level)] of every resolved change of `pin` at exact tick instants."""
        return list(self._pin_ticks[pin])

    def errors(self) -> list[str]:
        """Contention, a timed action issued too late on any SM, and every device's protocol
        errors."""
        late = [f"SM {i}: a timed action issued too late" for i, sm in enumerate(self.chip.sms) if sm.late]
        return self.contention + late + [f"{type(d).__name__}: {e}" for d in self.devices for e in d.errors]
