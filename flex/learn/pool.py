#!/usr/bin/env python3
"""pool.py - the learner's blind round's pool (PREREG.md, Pool): every recording (.sr) in the
listed directories of sigrok-dumps at COMMIT, with its sha256, one per line, sorted.

    git clone https://github.com/sigrokproject/sigrok-dumps && git -C sigrok-dumps checkout <COMMIT>
    python3 flex/learn/pool.py sigrok-dumps > flex/learn/pool.txt
"""
import hashlib
import sys
from pathlib import Path

COMMIT = "0ad13477abc959d37fc9a5acbd23901c371c9c76"
DIRS = ("am230x", "avr_pdi", "caliper", "cec", "dcc", "dcf77", "flexray", "mdio", "microwire",
        "miller", "onewire", "pjon", "sae-j1850", "sdq", "sent", "spdif", "swim",
        "usb_power_delivery", "wiegand")

root = Path(sys.argv[1])
for path in sorted(p for d in DIRS for p in (root / d).rglob("*.sr")):
    print(path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest())
