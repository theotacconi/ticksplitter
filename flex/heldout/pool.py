#!/usr/bin/env python3
"""pool.py - the held-out round's pool (PREREG.md, Pool): sigrok's protocol decoders, as the dev
container installs them (Ubuntu 24.04's libsigrokdecode4 0.5.3-4build3), minus the rules' cuts.
One line a decoder: its id, the sha256 of its pd.py, its long name; sorted by id.

    scripts/dev.sh python3 flex/heldout/pool.py > flex/heldout/pool.txt
"""
import ast
import hashlib
import sys
import warnings
from pathlib import Path

DECODERS = Path(sys.argv[1] if len(sys.argv) > 1 else "/usr/share/libsigrokdecode/decoders")
PINS = 13              # the Tiny Tapeout chip's pin positions with a pad (HOST.md, Pins)
CUT = {
    # measurement and analysis tools, not protocols
    "counter": "tool", "guess_bitrate": "tool", "jitter": "tool", "timing": "tool",
    "pwm": "tool", "signature": "tool",
    # a processor's own bus, or levels with no protocol in time
    "z80": "cpu bus", "mcs48": "cpu bus", "parallel": "no protocol", "seven_segment": "no protocol",
    # the standard's clock is above 25 MHz, the fastest square wave a 50 MHz chip drives
    "lpc": "rate",
    # a Ticksplitter program already speaks it (programs/)
    "can": "done", "dali": "done", "i2c": "done", "i2s": "done", "ir_nec": "done", "jtag": "done",
    "onewire_link": "done", "ps2": "done", "spi": "done", "swd": "done", "uart": "done",
    "usb_signalling": "done", "rgb_led_ws281x": "done", "graycode": "done",
}


def attrs(pd: Path) -> dict:
    """The Decoder class's literal attributes (inputs, channels, longname)."""
    with warnings.catch_warnings():          # some decoders have invalid escapes in strings
        warnings.simplefilter("ignore")
        tree = ast.parse(pd.read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Decoder")
    out = {}
    for n in cls.body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name):
            try:
                out[n.targets[0].id] = ast.literal_eval(n.value)
            except ValueError:
                pass
    return out


for d in sorted(p for p in DECODERS.iterdir() if (p / "pd.py").is_file()):
    a = attrs(d / "pd.py")
    if a.get("inputs") != ["logic"] or d.name in CUT or len(a.get("channels", ())) > PINS:
        continue
    print(d.name, hashlib.sha256((d / "pd.py").read_bytes()).hexdigest(), a.get("longname", ""))
