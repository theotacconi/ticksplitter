"""Builds the animated figures of the human docs, docs/figures/*.svg: timing diagrams and delay
lines in the style of the author's blog (dark panel, monospace labels, one colour per signal).

Every figure is plain SVG that animates by itself (SMIL, no script), so GitHub shows it moving in
a README. A figure is a static layer plus frames; each frame is shown in turn, and a renderer with
no animation shows the poster frame. The numbers come from the chip: a 50 MHz clock (20 ns), ticks
of 1/256 of it, the timing of a buffer in the typical corner.

    python3 docs/figures.py
"""
from __future__ import annotations

import math
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent / "figures"

MONO = "'SF Mono', Menlo, Monaco, Consolas, 'Courier New', monospace"
BG, BORDER = "#121316", "#282a30"
TEXT, MUTED, DIM, RAIL = "#e0e0e0", "#64748b", "#334155", "rgba(255,255,255,0.06)"
YELLOW, BLUE, GREEN, PURPLE, RED, AMBER, GREY = (
    "#facc15", "#38bdf8", "#22c55e", "#a78bfa", "#ef4444", "#f59e0b", "#94a3b8")

CLK = 20.0          # ns, 50 MHz
TAP = 0.068         # ns, a buffer of the input lines, typical corner


def f(x: float) -> str:
    return f"{x:.2f}".rstrip("0").rstrip(".")


def text(x, y, s, color=TEXT, size=11, anchor="start", weight=None) -> str:
    w = f' font-weight="{weight}"' if weight else ""
    return (f'<text x="{f(x)}" y="{f(y)}" fill="{color}" font-size="{size}"'
            f' text-anchor="{anchor}"{w}>{escape(str(s))}</text>')


def line(x1, y1, x2, y2, color, width=1.0, dash=None, opacity=None) -> str:
    d = f' stroke-dasharray="{dash}"' if dash else ""
    o = f' stroke-opacity="{opacity}"' if opacity is not None else ""
    return (f'<line x1="{f(x1)}" y1="{f(y1)}" x2="{f(x2)}" y2="{f(y2)}" stroke="{color}"'
            f' stroke-width="{width}"{d}{o}/>')


def rect(x, y, w, h, fill, stroke=None, rx=0, opacity=None, width=1.0) -> str:
    s = f' stroke="{stroke}" stroke-width="{width}"' if stroke else ""
    o = f' fill-opacity="{opacity}"' if opacity is not None else ""
    return f'<rect x="{f(x)}" y="{f(y)}" width="{f(w)}" height="{f(h)}" rx="{rx}" fill="{fill}"{o}{s}/>'


class Figure:
    """A static layer and frames; frame i shows for durations[i] seconds, then the next."""

    def __init__(self, width: int, height: int, title: str, desc: str):
        self.w, self.h, self.title, self.desc = width, height, title, desc
        self.static: list[str] = []
        self.frames: list[list[str]] = []
        self.durations: list[float] = []
        self.poster = 0

    def frame(self, parts: list[str], seconds: float = 0.08) -> None:
        self.frames.append(parts)
        self.durations.append(seconds)

    def svg(self) -> str:
        out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
               f'width="{self.w}" height="{self.h}" role="img" aria-labelledby="t d" '
               f'font-family="{escape(MONO)}">',
               f'<title id="t">{escape(self.title)}</title><desc id="d">{escape(self.desc)}</desc>',
               rect(0.5, 0.5, self.w - 1, self.h - 1, BG, BORDER, rx=8)]
        out += self.static
        total = sum(self.durations)
        t = 0.0
        n = len(self.frames)
        for i, (parts, d) in enumerate(zip(self.frames, self.durations)):
            a, b = t / total, (t + d) / total
            t += d
            if n == 1:
                out += parts
                continue
            if i == 0:
                values, times = "1;0", f"0;{b:.5f}"
            elif i == n - 1:
                values, times = "0;1", f"0;{a:.5f}"
            else:
                values, times = "0;1;0", f"0;{a:.5f};{b:.5f}"
            out.append(f'<g opacity="{1 if i == self.poster else 0}">'
                       f'<animate attributeName="opacity" values="{values}" keyTimes="{times}" '
                       f'calcMode="discrete" dur="{total:.3f}s" repeatCount="indefinite"/>')
            out += parts
            out.append("</g>")
        out.append("</svg>")
        return "\n".join(out) + "\n"

    def save(self, name: str) -> None:
        OUT.mkdir(exist_ok=True)
        (OUT / name).write_text(self.svg())


