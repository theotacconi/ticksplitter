import sys
from pathlib import Path
R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "test" / "shared")); sys.path.insert(0, str(R / "sim" / "model"))
GAPS = [float(g) for g in sys.argv[1].split(",")]; N = int(sys.argv[2])
from bench import Bench, EdgeScript
A, B = 5, 4
for gap in GAPS:
  for delay in (0, 300, -255):
    bench = Bench(n_sm=1, pullups=1 << A | 1 << B)
    bench.load(0, (R / "programs/skew/skew.asm").read_text())
    t, level, steps, want = 4000 * 256, 1, [(0, {A: 1, B: 1})], []
    for _ in range(N):
        t += int(gap * 256)
        level ^= 1
        steps += [(t, {A: level}), (t + delay, {B: level})]
        want.append(level << 15 | (delay + 255))
    bench.add(EdgeScript(steps))
    bench.start(1)
    bench.run(t // 256 + 400)
    got = bench.received[0]
    bad = sum(1 for g, w in zip(got, want) if abs((g & 0x7fff) - (w & 0x7fff)) > 1 or g >> 15 != w >> 15)
    print(gap, delay, "overrun", bench.chip.sms[0].overrun, "got", len(got), "want", len(want), "bad", bad, bench.errors()[:2])
