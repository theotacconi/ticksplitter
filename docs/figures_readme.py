"""Builds the README's figures of the idea, docs/figures/readme_*.svg: the delay line, an output
edge placed by it, an input edge measured with it, and the calibration.

Still images, no animation, no title or caption inside: the README's text explains them. The
lines are drawn as rows of buffers, a few of them standing for all (numbers from
the typical chip: a buffer of 68 ps, 294 in a clock; the lines are longer than a clock, so a
faster chip still fits one, and the reference line's count turns buffers into ticks).

    python3 docs/figures_readme.py
"""
from __future__ import annotations

from figures import (AMBER, BG, BLUE, DIM, GREEN, MUTED, OUT, PURPLE, RAIL, TEXT, YELLOW,
                     Figure, f, line, rect, text)

W = 696
BUF_PS = 68          # a buffer on a typical chip
PER_CLOCK = 294      # buffers in a clock there, as the reference line counts them


def still(h: int, title: str, desc: str, parts: list[str], name: str) -> None:
    fig = Figure(W, h, title, desc)
    fig.static = parts
    fig.save(name)


def arrow(x1, y1, x2, y2, color, width=1.4) -> list[str]:
    """A line ending in an arrowhead at (x2, y2); horizontal or vertical."""
    out = [line(x1, y1, x2, y2, color, width)]
    if x1 == x2:
        s = 1 if y2 > y1 else -1
        pts = f"{f(x2 - 4)},{f(y2 - 7 * s)} {f(x2 + 4)},{f(y2 - 7 * s)} {f(x2)},{f(y2)}"
    else:
        s = 1 if x2 > x1 else -1
        pts = f"{f(x2 - 7 * s)},{f(y2 - 4)} {f(x2 - 7 * s)},{f(y2 + 4)} {f(x2)},{f(y2)}"
    out.append(f'<polygon points="{pts}" fill="{color}"/>')
    return out


def buffer(x: float, y: float, s: float, fill: str | None, stroke: str = MUTED) -> list[str]:
    """A buffer symbol, its left edge at x, centred on y, s wide."""
    h = s * 0.95
    pts = f"{f(x)},{f(y - h / 2)} {f(x)},{f(y + h / 2)} {f(x + s)},{f(y)}"
    if fill:
        return [f'<polygon points="{pts}" fill="{fill}" fill-opacity="0.9" stroke="{fill}" stroke-width="1.2"/>']
    return [f'<polygon points="{pts}" fill="{BG}" stroke="{stroke}" stroke-width="1.2"/>']


def row(x0: float, x1: float, y: float, items: list[int | None], lit: int, s: float = 20,
        numbers: str = "below", pick: int | None = None) -> tuple[list[str], dict[int, float]]:
    """A chain of buffers from x0 to x1 on y; None is an ellipsis standing for the ones between.
    Buffers up to `lit` are yellow (the edge passed them). Returns the parts and each drawn
    buffer's output x."""
    slot = (x1 - x0) / len(items)
    out = [line(x0, y, x1, y, DIM, 1.5)]
    xs = {}
    lit_x = x0
    for i, n in enumerate(items):
        cx = x0 + (i + 0.5) * slot
        if n is None:
            out.append(rect(cx - slot / 2 + 2, y - 6, slot - 4, 12, BG))
            out.append(text(cx, y + 4, "···", MUTED, 13, "middle", 700))
            if i and items[i - 1] is not None and items[i - 1] < lit:
                lit_x = cx + slot / 2
            continue
        on = n <= lit
        color = GREEN if n == pick else (YELLOW if on else None)
        out += buffer(cx - s / 2, y, s, color)
        xs[n] = cx + s / 2
        if on:
            lit_x = cx + s / 2
        if numbers:
            ny = y + s / 2 + 13 if numbers == "below" else y - s / 2 - 6
            out.append(text(cx, ny, n, YELLOW if on else MUTED, 9, "middle"))
    out.insert(1, line(x0, y, lit_x, y, YELLOW, 2))
    return out, xs


