#!/usr/bin/env python3
"""line_plots.py - the delay lines' figures, from the routed SDFs (test/gl_sdf/, fetched by
test/gl_sdf.py) through monte_carlo.py's Lines:

- docs/figures/line_inl.svg: INL and DNL of a timed output (placer taps 0..511) and of a timed
  input (its 226 latches), the nominal chip, in each corner; channel 0, rising edges.
- docs/figures/line_mc.svg: over chips with mismatch (every line cell arc scaled by
  1 + N(0, 5 %)), per corner, the distributions of the outputs' INL, the inputs' INL and a placed
  edge's error once calibrated (one G, a latency per output and polarity): one value per output
  or input and polarity, four a chip.

    python3 test/timing/line_plots.py [chips]          # 1000 by default, ~5 min a corner
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

from monte_carlo import Lines, fit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "docs"))
from figures import BG, BLUE, BORDER, DIM, MONO, MUTED, PURPLE, TEXT, YELLOW, line, rect, text  # noqa: E402

CORNERS = (("fast", BLUE), ("typ", YELLOW), ("slow", PURPLE))
SIGMA = 0.05


def svg(w: int, h: int, desc: str, parts: list[str]) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'role="img" aria-label="{desc}" font-family="{MONO}">\n'
            + rect(0.5, 0.5, w - 1, h - 1, BG, BORDER, rx=8) + "\n" + "\n".join(parts) + "\n</svg>\n")


def panel(x0, y0, w, h, xr, xticks, yr, yticks, xlabel, ylabel, series) -> list[str]:
    """Axes at (x0, y0) of w x h, grid at the ticks, each series a polyline [(color, points)]."""
    def X(v):
        return x0 + (v - xr[0]) / (xr[1] - xr[0]) * w

    def Y(v):
        return y0 + h - (v - yr[0]) / (yr[1] - yr[0]) * h
    out = []
    for v in yticks:
        out.append(line(x0, Y(v), x0 + w, Y(v), DIM, 1, opacity=0.6))
        out.append(text(x0 - 6, Y(v) + 3.5, f"{v:g}", MUTED, 10, "end"))
    for v in xticks:
        out.append(text(X(v), y0 + h + 14, f"{v:g}", MUTED, 10, "middle"))
    out.append(line(x0, Y(0) if yr[0] < 0 < yr[1] else y0 + h, x0 + w, Y(0) if yr[0] < 0 < yr[1] else y0 + h, MUTED, 1))
    out.append(text(x0 + w / 2, y0 + h + 30, xlabel, MUTED, 10.5, "middle"))
    out.append(text(x0, y0 - 8, ylabel, TEXT, 11, "start", 700))
    for color, pts in series:
        d = " ".join(f"{X(x):.1f},{Y(max(yr[0], min(yr[1], y))):.1f}" for x, y in pts)
        out.append(f'<polyline points="{d}" fill="none" stroke="{color}" stroke-width="1.5" '
                   f'stroke-linejoin="round"/>')
    return out


def legend(x, y) -> list[str]:
    out = []
    for name, color in CORNERS:
        out += [line(x, y - 4, x + 18, y - 4, color, 2.5), text(x + 24, y, name, TEXT, 11)]
        x += 80
    return out


def steps(xs: list[float], lo: float, hi: float, n: int) -> list[tuple[float, float]]:
    """A histogram as a step outline, in percent of the samples per bin."""
    width = (hi - lo) / n
    count = [0] * n
    for v in xs:
        count[min(n - 1, max(0, int((v - lo) / width)))] += 1
    pts = [(lo, 0.0)]
    for i, c in enumerate(count):
        pct = 100 * c / len(xs)
        pts += [(lo + i * width, pct), (lo + (i + 1) * width, pct)]
    return pts + [(hi, 0.0)]


def main() -> None:
    chips = int(sys.argv[1]) if len(sys.argv) > 1 else 1000
    inl, mc = {}, {}
    for name, _ in CORNERS:
        lines = Lines(ROOT / "test" / "gl_sdf" / f"{name}.sdf")
        d_out, d_in = lines.out_delays(0, 0, {}), lines.in_delays(0, 0, {})
        _, b, r_out = fit(d_out)
        _, b_in, r_in = fit(d_in)
        inl[name] = dict(out=r_out, out_dnl=[y - x - b for x, y in zip(d_out, d_out[1:])],
                         inp=r_in, in_dnl=[y - x - b_in for x, y in zip(d_in, d_in[1:])])
        rng, stats = random.Random(1), {}
        for _ in range(chips):
            for k, xs in lines.chip(lines.mismatch(rng, SIGMA)).items():
                stats.setdefault(k, []).extend(xs)
        mc[name] = stats
        print(f"{name}: tap {b:.1f} ps out, {b_in:.1f} ps in; {chips} chips; medians "
              + ", ".join(f"{k} {sorted(v)[len(v) // 2]:.1f}" for k, v in stats.items()), flush=True)

    w, h, pw, ph = 900, 560, 360, 170
    parts = legend(70, 28)
    for (col, row), key, xr, xt, yr, yt, xl, yl in (
            ((0, 0), "out", (0, 511), range(0, 512, 128), (-300, 300), range(-300, 301, 150),
             "placer taps n", "timed output: INL (ps)"),
            ((1, 0), "out_dnl", (0, 511), range(0, 512, 128), (-200, 200), range(-200, 201, 100),
             "placer taps n", "timed output: DNL (ps)"),
            ((0, 1), "inp", (0, 225), range(0, 226, 50), (-300, 300), range(-300, 301, 150),
             "latch k", "timed input: INL (ps)"),
            ((1, 1), "in_dnl", (0, 225), range(0, 226, 50), (-200, 200), range(-200, 201, 100),
             "latch k", "timed input: DNL (ps)")):
        parts += panel(70 + col * (pw + 90), 70 + row * (ph + 80), pw, ph, xr, xt, yr, yt, xl, yl,
                       [(c, list(enumerate(inl[n][key]))) for n, c in CORNERS])
    (ROOT / "docs" / "figures" / "line_inl.svg").write_text(svg(
        w, h, "INL and DNL of a timed output and a timed input, nominal chip, fast, typical and "
        "slow corners, from the routed SDF", parts))

    w, h, pw, ph = 900, 300, 240, 170
    parts = legend(70, 28)
    for i, (key, hi, xl) in enumerate((("out INL (ps)", 300, "output INL, worst (ps)"),
                                       ("in INL (ps)", 300, "input INL, worst (ps)"),
                                       ("out edge error (ps)", 500, "placed edge, worst error (ps)"))):
        parts += panel(70 + i * (pw + 50), 70, pw, ph, (0, hi), range(0, hi + 1, 100), (0, 40),
                       range(0, 41, 10), xl, "% of outputs" if i != 1 else "% of inputs",
                       [(c, steps(mc[n][key], 0, hi, 50)) for n, c in CORNERS])
    parts.append(text(w - 20, 28, f"{chips} chips a corner, mismatch sigma {SIGMA:.0%} a cell arc",
                      MUTED, 10.5, "end"))
    (ROOT / "docs" / "figures" / "line_mc.svg").write_text(svg(
        w, h, f"Distributions over {chips} simulated chips of the delay lines' INL and of a placed "
        "edge's error after calibration, per corner", parts))


if __name__ == "__main__":
    main()