class Wave:
    """Timing-diagram geometry: tracks stacked under an optional bracket row, time on x."""

    def __init__(self, width=696, t0=0.0, t1=1.0, tracks=3, left=96, right=18, top=34,
                 track_h=40, gap=18, bottom=28):
        self.w, self.t0, self.t1 = width, t0, t1
        self.left, self.right, self.top = left, right, top
        self.track_h, self.gap, self.bottom = track_h, gap, bottom
        self.h = top + tracks * track_h + (tracks - 1) * gap + bottom

    def x(self, t: float) -> float:
        return self.left + (t - self.t0) / (self.t1 - self.t0) * (self.w - self.left - self.right)

    def rails(self, i: int) -> tuple[float, float]:
        y = self.top + i * (self.track_h + self.gap)
        return y + 6, y + self.track_h - 4            # high, low

    def grid(self, step: float, label, every: int = 1) -> list[str]:
        out = []
        k = math.ceil(self.t0 / step)
        while k * step <= self.t1 + 1e-9:
            t = k * step
            x = self.x(t)
            out.append(line(x, self.top - 8, x, self.h - self.bottom + 4, RAIL, 1))
            if k % every == 0:
                out.append(text(x, self.h - 10, label(t), MUTED, 10, "middle"))
            k += 1
        return out

    def label(self, i: int, name: str, sub: str | None, color: str) -> list[str]:
        hi, lo = self.rails(i)
        mid = (hi + lo) / 2
        out = [text(self.left - 12, mid - 2 if sub else mid + 4, name, color, 11, "end", 700)]
        if sub:
            out.append(text(self.left - 12, mid + 11, sub, MUTED, 9.5, "end"))
        out.append(line(self.left, lo, self.w - self.right, lo, RAIL, 1))
        return out

    def signal(self, i: int, edges: list[tuple[float, int]], color: str, fill=True,
               width=2.0, slope=None, start=None, end=None, dash=None) -> list[str]:
        """edges: [(t, level)], the first at or before t0; drawn from start to end (t0, t1)."""
        t0, t1 = self.t0, self.t1
        self.t0 = t0 if start is None else start
        self.t1 = t1 if end is None else end
        try:
            return self._signal(i, edges, color, fill, width, slope, dash, t0, t1)
        finally:
            self.t0, self.t1 = t0, t1

    def _signal(self, i, edges, color, fill, width, slope, dash, t0, t1) -> list[str]:
        x = lambda t: self.left + (t - t0) / (t1 - t0) * (self.w - self.left - self.right)
        hi, lo = self.rails(i)
        y = lambda v: hi if v else lo
        slope = (t1 - t0) * 0.004 if slope is None else slope
        level = edges[0][1]
        for t, v in edges:
            if t <= self.t0:
                level = v
        pts = [(x(self.t0), y(level))]
        for t, v in edges:
            if t <= self.t0 or v == level or t > self.t1:
                continue
            pts += [(x(t - slope / 2), y(level)), (x(t + slope / 2), y(v))]
            level = v
        pts.append((x(self.t1), y(level)))
        d = " ".join(f"{'M' if k == 0 else 'L'}{f(px)},{f(py)}" for k, (px, py) in enumerate(pts))
        out = []
        if fill:
            out.append(f'<path d="{d} L{f(x(self.t1))},{f(lo)} L{f(x(self.t0))},{f(lo)} Z" '
                       f'fill="{color}" fill-opacity="0.07"/>')
        dd = f' stroke-dasharray="{dash}"' if dash else ""
        out.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}" '
                   f'stroke-linejoin="round" stroke-linecap="round"{dd}/>')
        return out

    def clock(self, i: int, period: float, color=BLUE, start=0.0) -> list[str]:
        edges = [(self.t0, 0)]
        k = math.floor((self.t0 - start) / period)
        while start + k * period <= self.t1:
            r = start + k * period
            edges += [(r, 1), (r + period / 2, 0)]
            k += 1
        out = self.signal(i, edges, color, fill=False, width=1.4, slope=period * 0.06)
        hi, lo = self.rails(i)
        cy = (hi + lo) / 2
        k = math.ceil((self.t0 - start) / period)
        while start + k * period <= self.t1:
            x = self.x(start + k * period)
            out.append(f'<path d="M{f(x - 3.2)},{f(cy + 2.5)} L{f(x)},{f(cy - 3.5)} '
                       f'L{f(x + 3.2)},{f(cy + 2.5)} Z" fill="{color}"/>')
            k += 1
        return out

    def bracket(self, t_a: float, t_b: float, label: str, color: str, row: int = 0) -> list[str]:
        """A span above the tracks, from t_a to t_b, with its label."""
        y = self.top - 16 - row * 16
        xa, xb = self.x(t_a), self.x(t_b)
        out = [line(xa, y, xb, y, color, 1.5),
               line(xa, y - 4, xa, y + 4, color, 1.5), line(xb, y - 4, xb, y + 4, color, 1.5)]
        out.append(text((xa + xb) / 2, y - 5, label, color, 10, "middle", 700))
        return out

    def span(self, i: int, t_a: float, t_b: float, label: str, color: str, above: bool = True) -> list[str]:
        """A measured span on track i: a bracket just above its high rail (or under its low one)."""
        hi, lo = self.rails(i)
        y = hi - 9 if above else lo + 9
        xa, xb = self.x(t_a), self.x(t_b)
        tick = -4 if above else 4
        out = [line(xa, y, xb, y, color, 1.4), line(xa, y, xa, y - tick, color, 1.4),
               line(xb, y, xb, y - tick, color, 1.4)]
        ty = y - 4 if above else y + 12
        out.append(text((xa + xb) / 2, ty, label, color, 10, "middle", 700))
        return out

    def marker(self, t: float, color: str, i_from: int = 0, i_to: int | None = None) -> list[str]:
        """A dashed vertical line at t across tracks i_from..i_to."""
        i_to = i_from if i_to is None else i_to
        y0 = self.rails(i_from)[0] - 4
        y1 = self.rails(i_to)[1] + 4
        x = self.x(t)
        return [line(x, y0, x, y1, color, 1.2, "3 3", 0.8)]