def rising(x: float, y: float, color: str = BLUE, h: float = 14) -> list[str]:
    """A small rising clock edge glyph, its step at x, its base at y."""
    return [f'<path d="M{f(x - 10)},{f(y)} L{f(x)},{f(y)} L{f(x)},{f(y - h)} L{f(x + 10)},{f(y - h)}" '
            f'fill="none" stroke="{color}" stroke-width="1.8"/>',
            f'<polygon points="{f(x - 3.5)},{f(y - h / 2 + 3)} {f(x + 3.5)},{f(y - h / 2 + 3)} '
            f'{f(x)},{f(y - h / 2 - 3)}" fill="{color}"/>']


def dimension(x0: float, x1: float, y: float, s: str, color: str) -> list[str]:
    out = arrow((x0 + x1) / 2, y, x0, y, color, 1.2) + arrow((x0 + x1) / 2, y, x1, y, color, 1.2)
    out += [line(x0, y - 6, x0, y + 6, color, 1.2), line(x1, y - 6, x1, y + 6, color, 1.2)]
    w = len(s) * 7.2 + 12
    out.append(rect((x0 + x1) / 2 - w / 2, y - 9, w, 18, BG))
    out.append(text((x0 + x1) / 2, y + 4, s, color, 11, "middle", 700))
    return out


def bracket(x0: float, x1: float, y: float, s: str, color: str) -> list[str]:
    return [line(x0, y, x1, y, color, 1.2), line(x0, y, x0, y - 5, color, 1.2),
            line(x1, y, x1, y - 5, color, 1.2),
            text((x0 + x1) / 2, y + 14, s, color, 10.5, "middle", 700)]


# ------------------------------------------------------------------------------ simple figures

def wave_path(xs: list[tuple[float, int]], y: float, h: float, color: str) -> str:
    """A digital signal through (x, level) corners: level changes are vertical."""
    pts, lv = [(xs[0][0], xs[0][1])], xs[0][1]
    for x, v in xs[1:]:
        pts += [(x, lv), (x, v)]
        lv = v
    d = " ".join(f"{'M' if i == 0 else 'L'}{f(a)},{f(y + (0 if v else h))}" for i, (a, v) in enumerate(pts))
    return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"/>'


def taps_figure() -> None:
    """A delay line, high level: buffers in a row, a tap after each, the same edge a buffer
    later at every tap."""
    p: list[str] = []
    colors = [YELLOW, BLUE, GREEN, PURPLE]
    ry, x0, x1 = 40, 110, 520
    n = 3
    slot = (x1 - x0) / (n + 1)
    p.append(text(x0 - 14, ry + 4, "IN", YELLOW, 11, "end", 700))
    p.append(line(x0 - 8, ry, x1 + 60, ry, DIM, 1.5))
    taps = [x0 - 2]
    for k in range(n):
        bx = x0 + k * slot + slot * 0.35
        p += buffer(bx, ry, 22, None, TEXT)
        taps.append(bx + 22 + slot * 0.25)
    p.append(rect(x1 + 10, ry - 8, 40, 16, BG))
    p.append(text(x1 + 30, ry + 4, "···", MUTED, 13, "middle", 700))
    for k, x in enumerate(taps[1:], 1):
        p.append(f'<circle cx="{f(x)}" cy="{ry}" r="2.5" fill="{colors[k]}"/>')
        p.append(line(x, ry, x, ry + 26, colors[k], 1.2))
        p.append(text(x, ry + 40, f"tap {k}", colors[k], 10.5, "middle", 700))
    # the same edge at each tap, one buffer later each
    left, right, t_in, d = 110, 640, 160, 70
    y0, step, h = 96, 34, 16
    for k in range(n + 1):
        y = y0 + k * step
        name = "IN" if k == 0 else f"TAP {k}"
        p.append(text(left - 14, y + 12, name, colors[k], 11, "end", 700))
        p.append(line(left, y + h, right, y + h, DIM, 0.6))
        e = t_in + k * d
        p.append(wave_path([(left, 0), (e, 1), (right, 1)], y, h, colors[k]))
        if k:
            p.append(line(e - d, y - step + h, e - d, y + h, MUTED, 1, "2 3"))
            p += arrow(e - d + 2, y + h - 4, e - 3, y + h - 4, MUTED, 1)
    yb = y0 + n * step + h + 22
    p.append(text((t_in + t_in + n * d) / 2, yb + 2, "each tap: the same edge, one buffer delay later (tens of ps)",
                  TEXT, 10.5, "middle"))
    still(int(yb + 14), "A delay line",
          "An edge enters a row of buffers; every buffer's output is a tap. The same edge appears at "
          "tap 1, tap 2 and tap 3, each one buffer delay later than the one before.", p, "readme_taps.svg")


