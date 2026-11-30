"""Builds the README's figures of the idea, docs/figures/readme_*.svg: the delay line, an output
edge placed by it, an input edge measured with it, and the calibration.

Schematic rather than timing diagrams: the line is drawn on the same time axis as the clock, so
where the edge is in the line is also when it is. Each figure animates by itself (SMIL, no
script, as GitHub shows a README's images) and holds on every step, so it reads without
pausing. No title or caption inside: the text around it explains. The interactive versions,
with sliders, are in the blog article.

    python3 docs/figures_readme.py
"""
from __future__ import annotations

from figures import (BG, BLUE, DIM, GREEN, MUTED, OUT, PURPLE, RAIL, TEXT, YELLOW, Figure,
                     f, line, rect, text)

W = 696


class Fig(Figure):
    """A Figure with a layer drawn over the frames."""

    def __init__(self, *a):
        super().__init__(*a)
        self.top: list[str] = []

    def svg(self) -> str:
        return super().svg().replace("</svg>", "\n".join(self.top) + "\n</svg>")


class Axis:
    """Time in ns to x, with clock edges every 20 ns."""

    def __init__(self, t0: float, t1: float, left: float = 118, right: float = 22):
        self.t0, self.t1, self.left, self.right = t0, t1, left, W - right

    def x(self, t: float) -> float:
        return self.left + (t - self.t0) / (self.t1 - self.t0) * (self.right - self.left)

    def grid(self, y0: float, y1: float, every: float = 10) -> list[str]:
        out = []
        t = self.t0
        while t <= self.t1 + 1e-9:
            out.append(line(self.x(t), y0, self.x(t), y1, RAIL))
            out.append(text(self.x(t), y1 + 14, f"{t:g} ns", MUTED, 9.5, "middle"))
            t += every
        return out

    def wave(self, y: float, h: float, edges: list[tuple[float, int]], color: str, t_end=None,
             dash=None, fill=True) -> list[str]:
        """A digital signal from (instant, level) changes; drawn up to t_end."""
        t_end = self.t1 if t_end is None else t_end
        pts, lv = [], edges[0][1]
        pts.append((self.x(self.t0), lv))
        for t, v in edges[1:]:
            if t > t_end:
                break
            pts.append((self.x(t), lv))
            pts.append((self.x(t), v))
            lv = v
        pts.append((self.x(t_end), lv))
        d = " ".join(f"{'M' if i == 0 else 'L'}{f(px)},{f(y + (0 if v else h))}" for i, (px, v) in enumerate(pts))
        out = []
        if fill:
            poly = d + f" L{f(pts[-1][0])},{f(y + h)} L{f(pts[0][0])},{f(y + h)} Z"
            out.append(f'<path d="{poly}" fill="{color}" fill-opacity="0.08" stroke="none"/>')
        dd = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"{dd}/>')
        return out


def label(x: float, y: float, name: str, sub: str | None, color: str) -> list[str]:
    out = [text(x, y, name, color, 11, "end", 700)]
    if sub:
        out.append(text(x, y + 13, sub, MUTED, 9.5, "end"))
    return out


def bracket(x0: float, x1: float, y: float, s: str, color: str, below: bool = False) -> list[str]:
    d = 5 if below else -5
    return [line(x0, y, x1, y, color, 1.2), line(x0, y, x0, y - d, color, 1.2),
            line(x1, y, x1, y - d, color, 1.2),
            text((x0 + x1) / 2, y + (14 if below else -6), s, color, 10.5, "middle", 700)]


def tap_line(x0: float, x1: float, y: float, h: float, marks: int = 32) -> list[str]:
    """An empty delay line: a channel with a mark every few taps."""
    out = [rect(x0, y, x1 - x0, h, BG, DIM, rx=3)]
    for k in range(1, marks):
        x = x0 + (x1 - x0) * k / marks
        out.append(line(x, y + h - 5, x, y + h, DIM))
    return out


def fill_line(x0: float, x1: float, y: float, h: float, frac: float, color=YELLOW,
              opacity=0.85) -> list[str]:
    frac = max(0.0, min(1.0, frac))
    if frac <= 0:
        return []
    xf = x0 + (x1 - x0) * frac
    return [rect(x0 + 1, y + 1, xf - x0 - 1, h - 2, color, rx=2, opacity=opacity),
            line(xf, y - 3, xf, y + h + 3, color, 2)]


