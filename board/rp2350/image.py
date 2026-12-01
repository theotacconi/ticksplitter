#!/usr/bin/env python3
"""image.py - Build JSON SPI-load images for the RP2350 MicroPython driver.

Records the exact SPI transactions Host.load sends for an assembled program so the RP2350
can load programs without running the assembler.

    python3 board/rp2350/image.py programs/skew/skew.asm tick_pins=0x1415 -o skew.json
    python3 board/rp2350/image.py --all     # images/: three demos, selftest_<pin>, release
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for d in (ROOT / "sim" / "model", ROOT / "programs" / "selftest", ROOT / "board"):
    if str(d) not in sys.path:
        sys.path.insert(0, str(d))

from asm import assemble                                 # noqa: E402
from chip import Chip                                    # noqa: E402
from host import Host                                    # noqa: E402
from loopback import release                             # noqa: E402
from selftest import BIDIR, for_pin                      # noqa: E402

IMAGES_DIR = HERE / "images"
DEFAULT_PROGRAMS = (
    ROOT / "programs" / "skew" / "skew.asm",
    ROOT / "programs" / "logic" / "edges.asm",
    ROOT / "programs" / "uart" / "uart_tx.asm",
)


class _Recorder:
    """Wrap a model Chip, recording each SPI transaction as [header, *words]."""

    def __init__(self, chip: Chip) -> None:
        self.chip = chip
        self.txns: list[list[int]] = []

    def spi(self, hdr: int, words: Sequence[int] = ()) -> list[int]:
        self.txns.append([hdr & 0xFFFF, *(w & 0xFFFF for w in words)])
        return self.chip.spi(hdr, words)


def build_image(source: str, **fields: int) -> list[list[int]]:
    """Return the SPI transactions Host.load(0, assemble(source), **fields) sends."""
    rec = _Recorder(Chip(n_sm=1))
    Host(rec).load(0, assemble(source), **fields)
    return rec.txns


def write_image(path: Path, txns: list[list[int]]) -> None:
    """Write a program image's SPI transactions to `path` as JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = ",\n  ".join(json.dumps(t) for t in txns)
    path.write_text(f"[\n  {body}\n]\n" if body else "[]\n")


def parse_fields(items: Sequence[str]) -> dict[str, int]:
    """Parse `field=value` arguments with integer values (0x.. allowed)."""
    fields: dict[str, int] = {}
    for item in items:
        if "=" not in item:
            raise ValueError(f"expected field=value, got {item!r}")
        name, value = item.split("=", 1)
        fields[name] = int(value, 0)
    return fields


def make_images(out_dir: Path = IMAGES_DIR) -> list[Path]:
    """Build the default JSON images in `out_dir`: the demos, the self-test on each
    bidirectional pin (X preset to 0: the driver writes each run's), and the pins' release."""
    images = {src.stem: build_image(src.read_text()) for src in DEFAULT_PROGRAMS}
    images |= {f"selftest_{pin}": build_image(for_pin(pin)) for pin in BIDIR}
    rec = _Recorder(Chip(n_sm=1))
    release(Host(rec))
    images["release"] = rec.txns
    for name, txns in images.items():
        write_image(out_dir / f"{name}.json", txns)
    return [out_dir / f"{name}.json" for name in images]


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build JSON SPI-load images for the RP2350.")
    ap.add_argument("program", nargs="?", help="assembly source file (.asm)")
    ap.add_argument("fields", nargs="*", help="override fields as field=value (integers)")
    ap.add_argument("-o", "--output", help="output JSON path")
    ap.add_argument("--all", action="store_true", help="write the default images to images/")
    args = ap.parse_args(argv)

    if args.all:
        make_images()
        return 0
    if not args.program or not args.output:
        ap.error("provide <program.asm> -o <name>.json, or --all")
    fields = parse_fields(args.fields)
    txns = build_image(Path(args.program).read_text(), **fields)
    write_image(Path(args.output), txns)
    return 0


if __name__ == "__main__":
    sys.exit(main())
