"""Builds docs/architecture.svg, the whole system, for ARCHITECTURE.md. Written for developers new to
digital logic: every acronym is spelled out in the drawing or in its legend.

    python3 docs/diagrams.py
"""
from html import escape
from pathlib import Path

HERE = Path(__file__).resolve().parent

STYLE = """
.bg { fill: #121316; stroke: #282a30; stroke-width: 1; }
text { font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; fill: #e0e0e0; }
.h { font-size: 15px; font-weight: 700; }
.d { font-size: 13px; fill: #cbd5e1; }
.small { font-size: 11.5px; fill: #64748b; }
.ld { font-size: 12.5px; fill: #38bdf8; }
.lc { font-size: 12.5px; fill: #94a3b8; }
.term { font-size: 12.5px; font-weight: 700; fill: #facc15; }
.def { font-size: 12.5px; fill: #cbd5e1; }
.group { font-size: 12.5px; font-weight: 700; fill: #94a3b8; }
.chiptitle { font-size: 17px; font-weight: 700; }
.smtitle { font-size: 15px; font-weight: 700; }
.b { fill: #1a1c21; stroke: #475569; stroke-width: 1.5; }
.bar { fill: #1e2127; stroke: #475569; stroke-width: 1.5; }
.chip { fill: #16181c; stroke: #94a3b8; stroke-width: 2.5; }
.sm { fill: #1a1c21; stroke: #64748b; stroke-width: 1.8; }
.core { fill: #16181c; stroke: #334155; stroke-width: 1.2; stroke-dasharray: 5 4; }
.q { fill: rgba(56,189,248,0.10); stroke: #38bdf8; stroke-width: 1.5; }
.pau { fill: rgba(34,197,94,0.10); stroke: #22c55e; stroke-width: 1.5; }
.time { fill: rgba(167,139,250,0.10); stroke: #a78bfa; stroke-width: 1.8; }
.sel { fill: rgba(250,204,21,0.12); stroke: #facc15; stroke-width: 1.5; }
.legend { fill: #16181c; stroke: #334155; stroke-width: 1.2; }
.data { fill: none; stroke: #38bdf8; stroke-width: 2.2; }
.ctl { fill: none; stroke: #64748b; stroke-width: 1.6; }
.dash { fill: none; stroke: #38bdf8; stroke-width: 1.8; stroke-dasharray: 6 5; }
.ah-data, .ah-dash { fill: #38bdf8; }
.ah-ctl { fill: #64748b; }
.cell { fill: #1a1c21; stroke: #facc15; stroke-width: 1.3; }
"""