def buffer(x: float, y: float, s: float, on: bool) -> list[str]:
    """A buffer symbol (triangle) of size s at (x, y) top-left, filled once the edge passed."""
    pts = f"{f(x)},{f(y)} {f(x)},{f(y + s)} {f(x + s * 0.9)},{f(y + s / 2)}"
    fill = YELLOW if on else BG
    return [f'<polygon points="{pts}" fill="{fill}" fill-opacity="{0.85 if on else 1}" '
            f'stroke="{YELLOW if on else MUTED}" stroke-width="1.2"/>']


# ------------------------------------------------------------------------------ the delay line

def line_figure() -> None:
    """One clock of line, 256 ticks; the edge crosses it, in slow motion in the middle."""
    x0, x1, ly, lh = 60, 636, 40, 22
    zy = 124                                  # zoom row
    n_zoom, z_first = 8, 124                  # ticks 124..131 shown big
    zx0, zx1 = 92, 604
    cell = (zx1 - zx0) / n_zoom
    fig = Fig(W, 224, "A delay line",
                 "An edge runs down a line of buffers that it crosses in one clock, 20 ns; in the "
                 "middle the figure slows down to show single steps of 78 ps, a 256th of the clock.")
    st = fig.static
    st += tap_line(x0, x1, ly, lh, 64)
    st.append(text(x0 - 8, ly + 15, "IN", YELLOW, 11, "end", 700))
    st += bracket(x0, x1, ly - 8, "the whole line: one clock, 20 ns = 256 ticks", BLUE)
    zl = x0 + (x1 - x0) * z_first / 256
    zr = x0 + (x1 - x0) * (z_first + n_zoom) / 256
    fig.top.append(rect(zl - 1, ly - 4, zr - zl + 2, lh + 8, "none", TEXT, rx=2))
    fig.top.append(f'<path d="M{f(zl)},{f(ly + lh + 4)} L{f(zx0)},{f(zy - 8)} M{f(zr)},{f(ly + lh + 4)} '
                   f'L{f(zx1)},{f(zy - 8)}" stroke="{MUTED}" stroke-width="1" stroke-dasharray="3 3" fill="none"/>')
    st.append(line(zx0 - 14, zy + 18, zx1 + 10, zy + 18, DIM, 1.5))
    st += bracket(zx0 + 3 * cell, zx0 + 4 * cell, zy + 52, "1 tick = 20 ns / 256 = 78 ps", YELLOW, below=True)

    def frame(front: float, seconds: float) -> None:
        """front: ticks the edge has travelled."""
        parts: list[str] = []
        parts += fill_line(x0, x1, ly, lh, front / 256)
        for k in range(n_zoom):
            parts += buffer(zx0 + k * cell + cell * 0.25, zy, 36, front >= z_first + k + 1)
        ns = front * 20 / 256
        parts.append(text(x1, ly + lh + 16, f"t = {ns:5.2f} ns", YELLOW, 11, "end", 700))
        fig.frame(parts, seconds)

    for k in range(0, z_first + 1, 4):
        frame(k, 0.06)
    for k in range(z_first, z_first + n_zoom + 1):
        frame(k, 0.6)
    for k in range(z_first + n_zoom, 257, 4):
        frame(k, 0.06)
    frame(256, 1.2)
    fig.poster = 34
    fig.save("readme_line.svg")


# ------------------------------------------------------------------------------ output

