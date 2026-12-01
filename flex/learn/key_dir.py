#!/usr/bin/env python3
"""key_dir.py - the key writer's directory (PREREG.md, Key): the drawn recordings, each in its
sigrok-dumps directory with every README on its path, and FAMILIES.md, learn.py's documentation
of its four families (its module docstring); nothing else.

    python3 flex/learn/key_dir.py <sigrok-dumps> <out dir> <drawn path> ...
"""
import ast
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
dumps, out = Path(sys.argv[1]), Path(sys.argv[2])
for rel in sys.argv[3:]:
    src = dumps / rel
    dst = out / "recordings" / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(src, dst)
    for d in [src.parent, *src.parent.parents]:          # READMEs from the file's directory up
        if d == dumps.parent:
            break
        for r in d.glob("README*"):
            t = out / "recordings" / r.relative_to(dumps)
            t.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(r, t)
doc = ast.get_docstring(ast.parse((ROOT / "sim/learn/learn.py").read_text()))
(out / "FAMILIES.md").write_text("# The four families (learn.py's documentation)\n\n" + doc + "\n")