def ticks_figure() -> None:
    """Out: a pin changes a set number of ticks after a clock edge. In: an input edge read as a
    number of ticks before a clock edge."""
    p: list[str] = []
    left, right, t0, t1 = 118, 640, -4.0, 46.0

    def x(t: float) -> float:
        return left + (t - t0) / (t1 - t0) * (right - left)

    cy, oy, iy, h = 30, 92, 168, 16
    p.append(text(left - 12, cy + 12, "CLOCK", BLUE, 11, "end", 700))
    p.append(wave_path([(x(t0), 0), (x(0), 1), (x(10), 0), (x(20), 1), (x(30), 0), (x(40), 1), (x(t1), 1)],
                       cy, h, BLUE))
    for t in (0, 20, 40):
        p.append(text(x(t), cy - 8, f"{t} ns", BLUE, 9.5, "middle"))
        p.append(line(x(t), cy + h, x(t), iy + h + 6, BLUE, 1, "3 3", 0.5))
    out_t, in_t = 11.25, 26.0
    p.append(text(left - 12, oy + 12, "OUT", GREEN, 11, "end", 700))
    p.append(text(left - 12, oy + 25, "you set", MUTED, 9.5, "end"))
    p.append(wave_path([(x(t0), 0), (x(out_t), 1), (x(t1), 1)], oy, h, GREEN))
    p += bracket(x(0), x(out_t), oy + h + 10, "144 ticks after the edge", GREEN)
    p.append(text(left - 12, iy + 12, "IN", YELLOW, 11, "end", 700))
    p.append(text(left - 12, iy + 25, "you read", MUTED, 9.5, "end"))
    p.append(wave_path([(x(t0), 0), (x(in_t), 1), (x(t1), 1)], iy, h, YELLOW))
    p += bracket(x(in_t), x(40), iy + h + 10, "179 ticks before the edge", YELLOW)
    still(int(iy + h + 40), "Ticks out and in",
          "Out: a program sets an output to change 144 ticks (11.25 ns) after a rising clock edge. In: "
          "an input edge at 26 ns is read as 179 ticks (14 ns) before the next rising clock edge.",
          p, "readme_ticks.svg")


# ------------------------------------------------------------------------------ the delay line

def line_figure() -> None:
    """A line longer than a clock: on a typical chip a clock holds 294 buffers of 68 ps; the
    rest are there for faster chips."""
    x0, x1, y = 96, 640, 96
    items = [1, 2, 3, None, 146, 147, 148, None, 293, 294, 295, None, 511, 512]
    p, xs = row(x0 + 6, x1, y, items, 147)
    xc = xs[294] + 4
    p += dimension(x0, xc, 38, "20 ns: one clock", BLUE)
    p.append(text((xc + x1) / 2 + 4, 34, "spare buffers,", MUTED, 9.5, "middle"))
    p.append(text((xc + x1) / 2 + 4, 46, "for faster chips", MUTED, 9.5, "middle"))
    for x in (x0, xc):
        p.append(line(x, 48, x, y + 30, BLUE, 1, "3 3", 0.6))
        p += rising(x, y - 18)
        p.append(text(x, y + 52, "clock rising edge", BLUE, 10, "middle", 700))
    p.append(text(x0 - 22, y + 4, "IN", YELLOW, 11, "end", 700))
    p += arrow(x0 - 18, y, x0 + 4, y, YELLOW)
    xk = xs[147] - 10
    p.append(line(xk, y + 30, xk, y + 40, YELLOW, 1.2))
    p.append(text(xk, y + 52, f"{BUF_PS} ps × 147 buffers = 10 ns", YELLOW, 10.5, "middle", 700))
    still(166, "A delay line",
          "A row of 512 buffers of 68 ps. One clock, 20 ns between two rising edges, holds 294 of "
          "them; the rest are spare, for faster chips. An edge that entered at the first clock "
          "edge has passed 147 buffers: 68 ps x 147 = 10 ns.", p, "readme_line.svg")