def out_figure() -> None:
    """A pin change wanted at 31.25 ns: launched at 20 ns, delayed by 144 ticks through the line."""
    ax = Axis(0, 46)
    instant, edge = 31.25, 20.0
    ticks = round((instant - edge) * 256 / 20)          # 144
    clk_y, ff_y, pin_y = 26, 80, 160
    lx0, lx1 = ax.x(20), ax.x(40)
    fig = Fig(W, 226, "Placing an output edge",
                 "The pin must change at 31.25 ns, between two clock edges. A flip-flop launches "
                 "the change at the clock edge before, 20 ns; it runs down the line, and a selector "
                 "set to tap 144 (11.25 ns) passes it to the pin, which changes at 31.25 ns.")
    st = fig.static
    st += ax.grid(clk_y - 6, pin_y + 28)
    st += label(ax.left - 12, clk_y + 8, "CLOCK", "50 MHz", BLUE)
    clk = [(0, 1), (10, 0), (20, 1), (30, 0), (40, 1)]
    st += ax.wave(clk_y, 16, clk, BLUE, fill=False)
    st += label(ax.left - 12, ff_y + 8, "LINE", "after the FF", YELLOW)
    st += tap_line(lx0, lx1, ff_y, 18, 32)
    st.append(rect(lx0 - 46, ff_y - 4, 34, 26, BG, PURPLE, rx=3))
    st.append(text(lx0 - 29, ff_y + 13, "FF", PURPLE, 10.5, "middle", 700))
    st.append(line(lx0 - 12, ff_y + 9, lx0, ff_y + 9, PURPLE, 1.5))
    st += label(ax.left - 12, pin_y + 8, "PIN", "placed", GREEN)
    xs = ax.x(instant)

    def frame(t: float | None, seconds: float, sel=False, ghost=False) -> None:
        parts: list[str] = []
        parts.append(line(xs, clk_y - 6, xs, pin_y + 22, GREEN, 1, "3 3", 0.7))
        parts.append(text(xs - 5, pin_y + 30, "31.25 ns", GREEN, 10, "end", 700))
        if sel:
            parts.append(rect(xs - 7, ff_y + 24, 14, 12, BG, GREEN, rx=2))
            parts.append(line(xs, ff_y + 18, xs, ff_y + 24, GREEN, 1.5))
            parts.append(line(xs, ff_y + 36, xs, pin_y - 2, GREEN, 1.5))
            parts.append(text(xs + 12, ff_y + 34, f"selector: tap {ticks}", GREEN, 10, weight=700))
        if t is not None and t >= edge:
            parts.append(rect(lx0 - 46, ff_y - 4, 34, 26, PURPLE, rx=3, opacity=0.35))
            parts += fill_line(lx0, lx1, ff_y, 18, (t - edge) / 20)
            parts.append(line(ax.x(t), clk_y - 6, ax.x(t), pin_y + 22, YELLOW, 1, None, 0.5))
        end = t if t is not None else ax.t0
        parts += ax.wave(pin_y, 16, [(0, 0), (instant, 1)], GREEN, t_end=max(end, ax.t0 + 0.01))
        if ghost:
            parts += ax.wave(pin_y, 16, [(0, 0), (40, 1)], MUTED, dash="4 3", fill=False)
            parts.append(text(ax.x(40) + 6, pin_y + 30, "clocked pin", MUTED, 9.5))
        fig.frame(parts, seconds)

    frame(None, 2.2)
    frame(None, 2.2, sel=True)
    t = edge
    while t < instant + 1:
        frame(t, 0.09 if t < instant - 1.5 else 0.25, sel=True)
        t += 0.5
    frame(instant + 1, 3.2,
          sel=True, ghost=True)
    fig.poster = len(fig.frames) - 1
    fig.save("readme_out.svg")


# ------------------------------------------------------------------------------ input

def in_figure() -> None:
    """An input edge at 26 ns runs into the line; the clock edge at 40 ns freezes it 179 ticks in."""
    ax = Axis(0, 50)
    arrive, freeze = 26.0, 40.0
    ticks = round((freeze - arrive) * 256 / 20)          # 179
    clk_y, in_y, ly = 26, 80, 134
    lx0, lx1 = ax.x(arrive), ax.x(arrive + 20)
    fig = Fig(W, 238, "Measuring an input edge",
                 "An edge comes in on a pin at 26 ns and runs down a line. The clock edge at 40 ns "
                 "freezes the line: the edge got 179 ticks in, so it came 179 ticks (14 ns) before "
                 "that clock edge.")
    st = fig.static
    st += ax.grid(clk_y - 6, ly + 52)
    st += label(ax.left - 12, clk_y + 8, "CLOCK", "50 MHz", BLUE)
    st += ax.wave(clk_y, 16, [(0, 1), (10, 0), (20, 1), (30, 0), (40, 1), (50, 0)], BLUE, fill=False)
    st += label(ax.left - 12, in_y + 8, "INPUT", "the pin", TEXT)
    st += label(ax.left - 12, ly + 12, "LINE", "fed by the pin", YELLOW)
    st += tap_line(lx0, lx1, ly, 22, 32)

    def frame(t: float, seconds: float, frozen=False, count=False) -> None:
        parts: list[str] = []
        parts += ax.wave(in_y, 16, [(0, 0), (arrive, 1)], TEXT, t_end=min(t, ax.t1))
        parts += fill_line(lx0, lx1, ly, 22, (t - arrive) / 20)
        parts.append(line(ax.x(t), clk_y - 6, ax.x(t), ly + 28, YELLOW, 1, None, 0.5))
        if frozen:
            parts.append(rect(lx0 - 3, ly - 3, lx1 - lx0 + 6, 28, "none", BLUE, rx=4, width=2))
            parts.append(text(lx1 + 4, ly - 8, "frozen", BLUE, 10.5, "end", 700))
            parts.append(line(ax.x(freeze), clk_y - 6, ax.x(freeze), ly - 4, BLUE, 1.5))
        if count:
            parts += bracket(lx0, ax.x(freeze), ly + 30, f"{ticks} ticks = 14 ns", YELLOW, below=True)
        fig.frame(parts, seconds)

    t = 20.0
    while t < freeze:
        frame(t, 0.5 if t < arrive else 0.09)
        t += 0.5 if t >= arrive else 3
    frame(freeze, 2.2, frozen=True)
    frame(freeze, 3.4,
          frozen=True, count=True)
    fig.poster = len(fig.frames) - 1
    fig.save("readme_in.svg")