# ----------------------------------------------------------------------------------------------
# The figures


def clock_grid() -> None:
    """A change wanted between two clock edges: a clocked pin waits for the next edge, a placed
    one changes at its instant, to a tick."""
    w = Wave(t0=-6, t1=106, tracks=4, top=40)
    fig = Figure(w.w, w.h + 6, "A clocked pin against a placed one",
                 "The wanted instant sweeps from 4 to 86 ns. A clocked pin changes only on the next "
                 "rising edge of the 50 MHz clock, up to 20 ns late; Ticksplitter's pin changes at the "
                 "wanted instant, to a tick of 78 ps.")
    fig.static += w.grid(CLK, lambda t: f"{t:.0f} ns")
    fig.static += w.label(0, "CLOCK", "50 MHz", BLUE) + w.clock(0, CLK)
    fig.static += w.label(1, "WANTED", "the protocol", GREY)
    fig.static += w.label(2, "PIN", "clocked", YELLOW)
    fig.static += w.label(3, "PIN", "Ticksplitter", GREEN)
    sweep = [4 + k * 1.3 for k in range(64)]
    for k, t in enumerate(sweep):
        snapped = math.ceil(t / CLK - 1e-9) * CLK
        late = snapped - t
        parts = w.signal(1, [(w.t0, 0), (t, 1)], GREY)
        parts += w.signal(2, [(w.t0, 0), (snapped, 1)], YELLOW)
        parts += w.signal(3, [(w.t0, 0), (t, 1)], GREEN)
        parts += w.marker(t, GREY, 1, 3)
        if late > 0.3:
            parts += w.bracket(t, snapped, f"{late:.1f} ns late", RED)
        parts.append(text(w.w - w.right, w.rails(3)[0] - 6, "on time, to 78 ps", GREEN, 10, "end", 700))
        hold = 1.2 if k in (0, 17, 40) else 0.09
        if k == 17:
            fig.poster = len(fig.frames)
        fig.frame(parts, hold)
    fig.frames, fig.durations, fig.poster = [fig.frames[fig.poster]], [1.0], 0   # a still image
    fig.save("clock_grid.svg")


def delay_line() -> None:
    """An edge running down a chain of 16 buffers: each tap is the input, one buffer later."""
    n = 16
    left, right = 96, 18
    width = 696
    cell_w = (width - left - right) / n
    top = 30
    cells_h = 26
    w = Wave(t0=-0.1, t1=1.16, tracks=4, top=top + cells_h + 48, track_h=30, gap=12)
    fig = Figure(width, w.h + 4, "A delay line",
                 "An edge enters a chain of 16 buffers on the left and lights one tap every 68 ps; "
                 "below, the input and taps 4, 8 and 16 are the same edge, each a little later.")
    fig.static.append(text(left - 12, top + cells_h / 2 + 2, "IN →", YELLOW, 11, "end", 700))
    fig.static.append(text(left - 12, top + cells_h / 2 + 14, "16 buffers", MUTED, 9.5, "end"))
    for k in range(n):
        x = left + k * cell_w
        fig.static.append(rect(x + 2, top, cell_w - 4, cells_h, BG, DIM, rx=3))
        if (k + 1) % 4 == 0:
            fig.static.append(text(x + cell_w / 2, top + cells_h + 14, f"tap {k + 1}", MUTED, 9.5, "middle"))
    fig.static += w.grid(0.1, lambda t: f"{t * 1000:.0f} ps", every=2)
    taps = [(0, YELLOW), (4, BLUE), (8, GREEN), (16, PURPLE)]
    for i, (k, c) in enumerate(taps):
        fig.static += w.label(i, "IN" if k == 0 else f"TAP {k}", f"+{k * 68} ps", c)
        fig.static += w.signal(i, [(w.t0, 0), (k * TAP, 1)], c)
    for step in range(0, 61):
        t = step * 0.02
        reached = t / TAP
        parts = []
        for k in range(n):
            x = left + k * cell_w
            full = min(1.0, max(0.0, reached - k))
            if full > 0:
                parts.append(rect(x + 2, top, (cell_w - 4) * full, cells_h, YELLOW, rx=3,
                                  opacity=0.85 if full >= 1 else 0.45))
        got = min(n, int(reached + 1e-9))
        parts.append(text(width - right, top - 10,
                          f"t = {t * 1000:.0f} ps: the edge has passed {got} buffer{'s' if got != 1 else ''}",
                          YELLOW, 10.5, "end", 700))
        parts += w.marker(t, YELLOW, 0, 3)
        fig.frame(parts, 1.4 if step in (0, 60) else 0.07)
        if step == 22:
            fig.poster = len(fig.frames) - 1
    fig.save("delay_line.svg")