class Drawing:
    def __init__(self, w, h, title, desc):
        self.w, self.h, self.title, self.desc, self.p = w, h, title, desc, []

    def add(self, s):
        self.p.append(s)

    def text(self, x, y, s, cls="d", anchor="start"):
        self.add(f'<text x="{x}" y="{y}" class="{cls}" text-anchor="{anchor}">{escape(s)}</text>')

    def box(self, x, y, w, h, title, lines=(), cls="b", gap=17, tcls="h"):
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" class="{cls}"/>')
        n = 1 + len(lines)
        y0 = y + h / 2 - (n - 1) * gap / 2 + 5
        if title:
            self.text(x + w / 2, y0, title, tcls, "middle")
        for i, ln in enumerate(lines):
            self.text(x + w / 2, y0 + (i + (1 if title else 0)) * gap, ln, "d", "middle")

    def sel(self, x, y, h, inputs, label=None, w=30, gap=None):
        """Selector (multiplexer): inputs on the left, one output in the middle of the right side.
        Returns the output point."""
        self.add(f'<polygon points="{x},{y} {x + w},{y + 14} {x + w},{y + h - 14} {x},{y + h}" class="sel"/>')
        if label:
            self.text(x + w / 2, y - 8, label, "small", "middle")
        gap = gap or (h - 24) / max(1, len(inputs) - 1) if len(inputs) > 1 else 0
        for i, s in enumerate(inputs):
            yy = y + 12 + i * gap if len(inputs) > 1 else y + h / 2
            if s:
                self.text(x - 10, yy + 4, s, "d", "end")
            self.arrow([(x - 8, yy), (x - 1, yy)], "ctl", head=False)
        return x + w, y + h / 2

    def arrow(self, pts, kind="data", label=None, at=None, anchor="middle", both=False, head=True):
        d = " ".join(f"{x},{y}" for x, y in pts)
        m = (f' marker-end="url(#{kind})"' if head else "") + (f' marker-start="url(#{kind}s)"' if both else "")
        self.add(f'<polyline points="{d}" class="{kind}"{m}/>')
        if label:
            self.text(at[0], at[1], label, "ld" if kind in ("data", "dash") else "lc", anchor)

    def table(self, x, y, rows, cols, gap=24):
        """Rows of cells, left-aligned at the column x positions; the second cell in bold."""
        for i, row in enumerate(rows):
            for k, cell in enumerate(row):
                self.text(cols[k], y + i * gap, cell, "term" if k == 1 else "def")

    def legend(self, x, y, w, symbols, terms, cols=2):
        """Symbols on the first row, then the terms in columns."""
        rows = (len(terms) + cols - 1) // cols
        h = 58 + rows * 21
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" class="legend"/>')
        self.text(x + 16, y + 24, "Legend", "group")
        sx = x + 90
        for kind, s in symbols:
            yy = y + 20
            if kind == "sel":
                self.add(f'<polygon points="{sx},{yy - 10} {sx + 16},{yy - 4} {sx + 16},{yy + 4} {sx},{yy + 10}" class="sel"/>')
            else:
                self.arrow([(sx, yy), (sx + 34, yy)], kind)
            self.text(sx + (24 if kind == "sel" else 44), yy + 4, s, "def")
            sx += (24 if kind == "sel" else 44) + 7.2 * len(s) + 30
        colw = (w - 32) / cols
        for i, (t, dfn) in enumerate(terms):
            cx, cy = x + 16 + (i // rows) * colw, y + 54 + (i % rows) * 21
            self.add(f'<text x="{cx}" y="{cy}" class="def"><tspan class="term">{escape(t)}</tspan>'
                     f'  {escape(dfn)}</text>')
        return h

    def svg(self):
        defs = "".join(
            f'<marker id="{k}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="{s}" markerHeight="{s}" orient="auto">'
            f'<path d="M0,0 L10,5 L0,10 z" class="ah-{k}"/></marker>'
            f'<marker id="{k}s" viewBox="0 0 10 10" refX="1" refY="5" markerWidth="{s}" markerHeight="{s}" orient="auto">'
            f'<path d="M10,0 L0,5 L10,10 z" class="ah-{k}"/></marker>'
            for k, s in (("data", 6), ("ctl", 7), ("dash", 6)))
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" '
                f'height="{self.h}" role="img" aria-labelledby="t d">\n<title id="t">{escape(self.title)}</title>\n'
                f'<desc id="d">{escape(self.desc)}</desc>\n<style>{STYLE}</style>\n<defs>{defs}</defs>\n'
                f'<rect x="0" y="0" width="{self.w}" height="{self.h}" rx="8" class="bg"/>\n'
                + "\n".join(self.p) + "\n</svg>\n")


DATA_CTL = [("data", "data"), ("ctl", "control, settings")]
SELECTOR = ("sel", "selector: passes one input, chosen by the instruction")


# ---------------------------------------------------------------------- the whole system