# ------------------------------------------------------------------------------ calibration

def cal_figure() -> None:
    """Three chips with different buffers: counts differ, the instant in ticks does not."""
    rows = [("FAST", "50 ps a buffer", 400, 80), ("TYPICAL", "68 ps a buffer", 294, 59),
            ("SLOW", "95 ps a buffer", 211, 42)]
    x0, x1 = 128, 548
    fig = Fig(W, 226, "Calibration",
                 "On a fast, a typical and a slow chip a clock holds 400, 294 and 211 buffers of a "
                 "reference line, and an edge 4 ns before the clock gets 80, 59 and 42 buffers into "
                 "the input line: the ratio, times 256, is the same 51 ticks on all three.")
    st = fig.static
    st.append(text(x0, 24, "REFERENCE: one clock", BLUE, 10, weight=700))
    st.append(text(x1 + 14, 24, "ticks", GREEN, 10, weight=700))
    st.append(text(W - 22, 212, "each block: 10 buffers", MUTED, 9.5, "end"))

    def row_y(i: int) -> float:
        return 36 + i * 56

    for i, (name, sub, n, m) in enumerate(rows):
        y = row_y(i)
        st += label(x0 - 12, y + 10, name, sub, TEXT)
        blk = (x1 - x0) / (n / 10)
        k = 0
        while x0 + (k + 1) * blk <= x1 + 0.5:
            for yy in (y, y + 18):
                st.append(rect(x0 + k * blk + 0.5, yy, blk - 1, 12, BG, DIM, rx=1))
                fig.top.append(rect(x0 + k * blk, yy - 0.5, blk, 13, "none", BG, width=1.2))
            k += 1

    def frame(ref: float, inp: float, seconds: float, result=False) -> None:
        parts: list[str] = []
        for i, (name, sub, n, m) in enumerate(rows):
            y = row_y(i)
            blk = (x1 - x0) / (n / 10)
            nb = int(n / 10 * ref)
            if nb:
                parts.append(rect(x0 + 0.5, y, nb * blk - 1, 12, BLUE, opacity=0.8))
            if ref >= 1:
                parts.append(text(x0 + nb * blk + 6, y + 10, f"{n}", BLUE, 10, weight=700))
            mb = int(m / 10 * inp)
            if mb:
                parts.append(rect(x0 + 0.5, y + 18, mb * blk - 1, 12, YELLOW, opacity=0.85))
            if inp >= 1:
                parts.append(text(x0 + m / 10 * blk + 6, y + 28, f"{m}", YELLOW, 10, weight=700))
            if result:
                parts.append(text(x1 + 14, y + 22, f"{m}/{n} x 256 = {m / n * 256:.1f}", GREEN, 10.5, weight=700))
        fig.frame(parts, seconds)

    for s in range(0, 11):
        frame(s / 10, 0, 0.12)
    frame(1, 0, 1.4)
    for s in range(0, 11):
        frame(1, s / 10, 0.12)
    frame(1, 1, 1.2)
    frame(1, 1, 3.6, result=True)
    fig.poster = len(fig.frames) - 1
    fig.save("readme_cal.svg")


if __name__ == "__main__":
    line_figure()
    out_figure()
    in_figure()
    cal_figure()
    for p in sorted(OUT.glob("readme_*.svg")):
        print(f"{p.relative_to(OUT.parent.parent)}  {p.stat().st_size // 1024} KB")