# ------------------------------------------------------------------------------ output

def out_figure() -> None:
    p: list[str] = []
    # the instant, split in two
    p.append(text(348, 20, "instant = 11.25 ns = 144 ticks = 0 × 256 + 144", TEXT, 11, "middle", 700))
    ax, bx, by = 252, 352, 32
    p.append(rect(ax, by, 96, 24, BG, PURPLE, rx=3))
    p.append(text(ax + 48, by + 16, "clock 0", PURPLE, 11, "middle", 700))
    p.append(rect(bx, by, 96, 24, BG, GREEN, rx=3))
    p.append(text(bx + 48, by + 16, "tick 144", GREEN, 11, "middle", 700))
    p.append(text(ax - 8, by + 37, "upper bits: which clock edge", PURPLE, 9.5, "end"))
    p.append(text(bx + 104, by + 37, "lowest 8 bits: ticks after it", GREEN, 9.5))
    # flip-flop
    ry = 132
    fx = 34
    p.append(line(ax, by + 12, fx + 26, by + 12, PURPLE, 1.4))
    p += arrow(fx + 26, by + 12, fx + 26, ry - 15, PURPLE)
    for k, s_ in enumerate(("launch at", "rising edge 0", "(0 ns)")):
        p.append(text(fx + 26, ry + 30 + 12 * k, s_, PURPLE, 9.5, "middle"))
    p.append(rect(fx, ry - 15, 52, 30, BG, PURPLE, rx=3))
    p.append(text(fx + 26, ry + 4, "FF", PURPLE, 11, "middle", 700))
    # the line and its taps
    tap = round(144 * PER_CLOCK / 256)                    # 165
    p.append(text(bx + 104, by + 52, f"tap = 144 × {PER_CLOCK} / 256 = {tap}", GREEN, 9.5))
    p.append(text(bx + 104, by + 65, f"({PER_CLOCK}: buffers in a clock)", MUTED, 9.5))
    items = [1, 2, 3, None, tap - 1, tap, tap + 1, None, 511, 512]
    x0, x1 = 100, 600
    rp, xs = row(x0, x1, ry, items, tap, numbers="above", pick=tap)
    p.append(line(fx + 52, ry, x0, ry, YELLOW, 2))
    p += rp
    my0, my1 = 196, 246
    mx0, mx1, nx0, nx1 = 112, 588, 290, 410
    for n, x in xs.items():
        c, wd = (GREEN, 2) if n == tap else (MUTED, 1)
        p.append(line(x + 2, ry, x + 2, my0, c, wd))
        p.append(f'<circle cx="{f(x + 2)}" cy="{ry}" r="2" fill="{c}"/>')
    slot = (x1 - x0) / len(items)
    for i, n in enumerate(items):
        if n is None:
            p.append(text(x0 + (i + 0.5) * slot + 6, my0 - 10, "···", MUTED, 13, "middle", 700))
    p.append(f'<polygon points="{mx0},{my0} {mx1},{my0} {nx1},{my1} {nx0},{my1}" fill="{BG}" '
             f'stroke="{TEXT}" stroke-width="1.4"/>')
    xo = (nx0 + nx1) / 2
    p.append(line(xs[tap] + 2, my0, xo, my1, GREEN, 2))
    p.append(text(222, my0 + 34, "MULTIPLEXER", TEXT, 10.5, "end", 700))
    p.append(text(222, my0 + 47, "512 inputs, 1 output", MUTED, 9.5, "end"))
    # select, from the tick part
    sx = 664
    ym = (my0 + my1) / 2
    xr = mx1 - (mx1 - nx1) * (ym - my0) / (my1 - my0)
    p.append(line(bx + 96, by + 12, sx, by + 12, GREEN, 1.4))
    p.append(line(sx, by + 12, sx, ym, GREEN, 1.4))
    p += arrow(sx, ym, xr, ym, GREEN)
    p.append(text(sx - 6, ym - 6, f"select = {tap}", GREEN, 10, "end", 700))
    # the pin
    p += arrow(xo, my1, xo, my1 + 26, GREEN)
    p.append(text(xo, my1 + 42, "PIN", GREEN, 11, "middle", 700))
    p.append(text(xo, my1 + 58, f"changes at 0 ns + {tap} × {BUF_PS} ps = {tap * BUF_PS / 1000:.2f} ns, 11.25 to a buffer", GREEN, 10.5, "middle"))
    still(318, "Placing an output edge",
          "The instant 11.25 ns is 144 ticks: clock 0 and 144 ticks. A flip-flop launches the new "
          "level at rising edge 0 (0 ns) into a row of 512 buffers. A clock holds 294 of them, so "
          "144 ticks are 144 x 294 / 256 = 165 buffers; a multiplexer whose select input is 165 "
          "connects tap 165 to the pin, which changes at 165 x 68 ps = 11.22 ns.", p, "readme_out.svg")


