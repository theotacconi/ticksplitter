#!/usr/bin/env python3
"""The programmer's docs against the assembler: every example row (`instruction` | `0x....`) of
docs/reference.md encodes to the word it shows, and every asm block of MANUAL.md and the reference
assembles.

    python3 -m pytest test/model/test_manual.py -q
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sim" / "model"))
from asm import assemble  # noqa: E402

MANUAL = (ROOT / "MANUAL.md").read_text()
REFERENCE = (ROOT / "docs" / "reference.md").read_text()
ROW = re.compile(r"^\| `(.+?)` \| `0x([0-9A-F]{4})` \|$", re.M)
BLOCK = re.compile(r"^```asm\n(.*?)^```", re.M | re.S)


class Manual(unittest.TestCase):

    def test_encodings(self):
        rows = ROW.findall(REFERENCE)
        self.assertGreater(len(rows), 80)
        for text, word in rows:
            text = text.replace("\\|", "|")
            with self.subTest(text):
                self.assertEqual(list(assemble(text)), [int(word, 16)])

    def test_programs(self):
        blocks = BLOCK.findall(MANUAL) + BLOCK.findall(REFERENCE)
        self.assertGreaterEqual(len(blocks), 5)
        for block in blocks:
            with self.subTest(block.splitlines()[0]):
                assemble(block)


if __name__ == "__main__":
    unittest.main()
