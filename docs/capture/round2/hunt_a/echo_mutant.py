"""programs/skew/test_skew.py's Echo test against a broken echo.asm: the program hangs after its
first word. The test still passes: zip() stops at the shorter list."""
import sys, tempfile, unittest
from pathlib import Path
R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "programs/skew"))
import test_skew
src = (R / "programs/skew/echo.asm").read_text()
mut = src.replace("    in x, 16 auto\n", "    in x, 16 auto\nhang: jmp hang\n", 1)
assert mut != src
d = Path(tempfile.mkdtemp()); (d / "echo.asm").write_text(mut)
test_skew.HERE = d
unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([test_skew.Echo("test_delays")]))