# ------------------------------------------------------------------------------ input

def in_figure() -> None:
    p: list[str] = []
    left, right, t0, t1 = 118, 600, 16.0, 44.0

    def x(t: float) -> float:
        return left + (t - t0) / (t1 - t0) * (right - left)

    def wave(y: float, edges: list[tuple[float, int]], color: str) -> str:
        pts, lv = [(x(t0), edges[0][1])], edges[0][1]
        for t, v in edges[1:]:
            pts += [(x(t), lv), (x(t), v)]
            lv = v
        pts.append((x(t1), lv))
        d = " ".join(f"{'M' if i == 0 else 'L'}{f(a)},{f(y + (0 if v else 14))}" for i, (a, v) in enumerate(pts))
        return f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"/>'

    cy, iy = 18, 58
    p.append(text(left - 12, cy + 11, "CLOCK", BLUE, 11, "end", 700))
    p.append(wave(cy, [(0, 0), (20, 1), (30, 0), (40, 1)], BLUE))
    p.append(text(left - 12, iy + 11, "INPUT", TEXT, 11, "end", 700))
    p.append(wave(iy, [(0, 0), (26, 1)], TEXT))
    for t in (20, 40):
        p.append(text(x(t), cy - 5, f"{t} ns", BLUE, 9.5, "middle"))
    p.append(text(x(26), iy - 5, "26 ns", TEXT, 9.5, "middle"))
    p.append(line(x(40), cy, x(40), 156, BLUE, 1.5, "4 3"))
    p.append(text(x(40) + 8, 122, "the line freezes", BLUE, 10, weight=700))
    p.append(text(x(40) + 8, 134, "at this rising edge", BLUE, 10, weight=700))
    p += bracket(x(26), x(40), 86, "14 ns", YELLOW)
    # the line, frozen
    ry = 178
    items = [1, 2, 3, None, 205, 206, 207, None, 293, 294, None, 511, 512]
    x0, x1 = 118, 600
    rp, xs = row(x0, x1, ry, items, 206)
    p.append(rect(x0 - 8, ry - 22, x1 - x0 + 16, 50, BG, BLUE, rx=5, width=1.8))
    p += rp
    p.append(text(x0 - 22, ry + 4, "IN", TEXT, 11, "end", 700))
    p += arrow(x0 - 18, ry, x0 - 9, ry, TEXT)
    xk = xs[206] - 10
    p.append(line(xk, ry + 28, xk, ry + 38, YELLOW, 1.2))
    p.append(text(xk, ry + 50, f"206 × {BUF_PS} ps = 14 ns before the freeze", YELLOW, 10.5, "middle", 700))
    p.append(text(xk, ry + 66, f"206 × 256 / {PER_CLOCK} = 179 ticks: the edge came in at 40 - 14 = 26 ns",
                  TEXT, 10.5, "middle"))
    still(258, "Measuring an input edge",
          "An input edge at 26 ns runs down a row of buffers. The next rising clock edge, at 40 ns, "
          "freezes the line: 206 buffers are yellow, 206 x 68 ps = 14 ns, so the edge came in at "
          "40 - 14 = 26 ns; in ticks, 206 x 256 / 294 = 179.", p, "readme_in.svg")