def sampled_input() -> None:
    """A pulse seen through a clocked input: its edges move to the next clock edge, and its
    width comes out as a whole number of clocks."""
    width = 33.1
    w = Wave(t0=-4, t1=96, tracks=3, top=22, track_h=40, gap=30)
    fig = Figure(w.w, w.h + 4, "A pulse through a clocked input",
                 "A 33.1 ns pulse slides along the clock. A clocked input sees each edge at the next "
                 "rising clock edge, so it measures 20 or 40 ns, never 33.1.")
    fig.static += w.grid(CLK, lambda t: f"{t:.0f} ns")
    fig.static += w.label(0, "CLOCK", "50 MHz", BLUE) + w.clock(0, CLK)
    fig.static += w.label(1, "INPUT", "the wire", GREY)
    fig.static += w.label(2, "SEEN", "clocked", YELLOW)
    for k in range(50):
        s0 = 3 + k * 0.42
        s1 = s0 + width
        r0, r1 = math.ceil(s0 / CLK) * CLK, math.ceil(s1 / CLK) * CLK
        parts = w.signal(1, [(w.t0, 0), (s0, 1), (s1, 0)], GREY)
        parts += w.signal(2, [(w.t0, 0), (r0, 1), (r1, 0)], YELLOW)
        parts += w.span(1, s0, s1, f"{width} ns", GREEN)
        parts += w.span(2, r0, r1, f"measured {r1 - r0:.0f} ns", RED)
        parts += w.marker(r0, YELLOW, 0, 2) + w.marker(r1, YELLOW, 0, 2)
        fig.frame(parts, 1.0 if k in (0, 49) else 0.09)
        if k == 10:
            fig.poster = len(fig.frames) - 1
    fig.save("sampled_input.svg")


def bar(x, y, w, h, n, filled, color, marks=()) -> list[str]:
    """A dense delay line of n taps as a ruler, the first `filled` taps lit."""
    out = [rect(x, y, w, h, BG, DIM, rx=3)]
    if filled > 0:
        out.append(rect(x, y, w * min(1.0, filled / n), h, color, rx=3, opacity=0.8))
    for k, label, c in marks:
        xk = x + w * k / n
        out += [line(xk, y - 4, xk, y + h + 4, c, 2), text(xk, y + h + 15, label, c, 10, "middle", 700)]
    return out


def edge_placer() -> None:
    """An instant in ticks splits into a clock edge and a fraction: a flip-flop launches the level
    on that edge, and a delay line delays it by the fraction."""
    taps_per_clock = 440
    w = Wave(t0=-4, t1=84, tracks=3, top=78, track_h=36, gap=16, bottom=104)
    fig = Figure(w.w, w.h, "The edge placer",
                 "The wanted instant, in ticks of 1/256 clock, splits into its clock (the high bits) "
                 "and its position inside the clock (the low 8 bits). A flip-flop launches the new "
                 "level on that clock edge; a delay line of 512 taps adds the rest, and the pin "
                 "changes at the instant.")
    fig.static += w.grid(CLK, lambda t: f"{t:.0f} ns")
    fig.static += w.label(0, "CLOCK", "50 MHz", BLUE) + w.clock(0, CLK)
    fig.static += w.label(1, "LAUNCH", "flip-flop", PURPLE)
    fig.static += w.label(2, "PIN", "placed", GREEN)
    by = w.h - 66
    fig.static.append(text(w.left - 12, by + 10, "LINE", YELLOW, 11, "end", 700))
    fig.static.append(text(w.left - 12, by + 23, "512 taps", MUTED, 9.5, "end"))
    lw = w.w - w.left - w.right
    for k in range(48):
        ticks = 330 + k * 17
        clk, frac = ticks >> 8, ticks & 255
        t = ticks * CLK / 256
        launch = clk * CLK
        tap = frac * taps_per_clock / 256
        parts = [text(w.left, 22, f"instant {ticks} ticks", TEXT, 12, "start", 700),
                 text(w.left + 190, 22, f"= {clk:b} {frac:08b}", MUTED, 12),
                 text(w.left, 44, f"clock {clk}", PURPLE, 11.5, "start", 700),
                 text(w.left + 90, 44, f"+ {frac} ticks", YELLOW, 11.5, "start", 700),
                 text(w.left + 220, 44, f"= {frac} × 440 / 256 = tap {tap:.0f}", MUTED, 11.5)]
        parts += w.signal(1, [(w.t0, 0), (launch, 1)], PURPLE)
        parts += w.signal(2, [(w.t0, 0), (t, 1)], GREEN)
        parts += w.span(2, launch, t, f"{frac} ticks", YELLOW)
        parts += w.marker(launch, PURPLE, 0, 1)
        parts += bar(w.left, by, lw, 16, 512, tap, YELLOW, [(tap, f"tap {tap:.0f}", GREEN)])
        fig.frame(parts, 1.3 if k in (0, 47) else 0.16)
        if k == 14:
            fig.poster = len(fig.frames) - 1
    fig.save("edge_placer.svg")