def architecture():
    g = Drawing(1640, 820, "Ticksplitter architecture",
                "A host microcontroller talks over SPI to the Ticksplitter chip. Inside, a host interface "
                "feeds one state machine on the Tiny Tapeout chip (the ISA and model also support 2 or 4). "
                "The state machine shifts data out of a TX FIFO through its OSR and into an RX FIFO through "
                "its ISR, and runs a program whose time registers say when: pin writes wait in a 4-entry "
                "queue for their instant, input edges arrive on channels A and B as events with their "
                "instant. The time front end holds 2 timed outputs, 2 timed inputs, and 1 shared reference "
                "line calibrating both to 78 ps ticks; the PAU is a parametric line layer timed in ticks. "
                "Pin control connects 16 pin positions (14 usable on the chip) to the circuit.")
    g.add('<g transform="translate(20,-40)">')
    # legend, centred
    g.arrow([(520, 90), (570, 90)], "data"); g.text(580, 95, "data")
    g.arrow([(680, 90), (730, 90)], "ctl"); g.text(740, 95, "control, settings")
    g.add('<rect x="910" y="80" width="34" height="20" rx="4" class="time"/>')
    g.text(954, 95, "time as data (78 ps ticks)")
    # host
    g.box(20, 335, 200, 250, "Your microcontroller", ["(the host)", "", "loads the program", "sets the options",
                                                      "sends and receives data", "reacts to HOST_IRQ"])
    # chip
    g.add('<rect x="300" y="120" width="1035" height="700" rx="14" class="chip"/>')
    g.arrow([(220, 420), (318, 420)], "ctl", both=True)
    g.text(262, 407, "SPI", "lc", "middle"); g.text(262, 441, "4 wires", "small", "middle")
    g.arrow([(318, 495), (222, 495)], "ctl")
    g.text(262, 482, "interrupt", "lc", "middle"); g.text(262, 516, "HOST_IRQ", "small", "middle")
    g.text(322, 150, "Ticksplitter chip", "chiptitle")
    g.box(320, 170, 130, 630, "Host interface", ["SPI + registers", "", "write program", "set options",
                                                 "start / stop / step", "move FIFO data", "read status"],
          cls="bar", gap=19)
    g.box(1030, 170, 135, 630, "Time front end", ["now: chip time", "ticks of 78 ps", "",
                                                  "2 timed inputs:", "226-tap line,", "two latch banks", "",
                                                  "2 timed outputs:", "512-tap edge", "placers", "",
                                                  "1 reference line:", "calibrates both", "every 256 clocks"],
          cls="time", gap=19)
    g.box(1195, 170, 120, 630, "Pin control", ["16 positions", "(14 on chip)", "", "direction",
                                               "polarity (PIN_INV)", "open drain", "input sync", "(2 clocks)"],
          cls="bar", gap=19)
    g.arrow([(1167, 460), (1193, 460)], "data", both=True)
    # state machine
    g.add('<rect x="475" y="176" width="530" height="562" rx="12" class="sm"/>')
    g.text(495, 204, "State machine", "smtitle")
    g.text(985, 204, "one instruction per clock: computes, schedules ahead", "small", "end")
    g.box(495, 226, 130, 76, "TX FIFO", ["data to send", "13 to 253 words"], cls="q", gap=18)
    g.box(665, 226, 130, 76, "OSR", ["shifts the bits", "out, one by one"], cls="q", gap=18)
    g.arrow([(452, 264), (493, 264)]); g.arrow([(625, 264), (663, 264)])
    g.box(835, 226, 150, 76, "Timed writes", ["pins at instant T", "4-entry queue"], cls="time", gap=18)
    g.arrow([(795, 264), (833, 264)])
    g.arrow([(985, 264), (1028, 264)], "data", "edges", (1006, 254))
    g.box(495, 632, 130, 76, "RX FIFO", ["data received", "13 to 253 words"], cls="q", gap=18)
    g.box(665, 632, 130, 76, "ISR", ["collects the bits", "in, one by one"], cls="q", gap=18)
    g.arrow([(1028, 690), (797, 690)], "data", "IN @t: pins at instant T", (912, 710))
    g.arrow([(663, 670), (627, 670)]); g.arrow([(493, 670), (452, 670)])
    # PAU: parametric line layer timed in ticks
    g.box(835, 346, 150, 174, "PAU", ["line layer:", "codes, stuffing,", "CRC, monitor,", "H in ticks,",
                                       "ch A/B, timed out"], cls="pau", gap=19)
    g.arrow([(815, 264), (815, 379), (833, 379)])
    g.text(822, 339, "or", "ld")
    g.arrow([(985, 404), (1028, 404)]); g.arrow([(1028, 464), (987, 464)])
    g.arrow([(835, 494), (815, 494), (815, 650), (797, 650)])
    # events
    g.box(835, 542, 150, 68, "Events A, B", ["edge + its instant", "4-deep queues"], cls="time", gap=18)
    g.arrow([(1028, 576), (987, 576)], "data", "edges", (1006, 566))
    # core
    g.add('<rect x="495" y="324" width="310" height="284" rx="10" class="core"/>')
    g.text(510, 346, "Core: executes your program", "group")
    g.box(510, 360, 135, 66, "Program", ["256 instructions"], gap=19)
    g.box(660, 360, 130, 66, "Control", ["decodes, stalls"], gap=19)
    g.box(510, 442, 135, 66, "Time", ["T, S, E, H, U"], cls="time", gap=19)
    g.box(660, 442, 130, 66, "X, Y + ALU", ["counters, math"], gap=19)
    g.box(510, 524, 135, 66, "Conditions", ["4 tests: pins, flags"], gap=19)
    g.box(660, 524, 130, 66, "IRQ flags", ["8 signals"], gap=19)
    g.arrow([(645, 393), (658, 393)], "ctl"); g.arrow([(452, 393), (508, 393)], "ctl")
    g.arrow([(730, 324), (730, 304)], "ctl"); g.text(738, 318, "out", "lc")
    g.arrow([(730, 608), (730, 630)], "ctl"); g.text(738, 624, "in", "lc")
    g.arrow([(833, 584), (807, 584)], "ctl")
    # 1-SM chip / multi-SM model note
    g.add('<rect x="475" y="756" width="530" height="44" rx="8" class="legend"/>')
    g.text(740, 782, "1 state machine on the Tiny Tapeout chip  (ISA & model also allow 2 or 4, sharing now & pins)",
           "small", "middle")
    # circuit
    g.arrow([(1315, 460), (1413, 460)], "data", both=True)
    g.text(1364, 447, "14 pins", "ld", "middle"); g.text(1364, 481, "uio, uo, ui", "small", "middle")
    g.box(1415, 340, 160, 240, "Your circuit", ["", "LEDs, sensors,", "displays, radios,", "buses: UART, SPI,",
                                                "I2C, USB, CAN, …"])
    g.add("</g>")
    return g


if __name__ == "__main__":
    (HERE / "architecture.svg").write_text(architecture().svg())
    print("ok")
