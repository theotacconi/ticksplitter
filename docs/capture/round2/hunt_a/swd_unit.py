import sys
from pathlib import Path
R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "programs/swd")); sys.path.insert(0, str(R / "test" / "shared")); sys.path.insert(0, str(R / "sim" / "model"))
from test_swd import *
for unit in (5, 4, 3):
    bench = Bench()
    bench.load(0, (R / "programs/swd/swd.asm").read_text(), unit=unit)
    target = bench.add(SwdTarget(CLK, DIO, {(0, 0x0): DPIDR}))
    bench.send(0, [request(0, 1, 0x0)] + write(1, 0x4, 0xCAFE1234) + [request(1, 1, 0x4)] + write(0, 0x4, 0x50000000) + [request(0, 1, 0x4)])
    bench.start(1)
    bench.run(8000 * 2 ** max(0, unit - 4))
    clk = [t for t, _ in bench.ticks(CLK)]
    halves = sorted(set(b - a for a, b in zip(clk, clk[1:])))
    print("unit", unit, "late", bench.chip.sms[0].late, "errors", bench.errors()[:2], "log ok", target.log == [("r", 0, 0x0, DPIDR), ("w", 1, 0x4, 0xCAFE1234), ("r", 1, 0x4, 0xCAFE1234), ("w", 0, 0x4, 0x50000000), ("r", 0, 0x4, 0x50000000)], "halves", halves[:4])