def snapshot() -> None:
    """The input line read at a clock edge: the taps the edge reached hold the new level, so
    their count tells how long before the clock it came."""
    n = 24
    width, left, right = 696, 96, 18
    cell_w = (width - left - right) / n
    top = 46
    w = Wave(t0=-2.2, t1=0.36, tracks=2, top=top + 82, track_h=32, gap=14)
    fig = Figure(width, w.h + 4, "Measuring an edge",
                 "An edge enters the input line; on the clock edge every latch closes at once, and "
                 "the taps the edge had reached tell how long before the clock it arrived.")
    fig.static.append(text(left - 12, top + 15, "LINE", YELLOW, 11, "end", 700))
    fig.static.append(text(left - 12, top + 28, "first 24 taps", MUTED, 9.5, "end"))
    for k in range(n):
        fig.static.append(rect(left + k * cell_w + 2, top, cell_w - 4, 26, BG, DIM, rx=3))
    fig.static += w.grid(0.2, lambda t: f"{t:+.1f} ns" if abs(t) > 1e-9 else "clock", every=2)
    fig.static += w.label(0, "CLOCK", "rising edge", BLUE)
    fig.static += w.signal(0, [(w.t0, 0), (0.0, 1)], BLUE, fill=False, width=1.4)
    fig.static += w.label(1, "INPUT", "the pin", GREY)
    for before in (1.13, 0.52, 1.61):
        t_in = -before
        for step in range(28):
            t = t_in + step * 0.06
            frozen = t >= 0
            now = min(t, 0.0)
            reached = max(0.0, (now - t_in) / TAP)
            parts = []
            for k in range(n):
                full = min(1.0, max(0.0, reached - k))
                if full > 0:
                    parts.append(rect(left + k * cell_w + 2, top, (cell_w - 4) * full, 26, YELLOW, rx=3,
                                      opacity=0.85 if full >= 1 else 0.45))
            parts += w.signal(1, [(w.t0, 0), (t_in, 1)], GREY)
            parts += w.marker(now, BLUE if frozen else GREY, 0, 1)
            if frozen:
                m = int(reached)
                est = (m + 0.5) * TAP
                parts.append(text(left, top - 14, "clock edge: every latch closes", BLUE, 11, "start", 700))
                parts.append(text(width - right, top - 14,
                                  f"{m} taps reached: ({m} + ½) × 68 ps = {est:.2f} ns before the clock",
                                  YELLOW, 11, "end", 700))
                parts += w.span(1, t_in, 0.0, f"{before:.2f} ns", GREEN)
                fig.frame(parts, 2.6)
                break
            got = int(reached)
            parts.append(text(width - right, top - 14, f"{got} tap{'' if got == 1 else 's'}",
                              YELLOW, 11, "end", 700))
            fig.frame(parts, 0.09)
    fig.poster = len(fig.frames) - 1
    fig.save("snapshot.svg")


def calibration() -> None:
    """The same edge in three corners: buffers change speed, the reference line counts how many
    taps half a clock holds, and the ratio gives the same instant."""
    corners = [("typical", 25, 68), ("slow, hot", 125, 109), ("fast, cold", -40, 46)]
    before = 4.0                                     # ns before the photo
    width, left, right = 696, 112, 18
    lw = width - left - right
    fig = Figure(width, 214, "Calibration",
                 "In three corners the buffers are 46, 68 or 109 ps. The reference line, fed by the "
                 "clock, counts the taps in half a clock (R); an edge 4 ns before the photo reaches m "
                 "taps. (m + 1/2) / R x 128 ticks is 51 ticks in every corner, while m x 68 ps would "
                 "be wrong by up to 60 %.")
    fig.static.append(text(left - 12, 62, "REFERENCE", BLUE, 11, "end", 700))
    fig.static.append(text(left - 12, 75, "half a clock", MUTED, 9.5, "end"))
    fig.static.append(text(left - 12, 122, "INPUT", YELLOW, 11, "end", 700))
    fig.static.append(text(left - 12, 135, "edge 4 ns ago", MUTED, 9.5, "end"))
    for name, temp, tap in corners:
        R = 10.0 / (tap / 1000)
        m = before / (tap / 1000)
        for grow in (0.25, 0.5, 0.75, 1.0):
            parts = [text(left, 26, f"buffer {tap} ps ({name}, {temp} °C)", TEXT, 12, "start", 700)]
            parts += bar(left, 56, lw, 16, 226, R * grow, BLUE)
            parts += bar(left, 116, lw, 16, 226, m * grow, YELLOW)
            if grow == 1.0:
                ticks = (int(m) + 0.5) / int(R) * 128
                naive = (int(m) + 0.5) * 0.068
                err = (naive - before) / before * 100
                parts.append(text(left + lw * R / 226 + 6, 69, f"R = {int(R)}", BLUE, 11, "start", 700))
                parts.append(text(left + lw * m / 226 + 6, 129, f"m = {int(m)}", YELLOW, 11, "start", 700))
                parts.append(text(left, 168, f"({int(m)} + ½) / {int(R)} × 128 = {ticks:.1f} ticks "
                                  f"= {ticks * CLK / 256:.2f} ns", GREEN, 12, "start", 700))
                bad = "" if abs(err) < 1 else f"   (assuming 68 ps: {naive:.2f} ns, {err:+.0f} %)"
                parts.append(text(left, 192, "the right answer in every corner" + bad,
                                  RED if bad else MUTED, 11))
                fig.frame(parts, 2.8)
            else:
                fig.frame(parts, 0.12)
    fig.poster = 3
    fig.save("calibration.svg")


