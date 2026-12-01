import sys, random
from pathlib import Path
R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "test" / "shared")); sys.path.insert(0, str(R / "sim" / "model"))
from bench import Bench, EdgeScript
for gap in (12.0, 13.0):
    for mode in ("same", "alt", "rand"):
        rnd = random.Random(1)
        edges, t, lv = [], 30 * 256, [0, 0]
        for k in range(300):
            t += int(gap * 256)
            p = 0 if mode == "same" else (k & 1 if mode == "alt" else rnd.randrange(2))
            lv[p] ^= 1
            edges.append((t, p, lv[p]))
        bench = Bench()
        bench.load(0, (R / "programs/logic/edges2.asm").read_text())
        bench.add(EdgeScript([(0, {0: 0, 1: 0})] + [(e, {p: v}) for e, p, v in edges]))
        bench.start(1)
        bench.run(edges[-1][0] // 256 + 40)
        words = bench.received[0]
        ok = [(w >> 1 & 1, w & 1) for w in words] == [(p, v) for _, p, v in edges]
        print("edges2", gap, mode, "overrun", bench.chip.sms[0].overrun, len(words), ok)
