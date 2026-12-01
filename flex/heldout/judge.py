"""judge.py - what every hidden test of the held-out round shares (PREREG.md, Hidden tests): the
solver's program on the chip model in the Tiny Tapeout configuration, the pins recorded at their
tick instants for sigrok's decoders, and the checks every program must pass whatever its protocol.

    from judge import Judge
    j = Judge(program_text)                     # one SM, the TT chip's pins
    j.bench.add(SomeDevice(...)); j.send([...]); j.run(clocks)
    rows = j.decode({"sda": 0, "scl": 1}, "i2c", "i2c=data-write")
    j.check_clean()                             # late, overrun, hazards, contention, pads
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "test" / "shared"), str(ROOT / "sim" / "model")]
from bench import Bench           # noqa: E402
from chip import Chip             # noqa: E402

CLOCK_HZ = 50e6
OUT_PADS = set(range(8)) | set(range(10, 16))      # HOST.md, Pins: 8, 9 are the host's
IN_PADS = set(range(8)) | set(range(11, 16))


class JudgeError(AssertionError):
    pass


class Judge:
    def __init__(self, program: str, pullups: int = 0, **cfg) -> None:
        Chip.hazards.clear()
        self.bench = Bench(n_sm=1, pullups=pullups)
        self.program = self.bench.load(0, program, **cfg)

    def send(self, words) -> None:
        self.bench.send(0, words)

    def run(self, clocks: int, until=None) -> int:
        if self.bench.t == 0:
            self.bench.start(1)
        return self.bench.run(clocks, until=until)

    @property
    def received(self) -> list[int]:
        return self.bench.received[0]

    def edges(self, pin: int) -> list[tuple[int, int]]:
        """(instant in ticks, level) of every change of `pin`."""
        return self.bench.ticks(pin)

    def check_clean(self, driven: set[int] | None = None) -> None:
        """No late timed action, no event overrun, no placer hazard, no contention or device
        error, and the chip drives only pins with an output pad (or those in `driven`)."""
        sm = self.bench.chip.sms[0]
        problems = list(self.bench.errors())
        if sm.overrun:
            problems.append("a timed input's event queue overran")
        if +Chip.hazards:
            problems.append(f"placer hazards {dict(+Chip.hazards)}")
        for p in range(16):
            if p not in OUT_PADS and len(self.bench.ticks(p)) > 1 and p not in (driven or set()):
                problems.append(f"pin {p} changes but has no output pad on the chip")
        if problems:
            raise JudgeError("; ".join(problems))

    def session(self, path: Path, pins: dict[str, int], per_clock: int = 16) -> None:
        """A sigrok session file of `pins` (channel name -> pin) at per_clock samples a clock,
        from the pins' changes at their tick instants."""
        rate = int(CLOCK_HZ * per_clock)
        n = self.bench.t * per_clock
        data = bytearray(n)
        for k, (name, pin) in enumerate(pins.items()):
            changes = self.bench.ticks(pin)
            level = self.bench.trace[0] >> pin & 1 if self.bench.trace else 0
            if changes and changes[0][0] <= 0:
                level = changes[0][1]
            i, last = 0, 0
            for t, lv in changes:
                s = min(n, max(0, t * per_clock // 256))
                if level:
                    for j in range(last, s):
                        data[j] |= 1 << k
                last, level = s, lv
            if level:
                for j in range(last, n):
                    data[j] |= 1 << k
        meta = ["[global]", "sigrok version=0.5.2", "", "[device 1]", "capturefile=logic-1",
                f"total probes={len(pins)}", f"samplerate={rate} Hz", "total analog=0",
                *(f"probe{k + 1}={n}" for k, n in enumerate(pins)), "unitsize=1", ""]
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("version", "2")
            z.writestr("metadata", "\n".join(meta))
            z.writestr("logic-1-1", bytes(data))

    def decode(self, pins: dict[str, int], decoder: str, annotations: str,
               per_clock: int = 16, keep: Path | None = None) -> list[tuple[float, float, str]]:
        """sigrok's decoder stack on the recorded pins: (start, end in clocks, text) of each
        annotation asked for. The first decoder's channels are named as in `pins`."""
        cli = shutil.which("sigrok-cli")
        if cli is None:
            raise JudgeError("sigrok-cli not found")
        name, *opts = decoder.split(",")[0].split(":")
        stack = [":".join([name, *(f"{c}={c}" for c in pins), *opts])] + decoder.split(",")[1:]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "pins.sr"
            self.session(path, pins, per_clock)
            if keep:
                shutil.copy(path, keep)
            env = {**os.environ, "PYTHONWARNINGS": "ignore::SyntaxWarning"}
            run = subprocess.run([cli, "-i", str(path), "-P", ",".join(stack), "-A", annotations,
                                  "--protocol-decoder-samplenum"], capture_output=True, text=True,
                                 env=env, check=False)
        if run.returncode or run.stderr.strip():
            raise JudgeError(f"sigrok-cli {decoder}: {run.stderr.strip() or run.returncode}")
        rows = []
        for line in run.stdout.splitlines():
            span, _, text = line.partition(" ")
            a, _, b = span.partition("-")
            rows.append((int(a) / per_clock, int(b) / per_clock,
                         text.split(": ", 1)[1] if ": " in text else text))
        return rows