def cursor_program() -> None:
    """The UART transmitter on the model, clock by clock: the program runs ahead of the pin,
    each `@t` write waits in the queue with its instant, the pin changes at it."""
    import sys
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root / "sim" / "model"), str(root / "test" / "shared")]
    from bench import Bench

    bit_units = 820                                  # 1640 ticks: a bit of 6.40625 clocks
    src = (root / "programs/uart/uart_tx.asm").read_text().replace(".x 55556", f".x {bit_units}")
    bench = Bench(n_sm=1)
    bench.load(0, src)
    bench.start()
    bench.send(0, [0x35])
    sm = bench.chip.sms[0]
    trace = []
    for _ in range(80):
        trace.append((sm.now >> 8, sm.pc, sm.T / 256, [t / 256 for t, *_ in sm.tw_queue]))
        bench.run(1)
    edges = [(t / 256, v) for t, v in bench.ticks(0)]
    start_bit = next(t for t, v in edges if v == 0)
    t_set = next(T for _, _, T, _ in trace if T)     # the first T the program set: the start bit
    base = round(t_set - start_bit)                  # the model's clock count minus the bench's

    listing = ["set pins, 1", "set pindirs, 1", "pull block", "time at least now + 768ticks",
               "set pins, 0 @t", "set y, 7", "time + x", "out pins, 1 @t", "jmp y--, bit",
               "time + x", "set pins, 1 @t", "time + x"]
    labels = {6: "bit:"}
    width, height = 880, 300
    w = Wave(width=width, t0=0, t1=72, tracks=2, left=380, right=18, top=64, track_h=40, gap=44,
             bottom=30)
    fig = Figure(width, height, "A program on a timeline",
                 "The UART transmitter running on the chip model, one frame a clock, with a bit of 6.4 "
                 "clocks. The program moves the cursor T one bit at a time and attaches each pin change "
                 "to it; the changes wait in a 4-entry queue and reach the pin at their instant, between "
                 "clock edges. When the queue is full the program stalls.")
    fig.static += w.grid(8, lambda t: f"{t:.0f}")
    fig.static.append(text(w.left - 12, w.h - 10, "clock", MUTED, 10, "end"))
    fig.static += w.label(0, "PIN", "tx", GREEN)
    fig.static += w.label(1, "QUEUE", "4 entries", PURPLE)
    fig.static.append(text(20, 30, "uart_tx.asm", MUTED, 11, "start", 700))
    for k, ins in enumerate(listing):
        y = 52 + k * 19
        fig.static.append(text(20, y, labels.get(k, ""), MUTED, 11))
        fig.static.append(text(58, y, ins, TEXT, 11.5))
    last = len(trace)
    for i, (clk, pc, T, queue) in enumerate(trace):
        now = clk - base
        if now > w.t1 - 1:
            last = i
            break
        parts = [rect(14, 52 + pc * 19 - 14, 330, 19, YELLOW, rx=3, opacity=0.18),
                 rect(14, 52 + pc * 19 - 14, 3, 19, YELLOW)]
        prev = trace[i - 1][1] if i else None
        nxt = trace[i + 1][1] if i + 1 < len(trace) else None
        if nxt == pc and pc in (2, 7, 10, 4):
            why = "waits for a byte" if pc == 2 else "stalls: the queue is full"
            parts.append(text(58, 52 + len(listing) * 19 + 8, why, AMBER, 11, "start", 700))
        parts += w.signal(0, [(w.t0, 1)] + edges, GREEN, end=now)
        if queue:
            parts += w.signal(0, [(w.t0, 1)] + edges, PURPLE, fill=False, width=1.6, start=now,
                              end=max(queue) - base, dash="4 3")
        hi, lo = w.rails(1)
        for k, q in enumerate(queue):
            x = w.x(q - base)
            parts.append(line(x, w.rails(0)[0] - 4, x, lo, PURPLE, 1.3, "4 3"))
            parts.append(rect(x - 3, hi + 6, 6, lo - hi - 12, PURPLE, rx=2, opacity=0.8))
        if T:
            x = w.x(T - base)
            parts.append(f'<path d="M{f(x - 6)},{f(w.top - 22)} L{f(x + 6)},{f(w.top - 22)} '
                         f'L{f(x)},{f(w.top - 12)} Z" fill="{YELLOW}"/>')
            parts.append(text(x, w.top - 27, "T", YELLOW, 11, "middle", 700))
        xn = w.x(now)
        parts.append(line(xn, w.top - 10, xn, w.h - w.bottom + 4, BLUE, 1.6))
        parts.append(text(xn - 4, w.top - 14, "now", BLUE, 10, "end", 700))
        parts.append(text(w.left, 22, f"clock {now}   queue {len(queue)} / 4", MUTED, 11, "start"))
        fig.frame(parts, 0.42)
        if now == 30:
            fig.poster = len(fig.frames) - 1
    fig.durations[-1] = 2.5
    fig.save("cursor_program.svg")


