#!/usr/bin/env python3
"""pool.py - the held-out round's pool (PREREG.md, Pool): sigrok's decoders that read logic
channels, less the rules' exclusions, one per line, sorted.

    python3 flex/pool.py [decoders directory] > flex/pool.txt
"""
import ast
import sys
from pathlib import Path

DECODERS = Path(sys.argv[1] if len(sys.argv) > 1 else "/usr/share/libsigrokdecode/decoders")
# PREREG.md, Pool: (a) a program already implements it, (b) no message between devices,
# (c) more than 8 pins or a processor's bus
DONE = {"can", "dali", "graycode", "i2c", "i2s", "ir_nec", "jtag", "onewire_link", "ps2",
        "rgb_led_ws281x", "sdcard_sd", "spi", "swd", "uart", "usb_signalling"}
NO_MESSAGE = {"counter", "guess_bitrate", "jitter", "ook", "parallel", "pwm", "seven_segment",
              "signature", "stepper_motor", "timing"}
TOO_WIDE = {"gpib", "ieee488", "lpc", "mcs48", "z80"}


def reads_logic(pd: Path) -> bool:
    for node in ast.walk(ast.parse(pd.read_text())):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "inputs":
            return ast.literal_eval(node.value) == ["logic"]
    return False


logic = {d.name for d in DECODERS.iterdir() if (d / "pd.py").exists() and reads_logic(d / "pd.py")}
assert DONE | NO_MESSAGE | TOO_WIDE <= logic, (DONE | NO_MESSAGE | TOO_WIDE) - logic
print("\n".join(sorted(logic - DONE - NO_MESSAGE - TOO_WIDE)))