# ------------------------------------------------------------------------------ reference line

def ref_figure() -> None:
    """The reference line: fed by the clock, frozen at each rising edge, the falling edge half a
    clock old has got 147 buffers in, so a clock holds 294."""
    p: list[str] = []
    left, right, t0, t1 = 118, 600, -4.0, 24.0

    def x(t: float) -> float:
        return left + (t - t0) / (t1 - t0) * (right - left)

    cy = 26
    edges = [(t0, 0), (0, 1), (10, 0), (20, 1)]
    pts, lv = [(x(t0), 0)], 0
    for t, v in edges[1:]:
        pts += [(x(t), lv), (x(t), v)]
        lv = v
    pts.append((x(t1), lv))
    d = " ".join(f"{'M' if i == 0 else 'L'}{f(a)},{f(cy + (0 if v else 14))}" for i, (a, v) in enumerate(pts))
    p.append(text(left - 12, cy + 11, "CLOCK", BLUE, 11, "end", 700))
    p.append(f'<path d="{d}" fill="none" stroke="{BLUE}" stroke-width="1.8"/>')
    for t, s_ in ((0, "rises"), (10, "falls"), (20, "rises")):
        p.append(text(x(t), cy - 8, f"{t} ns: {s_}", BLUE, 9.5, "middle"))
    p += bracket(x(10), x(20), cy + 34, "half a clock: 10 ns", YELLOW)
    p.append(line(x(20), cy + 14, x(20), 136, BLUE, 1.5, "4 3"))
    p.append(text(x(20) + 8, 100, "the line freezes", BLUE, 10, weight=700))
    p.append(text(x(20) + 8, 112, "at this rising edge", BLUE, 10, weight=700))
    ry = 158
    items = [1, 2, 3, None, 145, 146, 147, 148, 149, None, 225, 226]
    x0, x1 = 118, 600
    rp, xs = row(x0, x1, ry, items, 147)
    p.append(rect(x0 - 8, ry - 22, x1 - x0 + 16, 50, BG, BLUE, rx=5, width=1.8))
    p += rp
    p.append(text(x0 - 22, ry + 4, "CLOCK", BLUE, 11, "end", 700))
    p += arrow(x0 - 18, ry, x0 - 9, ry, BLUE)
    xk = xs[147] - 10
    p.append(line(xk, ry + 28, xk, ry + 38, YELLOW, 1.2))
    p.append(text(xk, ry + 50, "the falling edge got 147 buffers in: half a clock = 147 buffers",
                  YELLOW, 10.5, "middle", 700))
    p.append(text(xk, ry + 70, "buffers in a clock = 2 × 147 = 294", GREEN, 12, "middle", 700))
    p.append(text(xk, ry + 88, "measured again every clock, averaged over 256 clocks", MUTED, 9.5, "middle"))
    still(256, "The reference line",
          "A line of buffers fed by the clock. The clock rises at 0 ns and falls at 10 ns; at the next "
          "rising edge, 20 ns, the line is frozen, and the falling edge, half a clock old, has got "
          "147 buffers in. Half a clock is 147 buffers, so a clock is 2 x 147 = 294.", p, "readme_ref.svg")


# ------------------------------------------------------------------------------ calibration