def timestamps_rx() -> None:
    """A UART byte received as edge instants: the time between two edges, in bits, is how many
    equal bits lie between them."""
    bit_us = 1e6 / 115200
    byte = 0x35
    levels = [0] + [(byte >> k) & 1 for k in range(8)] + [1]          # start, data LSB first, stop
    names = ["start"] + [f"b{k}" for k in range(8)] + ["stop"]
    t_start = 6.0
    edges = [(-100.0, 1)]
    for k, v in enumerate(levels):
        if v != edges[-1][1]:
            edges.append((t_start + k * bit_us, v))
    w = Wave(t0=0, t1=t_start + 11 * bit_us, tracks=1, left=90, top=40, track_h=46, bottom=104)
    fig = Figure(w.w, w.h, "Receiving with timestamps",
                 "A UART byte, 0x35, arrives at 115200 baud. Every edge comes with its instant; the time "
                 "from one edge to the next, divided by the bit time, is the number of equal bits "
                 "between them, so the byte is read without sampling the line.")
    fig.static += w.grid(bit_us * 2, lambda t: f"{t:.0f} µs", every=1)
    fig.static += w.label(0, "RX", "the wire", GREY)
    fig.static += w.signal(0, edges, GREY)
    for k, nm in enumerate(names):
        fig.static.append(text(w.x(t_start + (k + 0.5) * bit_us), w.rails(0)[1] + 14, nm, DIM, 9, "middle"))
    hi, lo = w.rails(0)
    got = ""
    for i in range(1, len(edges) + 1):
        parts = []
        for j in range(1, min(i, len(edges) - 1) + 1):
            t = edges[j][0]
            x = w.x(t)
            parts.append(line(x, hi - 10, x, lo + 2, YELLOW, 1.4))
            parts.append(f'<circle cx="{f(x)}" cy="{f(hi - 12)}" r="3" fill="{YELLOW}"/>')
            parts.append(text(x, hi - 18, f"E{j}", YELLOW, 10, "middle", 700))
        bits = ""
        for j in range(1, min(i, len(edges) - 1)):
            a, b = edges[j][0], edges[j + 1][0]
            n = round((b - a) / bit_us)
            lv = edges[j][1]
            seg = str(lv) * n
            bits += seg
            y = lo + 34
            xa, xb = w.x(a), w.x(b)
            parts += [line(xa + 2, y, xb - 2, y, GREEN, 1.4), line(xa + 2, y - 4, xa + 2, y + 4, GREEN, 1.4),
                      line(xb - 2, y - 4, xb - 2, y + 4, GREEN, 1.4)]
            parts.append(text((xa + xb) / 2, y - 6, f"{(b - a):.1f} µs", GREEN, 9.5, "middle"))
            parts.append(text((xa + xb) / 2, y + 16, f"{n} × {lv}", TEXT, 11, "middle", 700))
        if i >= len(edges):
            data = bits[1:9]
            value = int(data[::-1], 2)
            parts.append(text(w.left, lo + 70, f"bits after the start bit, LSB first: {data}  =  0x{value:02X}",
                              GREEN, 12, "start", 700))
            fig.frame(parts, 3.0)
        else:
            parts.append(text(w.left, lo + 70, "time between edges ÷ bit time (8.68 µs) = bits",
                              MUTED, 11, "start"))
            fig.frame(parts, 0.9)
    fig.poster = len(fig.frames) - 1
    fig.save("timestamps_rx.svg")


def cable_skew() -> None:
    """One edge to two pins, one through a cable: a clocked chip sees 20 or 40 ns depending on
    where the edge falls; the instants differ by the cable's delay wherever it falls."""
    delay = 21.09                                   # ns: about 4 m of coaxial cable
    w = Wave(t0=0, t1=100, tracks=3, left=110, right=32, top=40, track_h=36, gap=22, bottom=64)
    fig = Figure(w.w, w.h, "A cable's delay, measured",
                 "One edge reaches pin A directly and pin B through about 4 m of cable. Counting "
                 "clocks, the delay comes out as 20 or 40 ns depending on where the edge falls. "
                 "Subtracting the two edge instants gives 270 ticks, 21.09 ns, wherever it falls.")
    fig.static += w.grid(20, lambda t: f"{t:.0f} ns")
    fig.static += w.label(0, "CLOCK", "50 MHz", BLUE)
    fig.static += w.label(1, "PIN A", "direct", YELLOW)
    fig.static += w.label(2, "PIN B", "via cable", PURPLE)
    fig.static += w.clock(0, CLK)
    starts = [3 + k * 0.5 for k in range(0, 75)]
    for k, t in enumerate(starts):
        tb = t + delay
        parts = w.signal(1, [(w.t0, 0), (t, 1)], YELLOW) + w.signal(2, [(w.t0, 0), (tb, 1)], PURPLE)
        parts += w.marker(t, YELLOW, 1, 2) + w.marker(tb, PURPLE, 2, 2)
        parts += w.span(2, t, tb, "", GREEN)
        parts.append(text(w.x(tb) + 10, w.rails(2)[0] - 9, f"E_B - E_A = {round(delay / CLK * 256)} ticks",
                          GREEN, 10, "start", 700))
        ca, cb = math.ceil(t / CLK) * CLK, math.ceil(tb / CLK) * CLK
        y = w.rails(2)[1] + 30
        parts.append(text(w.left, y, f"counting clocks: {cb - ca:.0f} ns", RED, 11.5, "start", 700))
        parts.append(text(w.w - w.right, y, f"with instants: {delay:.2f} ns", GREEN, 11.5, "end", 700))
        fig.frame(parts, 0.09)
        if abs(t - 12) < 0.01:
            fig.poster = k
    fig.save("cable_skew.svg")


def judges() -> None:
    """Every check has an independent judge: who checks what, one pair lit at a time."""
    rows = [
        ("ISA.md + HOST.md", "the written rules", "Python model", "conformance tests, instruction by instruction", YELLOW),
        ("Python model", "the runnable rules", "Verilog", "lockstep: every pin, every clock", BLUE),
        ("reference devices", "from the protocol specs", "programs", "a CAN node, a USB host, an I2C target...", GREEN),
        ("sigrok decoders", "written by another project", "programs' pins", "must read the same data", GREEN),
        ("planted bugs", "mutants of the RTL", "the harnesses", "a harness that passes may not look", RED),
        ("routed delays", "the layout's SDF, 3 corners", "delay lines", "gate level, intervals to the tap", PURPLE),
        ("a Pico's UART, SPI, I2C", "and a logic analyzer", "the FPGA board", "hardware written by other people", AMBER),
    ]
    width, top, row_h = 880, 58, 44
    height = top + len(rows) * row_h + 20
    fig = Figure(width, height, "Every check has an independent judge",
                 "Who checks what: the documents check the model, the model checks the Verilog, devices "
                 "written from the protocol specifications and another project's decoders check the "
                 "programs, planted bugs check the harnesses, routed delays check the delay lines, and "
                 "other people's hardware checks the board.")
    xa, wa, xb, wb = 20, 230, 340, 170
    fig.static.append(text(xa, 34, "THE JUDGE", MUTED, 10.5, "start", 700))
    fig.static.append(text(xb, 34, "CHECKS", MUTED, 10.5, "start", 700))
    fig.static.append(text(xb + wb + 24, 34, "HOW", MUTED, 10.5, "start", 700))
    for i, (ja, jsub, what, how, c) in enumerate(rows):
        y = top + i * row_h
        fig.static.append(rect(xa, y, wa, row_h - 10, c, c, rx=6, opacity=0.08, width=1.2))
        fig.static.append(text(xa + 12, y + 15, ja, c, 11.5, "start", 700))
        fig.static.append(text(xa + 12, y + 28, jsub, MUTED, 9.5))
        fig.static.append(line(xa + wa + 6, y + 17, xb - 12, y + 17, c, 1.4, opacity=0.5))
        fig.static.append(f'<path d="M{xb - 6},{y + 17} L{xb - 14},{y + 12.5} L{xb - 14},{y + 21.5} Z" '
                          f'fill="{c}" fill-opacity="0.5"/>')
        fig.static.append(rect(xb, y, wb, row_h - 10, "#1a1c21", "#475569", rx=6, width=1.2))
        fig.static.append(text(xb + wb / 2, y + 21, what, TEXT, 11.5, "middle", 700))
        fig.static.append(text(xb + wb + 24, y + 21, how, GREY, 10.5))
    for i, (*_, c) in enumerate(rows):
        y = top + i * row_h
        fig.frame([rect(xa - 4, y - 4, width - 2 * xa + 8, row_h - 2, c, c, rx=8, opacity=0.06, width=1.6)], 1.6)
    fig.frame([], 1.2)
    fig.poster = len(fig.frames) - 1
    fig.save("judges.svg")


if __name__ == "__main__":
    clock_grid()
    delay_line()
    sampled_input()
    edge_placer()
    snapshot()
    calibration()
    cursor_program()
    timestamps_rx()
    cable_skew()
    judges()
    for p in sorted(OUT.glob("*.svg")):
        print(f"{p.relative_to(OUT.parent.parent)}  {p.stat().st_size // 1024} KB")