def cal_figure() -> None:
    """Each triangle stands for 10 buffers; a clock is the same width on every chip."""
    rows = [("FAST chip", "50 ps a buffer", 400, 80), ("TYPICAL chip", "68 ps a buffer", 294, 59),
            ("SLOW chip", "95 ps a buffer", 211, 42)]
    x0, x1 = 130, 470
    p: list[str] = []
    p.append(rect(20, 12, 12, 12, BG, BLUE, width=1.5))
    p.append(text(40, 22, "buffers in one clock (20 ns): counted by the reference line", BLUE, 10.5, weight=700))
    p.append(rect(20, 32, 12, 12, YELLOW))
    p.append(text(40, 42, "buffers the input edge passed: it came 4 ns before the clock", YELLOW, 10.5, weight=700))
    p.append(text(x1 + 52, 74, "in ticks", GREEN, 10, weight=700))
    for i, (name, sub, n, m) in enumerate(rows):
        y = 100 + i * 52
        p.append(text(x0 - 14, y, name, TEXT, 11, "end", 700))
        p.append(text(x0 - 14, y + 13, sub, MUTED, 9.5, "end"))
        cnt = round(n / 10)
        s = (x1 - x0) / (n / 10)
        p.append(line(x0, y, x0 + cnt * s, y, DIM, 1.2))
        for k in range(cnt):
            on = k < round(m / 10)
            if on:
                p += buffer(x0 + k * s + 0.5, y, s - 1, YELLOW)
            else:
                p += buffer(x0 + k * s + 0.5, y, s - 1, None, BLUE)
        p.append(text(x0 + cnt * s + 6, y + 4, n, BLUE, 10.5, weight=700))
        xm = x0 + round(m / 10) * s
        p.append(text(xm, y + 22, m, YELLOW, 10.5, "middle", 700))
        p.append(text(x1 + 52, y + 4, f"{m}/{n} × 256 = {m / n * 256:.0f}", GREEN, 11, weight=700))
    p.append(text(x1 + 52, 100 + 2 * 52 + 22, "51 ticks = 4 ns, all three", GREEN, 10))
    p.append(text(x0, 100 + 2 * 52 + 42, "each triangle: 10 buffers", MUTED, 9.5))
    still(262, "Calibration",
          "On a fast, a typical and a slow chip one clock holds 400, 294 and 211 buffers, counted "
          "by the reference line; an input edge 4 ns before the clock passed 80, 59 and 42 of them. "
          "Dividing the two and multiplying by 256 gives 51 ticks on all three.", p, "readme_cal.svg")


def queue_figure() -> None:
    """Simplified debugger view: five straight-line `out` instructions, a 4-slot queue filling up,
    the fifth `out` waiting until slot 1 fires on its exact sub-clock tick, and the pin waveform."""
    p: list[str] = []
    coral = "#fb7185"
    left, right = 176.0, 676.0
    max_clk = 13.5

    def xc(clk: float) -> float:
        return left + (clk / max_clk) * (right - left)

    def xt(tick: float) -> float:
        return xc(tick / 256.0)

    # (num, value, color, slot_0based, exec_clk, wait_start_clk_or_None, target_tick)
    ops = [
        (1, 1, BLUE,   0, 0, None, 1640),
        (2, 0, GREEN,  1, 1, None, 2000),
        (3, 1, PURPLE, 2, 2, None, 2400),
        (4, 0, AMBER,  3, 3, None, 2750),
        (5, 1, coral,  0, 7, 4,    3180),
    ]

    ruler_y = 24.0
    prog_y0 = 42.0
    prog_step = 23.0
    div_y = prog_y0 + len(ops) * prog_step + 8.0
    q_y0 = div_y + 18.0
    q_step = 22.0
    pin_y = q_y0 + 4 * q_step + 22.0
    pin_h = 26.0
    foot_y = pin_y + pin_h + 36.0
    h = int(foot_y + 14)

    # Clock grid lines and top clock ruler
    p.append(text(18, ruler_y, "PROGRAM", MUTED, 9.5, "start", 700))
    p.append(text(left - 14, ruler_y, "clock", MUTED, 9.5, "end"))
    for c in range(int(max_clk) + 1):
        x = xc(c)
        p.append(line(x, ruler_y + 7, x, pin_y + pin_h + 4, RAIL, 1.0))
        p.append(text(x, ruler_y, c, MUTED, 9.5, "middle"))

    # Horizontal divider between instructions (clock) and queue (ticks)
    p.append(line(18, div_y, right, div_y, DIM, 0.9))

    # Band 1: Program instructions
    for idx, (num, val, color, slot, eclk, wstart, ttick) in enumerate(ops):
        y = prog_y0 + idx * prog_step
        cy = y + 8
        if wstart is not None:
            p.append(rect(14, y - 2, right - 14, prog_step - 2, color, rx=3, opacity=0.06))
        p.append(text(20, cy + 4, f"#{num}", MUTED, 9.5))
        p.append(text(40, cy + 4, f"out 0, {val}", TEXT, 10.5))
        p.append(text(104, cy + 4, ttick, color, 10.5, weight=700))
        ex = xc(eclk)
        if wstart is not None:
            wx0, wx1 = xc(wstart), ex - 3
            p.append(rect(wx0, y + 1, wx1 - wx0, 15, MUTED, rx=2, opacity=0.28))
            p.append(rect(wx0, y + 1, wx1 - wx0, 15, "none", MUTED, rx=2, width=0.8))
            p.append(text((wx0 + wx1) / 2, cy + 3.5, "WAIT (full)", TEXT, 9.0, "middle", 700))
        # Execution marker centered on its clock edge
        p.append(rect(ex - 3, y, 6, 17, color, rx=2))
        # Subtle vertical drop from instruction execution down to its queue slot
        qy = q_y0 + slot * q_step
        p.append(line(ex, y + 17, ex, qy, color, 0.9, "2 3", 0.45))

    # Band 2: 4-slot queue
    for s in range(4):
        qy = q_y0 + s * q_step
        p.append(text(left - 14, qy + 11.5, f"queue slot {s + 1}", MUTED, 9.5, "end"))
        p.append(line(left, qy + 8, right, qy + 8, RAIL, 1.0))

    for num, _val, color, slot, eclk, _wstart, ttick in ops:
        qy = q_y0 + slot * q_step
        x0 = xc(eclk)
        x1 = xt(ttick)
        bar_h = 15.0
        # Dashed drop from queue exit diamond straight to pin 0 transition
        p.append(line(x1, qy + bar_h, x1, pin_y + pin_h + 2, color, 1.0, "2 3", 0.65))
        # Queue occupancy pill
        p.append(rect(x0, qy, x1 - x0, bar_h, color, rx=4, opacity=0.25))
        p.append(rect(x0, qy, x1 - x0, bar_h, "none", color, rx=4, width=1.2))
        p.append(text(x0 + 8, qy + 11, f"#{num} · tick {ttick}", TEXT, 9.2, "start", 700))
        # Diamond at exact firing tick (like the debugger)
        cy = qy + bar_h / 2
        pts = f"{f(x1)},{f(cy - 4.5)} {f(x1 + 4.5)},{f(cy)} {f(x1)},{f(cy + 4.5)} {f(x1 - 4.5)},{f(cy)}"
        p.append(f'<polygon points="{pts}" fill="{color}"/>')

    # Band 3: pin 0 waveform
    p.append(text(left - 14, pin_y + pin_h / 2 + 4, "pin 0", YELLOW, 11, "end", 700))
    p.append(line(left, pin_y + pin_h, right, pin_y + pin_h, DIM, 0.7))
    pts_wave = [(left, 0)] + [(xt(ttick), val) for _, val, _, _, _, _, ttick in ops] + [(right, ops[-1][1])]
    p.append(wave_path(pts_wave, pin_y, pin_h, YELLOW))
    for _num, _val, color, _slot, _eclk, _wstart, ttick in ops:
        x1 = xt(ttick)
        p.append(text(x1, pin_y + pin_h + 14, ttick, color, 9.0, "middle", 700))

    # Concise bottom footer centered on the panel
    p.append(text(W / 2, foot_y,
                  "instructions run on clock edges  ·  pin changes fire on exact ticks (1 clock = 256 ticks)",
                  MUTED, 9.5, "middle"))

    still(h, "How the timed-write queue works",
          "Five straight-line out instructions schedule changes on pin 0. The first four run on "
          "clocks 0 to 3 and fill the 4-slot queue; the fifth waits while the queue is full until "
          "slot 1 fires on pin 0 at tick 1640, then enters slot 1 on clock 7.", p, "readme_queue.svg")


if __name__ == "__main__":
    taps_figure()
    ticks_figure()
    queue_figure()
    line_figure()
    out_figure()
    in_figure()
    ref_figure()
    cal_figure()
    for p in sorted(OUT.glob("readme_*.svg")):
        print(f"{p.relative_to(OUT.parent.parent)}  {p.stat().st_size // 1024} KB")
