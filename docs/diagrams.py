"""Builds the documentation diagrams: docs/architecture.svg (the whole system, Ticksplitter) and one detailed
diagram per block in docs/blocks/. Written for developers new to digital logic:
every acronym is spelled out in the drawing or in its legend.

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


# ---------------------------------------------------------------------- program and control

def core():
    g = Drawing(1240, 735, "Program and control",
                "The state machine runs one 16-bit instruction every clock with no clock divider, no pages, "
                "and no delay or side-set field. An 8-bit PC addresses all 256 instructions. Bits 15 to 13 "
                "are the opcode; bits 12 to 0 carry the fields. Time registers T, S, E, H, U and passed "
                "schedule actions into a 4-entry timed-write queue, and every stall has a known cause.")
    g.text(40, 36, "One instruction every clock — no clock divider, no pages, no delay or side-set field", "group")
    ox, oy = g.sel(290, 70, 190, ["PC + 1 (wrap_top → wrap_bottom)", "JMP target (0 … 255)",
                                  "OUT PC (value[7:0])", "host write (stopped) / RESET → 0"],
                   label="next instruction")
    g.arrow([(ox, oy), (368, oy)])
    g.box(370, 130, 125, 70, "PC", ["Program Counter", "8 bits: 0 … 255"])
    g.arrow([(495, 165), (548, 165)], "data", "address", (521, 155))
    g.box(550, 115, 175, 100, "Program memory", ["256 instructions", "16 bits each", "written by host"])
    g.arrow([(725, 165), (788, 165)], "data", "16-bit word", (756, 155))
    g.add('<line x1="790" y1="100" x2="790" y2="230" class="data"/>')
    g.text(798, 104, "bits 15–13", "ld")
    g.arrow([(790, 112), (878, 112)])
    g.box(880, 70, 320, 86, "Control", ["8 opcodes: JMP, TIME, IN, OUT,", "ALU, WAIT, CTRL, SET · decodes or stalls"])
    g.text(798, 206, "bits 12–0", "ld")
    g.arrow([(790, 214), (878, 214)])
    g.box(880, 178, 320, 72, "Opcode fields", ["@t / @t+, operands, immediates,", "jump target 0 … 255, count, slot …"])

    # Time, timed-write queue, stalls
    g.add('<rect x="40" y="295" width="370" height="270" rx="8" class="time"/>')
    g.text(225, 324, "Time: cursor and registers", "h", "middle")
    time_rows = [
        ("now", "32-bit chip ticks (+256 / clock)"),
        ("T", "32-bit cursor: next timed instant"),
        ("passed", "1-bit sticky flag when now ≥ T"),
        ("S", "16-bit step: @t+ adds S << U"),
        ("U", "4-bit unit (host): scales d by 2^U"),
        ("E", "32-bit instant of last WAIT event"),
        ("H", "32-bit PAU half-bit in ticks"),
    ]
    for i, (k, v) in enumerate(time_rows):
        y = 358 + i * 28
        g.text(62, y, k, "term"); g.text(124, y, v, "def")

    g.arrow([(410, 420), (443, 420)], "data", "T", (426, 410))

    g.add('<rect x="445" y="295" width="345" height="270" rx="8" class="time"/>')
    g.text(617.5, 324, "Timed-write queue (4 entries)", "h", "middle")
    q_lines = [
        "• fed by SET / OUT pins & pindirs @t / @t+",
        "• holds T, latch, pin mask, value",
        "• on time: passed = 0 & (T − now) ≥ 512",
        "• pops [now+256, now+512) → timed outputs",
        "• non-timed / pindirs: rounded up to s(T)",
        "• late (< 2 clks / conflict) → sticky late",
        "• untimed pin writes stall until empty",
    ]
    for i, ln in enumerate(q_lines):
        g.text(463, 358 + i * 28, ln, "def")

    g.add('<rect x="825" y="295" width="375" height="270" rx="8" class="b"/>')
    g.text(1012.5, 324, "Known stalls (PC holds)", "h", "middle")
    stalls = [
        "• WAIT (until t, event, or condition)",
        "• PULL empty TX FIFO / PUSH full RX FIFO",
        "• timed write while 4-entry queue is full",
        "• untimed pin write while queue not empty",
        "• IN pins @t waiting for s(T) + 512",
        "• irq wait n while flag n is set",
        "• PAU TX/RX queue or CRC action",
    ]
    for i, ln in enumerate(stalls):
        g.text(843, 358 + i * 28, ln, "def")

    g.arrow([(1200, 112), (1222, 112), (1222, 425), (1202, 425)], "ctl")

    g.legend(40, 595, 1160, DATA_CTL + [SELECTOR],
             [("PC", "8-bit Program Counter (0 … 255, no pages)"),
              ("now", "32-bit chip tick counter (+256 / clock)"),
              ("T / S / U", "cursor / step / unit (d << U ticks)"),
              ("@t / @t+", "timed action at T / then T += S << U"),
              ("passed / late", "sticky now ≥ T / missed 2-clock lead"),
              ("s(T)", "first rising clock ≥ T: (T + 255) & ~255")],
             cols=3)
    return g


# ---------------------------------------------------------------------- X, Y and ALU

def alu():
    g = Drawing(1240, 1045, "X, Y and the ALU",
                "X and Y are two 16-bit working registers loaded by SET 0..255, ALU, OUT, JMP decrement, "
                "TIME measure, or host write. The ALU combines destination D and source S in one clock. "
                "The TIME instruction computes 32-bit cursor instants T, sets step S or PAU half-bit H, "
                "and measures intervals into X or Y.")
    g.text(40, 36, "X and Y: two 16-bit working registers (counters, durations, temporary values)", "group")
    ox, oy = g.sel(290, 58, 178, ["SET: constant 0 … 255", "ALU result", "bits taken by OUT",
                                  "X − 1 (JMP X--: count down)", "TIME measure: (E or now − T) >> U",
                                  "host write (SM stopped)"], label="what X loads")
    g.arrow([(ox, oy), (378, oy)])
    g.box(380, 112, 90, 70, "X", ["16 bits"])
    g.text(425, 204, "Y: same selector", "small", "middle")
    g.text(425, 220, "also TIME duration d", "small", "middle")
    g.arrow([(470, 147), (548, 147)])
    g.box(550, 74, 230, 146, "Comparisons", ["X == 0,  Y == 0", "X == Y", "bit n of X or Y"], gap=22)
    g.arrow([(780, 147), (898, 147)], "ctl", "to conditions", (839, 137))
    g.box(900, 112, 300, 70, "", ["used by JMP and WAIT, e.g.", "jmp y--, bit   ·   wait 1 cond0"])

    g.text(40, 268, "ALU: Arithmetic Logic Unit, one operation per instruction:  destination = D  op  S", "group")
    ox, oy = g.sel(260, 294, 174, ["pins (outputs)", "pin directions", "X", "Y", "ISR", "OSR", "NULL → 0", "COND → 0"],
                   label="D: current value of destination")
    g.arrow([(ox, oy), (330, oy), (330, 444), (398, 444)])
    ox2, oy2 = g.sel(260, 496, 174, ["pins (gpio_in)", "pin directions", "X", "Y", "ISR", "OSR", "NULL → 0", "STATUS"],
                     label="S: the source")
    g.arrow([(ox2, oy2), (330, oy2), (330, 544), (398, 544)])
    g.add('<polygon points="400,394 500,444 500,544 400,594 400,514 422,494 400,474" class="sel"/>')
    g.text(458, 499, "ALU", "h", "middle")
    g.arrow([(450, 646), (450, 574)], "ctl")
    g.text(450, 663, "operation (opcode 100)", "small", "middle")
    g.arrow([(500, 494), (578, 494)], "data", "result", (539, 484))
    g.add('<line x1="580" y1="372" x2="580" y2="622" class="data"/>')
    outs = ["X or Y", "ISR (count = 0, empty)", "OSR (count = 0, full)",
            "pins / pindirs (all 16, untimed, PIN_MASK)", "COND: rewrites 1 slot from next clock", "NULL: discarded"]
    for i, s in enumerate(outs):
        y = 382 + i * 46
        g.arrow([(580, y), (608, y)]); g.text(614, y + 4, s)
    g.box(900, 294, 300, 326, "", [])
    g.text(1050, 324, "ALU operations", "h", "middle")
    g.table(0, 356, [("", "MOV", "copy S"), ("", "REV", "S, bit-reversed (16b)"), ("", "AND", "D & S, bit by bit"),
                     ("", "OR", "D | S"), ("", "XOR", "D ^ S"), ("", "XNOR", "~(D ^ S)"),
                     ("", "ADD", "D + S (16b wrap)"), ("", "SUB", "D − S (16b wrap)")], [0, 922, 988], gap=25)
    g.text(922, 576, "NOT d is written as XNOR d, NULL", "small")
    g.text(922, 596, "pins/pindirs stall if timed-write queue ≠ 0", "small")

    # TIME operations section
    g.text(40, 700, "TIME (opcode 001): 32-bit cursor and duration operations  —  d = 9-bit imm (0 … 511) or X, Y, OSR, NULL (0)", "group")
    g.add('<rect x="40" y="714" width="1160" height="176" rx="8" class="time"/>')
    g.table(0, 746, [
        ("000", "time + d", "T = T + (d << U)   (clears passed)"),
        ("001", "time - d", "T = T − (d << U)   (clears passed)"),
        ("010", "time now + d", "T = now + (d << U)   (clears passed)"),
        ("011", "time event + d", "T = E + (d << U)   (clears passed)"),
    ], [62, 108, 250], gap=29)
    g.table(0, 746, [
        ("100", "time at least now + d", "catch up T if passed or behind"),
        ("101", "time half d", "H = d << U  (PAU half-bit)"),
        ("110", "time [now] x / y", "clamp((E or now − T) >> U, 0..65535)"),
        ("111", "time step d", "S = d  (cadence for @t+)"),
    ], [608, 654, 846], gap=29)
    g.text(620, 874, "OSR as TIME source reads OSR without shifting or pulling · measure stores 0 if ref is before T · U = host UNIT (0 … 15)",
           "small", "middle")

    g.legend(40, 912, 1160, DATA_CTL + [SELECTOR],
             [("ISR / OSR", "Input / Output Shift Register"), ("NULL", "reads 0; writes are discarded"),
              ("COND", "the 4 programmable conditions"), ("STATUS", "SM[7:0] and PAU[7:0] status bits"),
              ("PIN_MASK", "pins this state machine may write"), ("T / E / S / H", "cursor / event / step / PAU half-bit")],
             cols=3)
    return g


# ---------------------------------------------------------------------- conditions

def conditions():
    g = Drawing(1240, 805, "Conditions",
                "Four programmable condition slots (COND0..COND3) pick a signal, optionally invert it, "
                "and drive JMP and level WAIT. WAIT has three modes: until t, event (with optional "
                "until t or after t), and condition level (with optional until t). No edge-wait or DLYMUL.")
    g.text(40, 36, "4 slots (COND0 … COND3), 8 bits each (Inv, Src, Index). Host sets COND_CFG (copied on RESET); ALU rewrites COND live.", "group")
    ox, oy = g.sel(290, 68, 232, ["pin n (gpio_in, 0 … 15)", "pin (in_base + n) mod 16",
                                  "IRQ flag n (own, 0 … 7)", "IRQ flag n (peer; 0 on 1-SM)",
                                  "bit n of X (0 … 15)", "bit n of Y (0 … 15)",
                                  "SM status bit n (0 … 13)", "PAU status bit n (0 … 12)"],
                   label="what to test")
    g.arrow([(ox, oy), (378, oy)])
    g.box(380, 149, 115, 70, "Invert?", ["Inv = 1:", "true ↔ false"])
    g.arrow([(495, 184), (553, 184)])
    g.box(555, 149, 140, 70, "Condition", ["COND0 … COND3", "true or false"])
    g.arrow([(695, 166), (725, 166), (725, 102), (758, 102)])
    g.box(760, 70, 440, 64, "JMP cond0 … cond3", ["jump to 8-bit target (0 … 255) if true"])
    g.arrow([(695, 202), (758, 202)])

    g.add('<rect x="760" y="152" width="440" height="162" rx="8" class="time"/>')
    g.text(980, 178, "WAIT: three modes  (no edge wait)", "h", "middle")
    wlines = [
        ("wait until t", "stall until passed = 1"),
        ("wait <0|1> cond [until t]", "level wait; until t sets timeout"),
        ("wait event <a|b|any>", "pop oldest event → E, lvl, ch"),
    ]
    for i, (a, b) in enumerate(wlines):
        y = 206 + i * 24
        g.text(778, y, a, "term"); g.text(978, y, b, "def")
    g.text(792, 278, "after t: drop queued head(s) ≤ T first", "def")
    g.text(792, 299, "until t: finish with timeout if passed = 1", "def")

    # SM status bits 0..13
    g.box(40, 338, 585, 312, "", [])
    g.text(332.5, 368, "SM status bits (0 … 13)", "h", "middle")
    g.table(0, 400, [
        ("0", "x_zero", "X == 0"),
        ("1", "y_zero", "Y == 0"),
        ("2", "x_eq_y", "X == Y"),
        ("3", "timeout", "WAIT … until t"),
        ("4", "osr_empty", "OSR ≥ pull thr"),
        ("5", "isr_full", "ISR ≥ push thr"),
        ("6", "tx_empty", "TX FIFO empty"),
    ], [58, 86, 174], gap=30)
    g.table(0, 400, [
        ("7", "rx_full", "RX FIFO full"),
        ("8", "pins_chg", "gpio_in changed"),
        ("9", "event_lvl", "last event level"),
        ("10", "event_ch", "event ch (0=A, 1=B)"),
        ("11", "late", "missed deadline*"),
        ("12", "overrun", "event dropped*"),
        ("13", "passed", "now ≥ T (sticky)"),
    ], [330, 360, 452], gap=30)
    g.text(332.5, 628, "* sticky until CTRL.RESET  ·  bits 14 … 15 read 0", "small", "middle")

    # PAU status bits 0..12
    g.box(645, 338, 555, 312, "", [])
    g.text(922.5, 368, "PAU status bits (0 … 12)", "h", "middle")
    g.table(0, 400, [
        ("0", "tx_idle", "TX done, released"),
        ("1", "rx_idle", "no ch A for 4H"),
        ("2", "tx_ready", "TX queue empty"),
        ("3", "rx_ready", "RX queue non-empty"),
        ("4", "crc_ok", "CRC == CRC_RES"),
        ("6", "stuff_err", "bad stuff bit*"),
    ], [663, 688, 768], gap=30)
    g.table(0, 400, [
        ("7", "overrun", "RX bit lost*"),
        ("8", "line_00", "in+1, in = 0, 0"),
        ("9", "line_01", "in+1, in = 0, 1"),
        ("10", "line_10", "in+1, in = 1, 0"),
        ("11", "line_11", "in+1, in = 1, 1"),
        ("12", "bit_err", "monitor diff*"),
    ], [924, 954, 1030], gap=30)
    g.text(922.5, 628, "* sticky  ·  bits 5 and 13 … 15 read 0", "small", "middle")

    g.legend(40, 676, 1160, DATA_CTL + [SELECTOR],
             [("JMP / WAIT", "jump if true / stall until ready"), ("T / E", "time cursor / last event instant"),
              ("passed", "sticky flag: now ≥ T"), ("IRQ", "Interrupt ReQuest flag"),
              ("in_base", "first input pin of this SM"), ("CRC", "Cyclic Redundancy Check")],
             cols=3)
    return g


# ---------------------------------------------------------------------- IRQ flags

def irq():
    g = Drawing(1240, 590, "IRQ flags",
                "Eight flags per state machine, set and cleared by the program and by the host over SPI; "
                "they are tested by conditions and, through IRQ_MASK along with RX/TX FIFO levels, raise "
                "the HOST_IRQ pin. Peer IRQ flags exist only in multi-SM (2 or 4 SM) builds.")
    ins = [("irq n / irq clear n", "program (this SM)"),
           ("IRQ register", "host sets or clears over SPI"),
           ("CTRL.RESET", "clears all 8 flags")]
    for i, (a, b) in enumerate(ins):
        y = 78 + i * 68
        g.text(40, y, a, "term"); g.text(40, y + 18, b, "small")
        g.arrow([(240, y + 4), (338, y + 4)], "ctl")
    g.box(40, 276, 260, 74, "Peer flags (2/4-SM builds)",
          ["irq peer n / peer_irq n exist only", "with > 1 SM (read 0 on 1-SM chip)"],
          cls="legend", gap=17, tcls="group")
    g.box(340, 50, 300, 224, "", [])
    g.text(490, 80, "IRQ flags: 8 signals, 0 … 7", "h", "middle")
    for k in range(8):
        x = 362 + k * 33
        g.add(f'<rect x="{x}" y="110" width="27" height="40" rx="4" class="cell"/>')
        g.text(x + 13.5, 135, str(k), "d", "middle")
    g.text(490, 186, "each one: set (1) or clear (0)", "d", "middle")
    g.text(490, 208, "host reads & clears via IRQ reg", "small", "middle")
    g.arrow([(640, 98), (738, 98)], "ctl")
    g.text(746, 94, "conditions: irq n  (JMP, WAIT)")
    g.text(746, 112, "peer_irq n reads 0 on the 1-SM chip", "small")
    g.arrow([(640, 158), (738, 158)], "ctl")
    g.text(746, 154, "irq wait n: sets flag n, then stalls")
    g.text(746, 172, "until cleared by the host (or peer SM)", "small")
    g.arrow([(640, 236), (685, 236), (685, 322), (738, 322)], "ctl", "flags 0..7", (685, 226))
    g.box(740, 294, 170, 68, "IRQ_MASK", ["host reg 0x1D", "bits 0 … 9 enable"])
    g.text(560, 386, "RX FIFO not empty  (mask bit 8)", "d", "end")
    g.arrow([(570, 382), (704, 382), (704, 342), (738, 342)], "ctl")
    g.text(560, 416, "TX FIFO ≤ 64 words  (mask bit 9)", "d", "end")
    g.arrow([(570, 412), (722, 412), (722, 352), (738, 352)], "ctl")
    g.arrow([(910, 328), (978, 328)], "ctl")
    g.box(980, 294, 220, 68, "Any enabled source", ["(OR'd across SMs in 2/4-SM)"])
    g.arrow([(1090, 362), (1090, 418)], "ctl")
    g.text(1090, 438, "HOST_IRQ pin (uo_out[1]) → host", "term", "middle")
    g.legend(40, 470, 1160, [("ctl", "control signals")],
             [("IRQ", "Interrupt ReQuest: a flag that asks for attention"),
              ("IRQ_MASK", "host register: which sources raise HOST_IRQ"),
              ("HOST_IRQ", "the chip's interrupt pin to the host (uo_out[1])"),
              ("FIFO", "First In, First Out queue of data words")])
    return g


# ---------------------------------------------------------------------- OSR (output)

def osr():
    g = Drawing(1240, 675, "OSR: the output path",
                "The OSR loads a 16-bit word from the TX FIFO or another source; each OUT shifts 1 to 16 "
                "bits to pins, PAU TX, pin directions, X, Y, ISR, PC, or NULL. OUT pins and pindirs "
                "support @t / @t+ into the timed-write queue; TIME can also read OSR without shifting.")
    g.box(40, 30, 175, 56, "TX FIFO", ["data from the host"], cls="q")
    ox, oy = g.sel(330, 40, 200, ["", "rest of OSR (after an OUT)", "X (PULL noblock, FIFO empty)",
                                  "ALU result (mov osr, …)", "host write (SM stopped)"],
                   label="what the OSR loads")
    g.arrow([(215, 56), (321, 56)], "data", "PULL: next word", (268, 46))
    g.arrow([(ox, oy), (398, oy)])
    g.box(400, 100, 145, 80, "OSR", ["Output Shift Register", "16 bits"], cls="q")
    g.arrow([(472, 180), (472, 228)], "dash")
    g.text(472, 246, "TIME duration d (no shift, no pull)", "small", "middle")
    g.arrow([(545, 140), (608, 140)])
    g.box(610, 90, 175, 100, "Shifter", ["takes n bits (1 … 16)", "right: LSB first", "left: MSB first"])
    g.arrow([(785, 140), (848, 140)], "data", "n bits", (816, 130))
    g.add('<line x1="850" y1="48" x2="850" y2="246" class="data"/>')
    outs = ["pins, from out_base   [@t / @t+]", "PAU TX queue (when PAU TX on)", "pin directions   [@t / @t+]",
            "X or Y", "ISR  (isr_count = n)", "PC: jump to value[7:0]", "NULL: discarded"]
    for i, s in enumerate(outs):
        y = 54 + i * 31
        g.arrow([(850, y), (878, y)]); g.text(884, y + 4, s)
    g.text(850, 36, "where the bits go  (OUT dest, n)", "small")

    g.box(850, 268, 350, 102, "Timed OUT (@t / @t+)",
          ["pins / pindirs @t → 4-entry timed-write queue",
           "PAU TX ignores @t · queue full stalls (no bits lost)",
           "@t+ also advances T = T + (S << U)"], cls="time", gap=18)

    g.box(40, 396, 170, 70, "Bits used", ["osr_count, 0 … 16"])
    g.text(40, 486, "+n on each OUT · 0 when OSR loads", "small")
    g.arrow([(210, 431), (273, 431)], "ctl")
    g.box(275, 396, 200, 70, "≥ pull threshold?", ["threshold: 1 … 16 (host)"])
    g.arrow([(475, 431), (533, 431)], "ctl")
    g.text(542, 426, "OSR empty (SM status 4): OUT … auto refills from TX FIFO")
    g.text(542, 444, "(even in the same clock if a word is ready — gap-free stream)", "small")

    g.legend(40, 510, 1160, DATA_CTL + [SELECTOR],
             [("OSR", "Output Shift Register"), ("FIFO", "First In, First Out queue"),
              ("PULL / OUT", "load OSR from TX FIFO / shift n bits out"),
              ("@t / @t+", "schedule at instant T / then T += S << U"),
              ("out_base", "first output pin of this SM"), ("PAU / TX", "Protocol Acceleration Unit / transmit"),
              ("PC", "8-bit Program Counter (0 … 255)"), ("noblock", "use X if TX FIFO is empty")])
    return g


# ---------------------------------------------------------------------- ISR (input)

def isr():
    g = Drawing(1240, 680, "ISR: the input path",
                "Each IN shifts 1 to 16 bits from pins (optionally sampled at @t / @t+), PAU RX, X, Y, "
                "ISR, OSR, STATUS, or NULL into the ISR. PUSH moves the word to the RX FIFO; autopush "
                "pushes once isr_count reaches the push threshold.")
    ox, oy = g.sel(300, 40, 224, ["pins, from in_base  [@t / @t+]", "PAU RX queue (when PAU RX on)",
                                  "X", "Y", "ISR", "OSR",
                                  "STATUS (SM[7:0], PAU[7:0])", "NULL: zeros"], label="IN source, n")
    g.arrow([(ox, oy), (383, oy)])
    g.box(385, 112, 175, 80, "Shifter", ["adds n bits (1 … 16)", "right / left as set"])
    g.arrow([(560, 152), (628, 152)])
    g.box(630, 112, 150, 80, "ISR", ["Input Shift Register", "16 bits"], cls="q")
    g.text(630, 214, "also: ALU mov/op isr (count = 0)", "small")
    g.text(630, 230, "out isr, n · PUSH clears ISR & count", "small")
    g.add('<line x1="780" y1="152" x2="840" y2="152" class="data"/><line x1="840" y1="74" x2="840" y2="216" class="data"/>')
    outs = ["RX FIFO: PUSH, to the host", "ALU, OSR, IN (as a source)", "PAU CRC (pau crc_feed n)"]
    for i, s in enumerate(outs):
        y = 82 + i * 64
        g.arrow([(840, y), (868, y)]); g.text(874, y + 4, s)

    g.box(40, 282, 795, 98, "IN pins, n @t / @t+  (when PAU RX is off)",
          ["samples pins at s(T) = (T + 255) & ~255; arrives on gpio_in after 2-clock sync at target = s(T) + 512",
           "SM stalls until now == target (if already past, sets late & shifts now); @t+ advances T += S << U"],
          cls="time", gap=20)

    g.box(40, 406, 175, 70, "Bits collected", ["isr_count, 0 … 16"])
    g.text(40, 496, "+n on each IN · 0 after PUSH", "small")
    g.arrow([(215, 441), (278, 441)], "ctl")
    g.box(280, 406, 200, 70, "≥ push threshold?", ["threshold: 1 … 16 (host)"])
    g.arrow([(480, 441), (538, 441)], "ctl")
    g.text(546, 436, "ISR full (SM status 5): IN … auto pushes to RX FIFO (autopush)")
    g.text(546, 454, "stalls if RX FIFO is full (can cause late on IN pins @t)", "small")

    g.legend(40, 518, 1160, DATA_CTL + [SELECTOR],
             [("ISR", "Input Shift Register"), ("FIFO", "First In, First Out queue"),
              ("IN / PUSH", "shift n bits into ISR / move ISR to RX FIFO"),
              ("@t / @t+", "sample at s(T) + 512 / then T += S << U"),
              ("in_base", "first input pin of this SM"), ("PAU / RX", "Protocol Acceleration Unit / receive"),
              ("CRC", "Cyclic Redundancy Check"), ("STATUS", "SM[7:0] and PAU[7:0] status bits")])
    return g


# ---------------------------------------------------------------------- FIFOs

def fifo():
    g = Drawing(1240, 640, "TX and RX FIFOs",
                "Each state machine has two queues, 133 words each by default. Next to the machine, 4 fast "
                "words; behind them, a ring in a memory block (SRAM) shared by the two queues, which moves "
                "one word per clock; an IN or OUT register meets the host. Every word takes this one path. "
                "FIFO_SPLIT moves the line between the rings: TX 8 n words, RX 256 - 8 n.")
    g.text(40, 36, "TX FIFO: words to send  (133 = 1 IN register + 128 in memory + 4 front; 8 n + 5)", "group")
    g.text(40, 110, "host (TX_PUSH)", "term")
    g.arrow([(190, 110), (258, 110)])
    g.box(260, 85, 100, 50, "IN register", [])
    g.box(470, 60, 260, 300, "", [])
    g.text(600, 90, "Data memory (SRAM)", "h", "middle")
    g.text(600, 110, "256 words, one access per clock", "small", "middle")
    g.box(490, 125, 220, 60, "TX ring", ["128 words (8 n)"], cls="q")
    g.box(490, 235, 220, 60, "RX ring", ["128 words (256 - 8 n)"], cls="q")
    g.text(600, 322, "one move per clock, taking turns:", "small", "middle")
    g.text(600, 338, "TX refill · TX store · RX store · RX fetch", "small", "middle")
    g.arrow([(360, 110), (488, 155)])
    g.arrow([(710, 155), (838, 110)])
    g.box(840, 85, 120, 50, "TX front", ["4 words"], cls="q")
    g.arrow([(960, 110), (1028, 110)]); g.text(1036, 105, "PULL, OUT … auto", "term"); g.text(1036, 123, "the machine", "small")
    g.text(40, 400, "RX FIFO: words received  (133 = 4 front + 128 in memory + 1 OUT register; 261 - 8 n)", "group")
    g.text(1036, 300, "PUSH, IN … auto", "term"); g.text(1036, 318, "the machine", "small")
    g.arrow([(1028, 305), (962, 305)])
    g.box(840, 280, 120, 50, "RX front", ["4 words"], cls="q")
    g.arrow([(838, 305), (712, 265)])
    g.arrow([(488, 265), (362, 305)])
    g.box(260, 280, 100, 50, "OUT register", [])
    g.arrow([(258, 305), (192, 305)]); g.text(40, 305, "host (RX_POP)", "term")
    g.box(40, 430, 1160, 70, "", ["One path for every word: the host never touches the memory directly, so the machine "
                                  "never waits for it.", "A program moving more than about one word every 2 clocks can "
                                  "briefly wait for the memory."], gap=20)
    g.legend(40, 520, 1160, [("data", "data")],
             [("FIFO", "First In, First Out: a queue, words leave in the order they came"),
              ("SRAM", "Static RAM: the memory block holding the long part of the queues"),
              ("TX / RX", "transmit (host → pins) / receive (pins → host)"),
              ("PUSH / PULL", "the program puts a word in / takes a word out")])
    return g


# ---------------------------------------------------------------------- timed outputs

def timed_out():
    g = Drawing(1240, 620, "Timed outputs",
                "Each SM has 2 timed outputs (2 on the Tiny Tapeout chip), assigned to pins by OUT_TIMED. "
                "A single launch flip-flop drives a 512-tap buffer delay line, a 32:1 coarse mux2_1 tree, "
                "a 16-tap fine line, and a 16:1 fine mux2_1 tree. The tap count n is computed from f = T[7:0] "
                "and REF_RISE or REF_FALL from the shared reference line.")
    g.text(40, 36, "Timed output (edge placer): 2 per SM (2 on chip), assigned to pins by OUT_TIMED — ≤ 1 edge per clock, glitch-free", "group")

    # Left inputs
    g.text(40, 118, "Timed-write queue", "term")
    g.text(40, 136, "or PAU TX + PIN_INV", "small")
    g.arrow([(175, 132), (213, 132)], "data")
    g.text(40, 204, "rising clk (T & ~255)", "lc")
    g.arrow([(165, 200), (270, 200), (270, 182)], "ctl")

    # Main delay path
    g.box(215, 86, 110, 94, "Launch FF", ["pad_q", "≤ 1 edge/clk"])
    g.arrow([(325, 133), (368, 133)], "data", "d", (346, 123))
    g.box(370, 80, 185, 106, "512-tap line", ["512 × buf_1", "~505 taps = 20 ns (fast)", "tap every 16 buffers"], cls="time", gap=18)
    g.arrow([(555, 133), (613, 133)], "data", "32 taps", (584, 123))
    g.box(615, 86, 125, 94, "Coarse mux", ["32:1 tree", "31 × mux2_1"], cls="sel", gap=18)
    g.arrow([(740, 133), (773, 133)])
    g.box(775, 86, 120, 94, "Fine line", ["15 × buf_1", "16 taps"], cls="time", gap=18)
    g.arrow([(895, 133), (928, 133)])
    g.box(930, 86, 120, 94, "Fine mux", ["16:1 tree", "15 × mux2_1"], cls="sel", gap=18)
    g.arrow([(1050, 133), (1098, 133)], "data", "q", (1074, 123))
    g.text(1108, 124, "Pin pad", "term")
    g.text(1108, 142, "OUT_TIMED", "small")
    g.text(1108, 158, "(+ open drain", "small")
    g.text(1108, 173, "on uio 0..7)", "small")

    # Tap calculation block
    g.box(40, 266, 200, 66, "f = T[7:0]", ["0 … 255 ticks into clock"], cls="time")
    g.box(40, 356, 200, 74, "G (every 256 clocks)", ["(REF_RISE + REF_FALL + 768)", "× gain (TICK_CFG) >> 14"], cls="time", gap=17)
    g.arrow([(240, 299), (280, 299), (280, 326), (318, 326)], "data")
    g.arrow([(240, 393), (280, 393), (280, 370), (318, 370)], "data")

    g.box(320, 272, 460, 156, "Tap count n  (registered with pad_q → sel[8:0])",
          ["n = min((f × G + 1024) >> 11, 511)",
           "≈ (f / 256) × placer taps per clock, rounded",
           "sel = n >> 4 coarse groups, (4 (n & 15) + 2) / 5 fine taps"], cls="time", gap=24)

    # Select lines to coarse and fine muxes
    g.arrow([(677, 272), (677, 182)], "ctl", "sel[8:4]", (686, 232), anchor="start")
    g.arrow([(780, 322), (990, 322), (990, 182)], "ctl", "sel[3:0]", (998, 232), anchor="start")

    # Glitch-free callout
    g.box(820, 358, 380, 82, "Glitch-free by construction",
          ["explicit mux2_1 holds steady when both inputs agree",
           "fixed path delay cancels between edges"], cls="legend", gap=18, tcls="group")

    g.legend(40, 472, 1160, DATA_CTL,
             [("pad_q", "single launch flip-flop per output pin"),
              ("buf_1 / mux2_1", "hand-kept CMOS5L standard cells (tick_out)"),
              ("f", "low 8 bits of instant T (0 … 255 ticks)"),
              ("REF_RISE / FALL", "reference line's measured taps per half-clock"),
              ("OUT_TIMED", "SM register assigning & enabling its 2 placers"),
              ("tick", "1/256 of a clock (78.125 ps at 50 MHz)")],
             cols=3)
    return g


# ---------------------------------------------------------------------- timed inputs

def timed_in():
    g = Drawing(1240, 770, "Timed inputs and reference calibration",
                "Each SM has 2 timed input channels (A and B, 2 on chip) plus 1 shared chip reference line. "
                "Each input feeds a 226-tap buffer line captured by two latch banks (bank 0 for the low half, "
                "bank 1 for the high half), encoded with majority-of-3 filtering, calibrated with polarity "
                "factors R from the 256-clock reference line and serial divider, and placed into a 4-deep "
                "event queue or sent directly to the PAU.")

    # Band 1: Timed input channel
    g.text(40, 36, "Timed input channel (A or B — 2 per SM, 2 on chip, chosen by TICK_PINS)", "group")
    g.text(40, 152, "Input pad", "term")
    g.text(40, 170, "direct, before", "small")
    g.text(40, 185, "2-clk sync", "small")
    g.arrow([(124, 168), (163, 168)], "data")

    g.box(165, 102, 150, 132, "226-tap line", ["226 × buf_1", "> 10 ns (1/2 clk)", "even fast corner", "(46 ps / tap)"],
          cls="time", gap=18)
    g.arrow([(315, 130), (353, 130)], "data")
    g.arrow([(315, 208), (353, 208)], "data")

    g.box(355, 62, 210, 96, "Bank 0  (ql, dllrq_1)",
          ["transparent while clk = 0", "freezes at rising 256n", "low half (256n−128, 256n]"], cls="sel", gap=17)
    g.box(355, 178, 210, 96, "Bank 1  (qh, dlhrq_1)",
          ["transparent while clk = 1", "freezes at falling 256n+128", "high half (256n, 256n+128]"], cls="sel", gap=17)

    g.arrow([(565, 110), (603, 110)], "data")
    g.arrow([(565, 226), (603, 226)], "data")

    g.box(605, 62, 170, 96, "Encoder 0", ["tick_enc (maj-of-3)", "14×16 → tap k0", "sampled at negedge"], gap=18)
    g.box(605, 178, 170, 96, "Encoder 1", ["tick_enc (maj-of-3)", "14×16 → tap k1", "registered at posedge"], gap=18)

    g.arrow([(775, 110), (793, 110), (793, 150), (808, 150)], "data")
    g.arrow([(775, 226), (793, 226), (793, 190), (808, 190)], "data")

    g.box(810, 76, 205, 184, "Calibrate & stamp",
          ["offset = min(128,", "((2k+3)×R + 2048) >> 12)",
           "instant = close − offset", "or raw (TICK_CFG[0])", "1.5–2.5 clks latency"],
          cls="time", gap=21)

    g.arrow([(1015, 168), (1038, 168)], "data")
    g.box(1040, 76, 160, 184, "Event queue",
          ["4 deep (ch A / B)", "{instant, level}", "bank 0 then bank 1", "full → overrun", "→ wait event (E)"],
          cls="q", gap=20)

    # Note under banks/encoders
    g.box(40, 294, 735, 64, "",
          ["Each half-clock captures ≤ 1 newest edge (≤ 2/clk; pulses < 1/2 clk not seen).",
           "Majority-of-3 outvotes a metastable latch · edge travelled k + 1.5 taps before freeze."],
          cls="legend", gap=19)

    # PAU bypass branch
    g.arrow([(945, 260), (945, 326), (1038, 326)], "dash")
    g.box(1040, 290, 160, 72, "PAU (active)", ["ch A: RX / monitor", "ch B: EXT clock"], cls="pau", gap=18)

    # Band 2: Shared reference line and calibration
    g.text(40, 408, "Shared reference line & calibration (1 per chip, u_ref — cancels PVT drift for rising and falling edges)", "group")
    g.text(40, 480, "System clock", "term")
    g.text(40, 498, "clk (50 MHz)", "small")
    g.arrow([(140, 486), (173, 486)], "data")

    g.box(175, 428, 225, 118, "Reference line (u_ref)",
          ["identical 226-tap tick_in", "1 falling (k0) + 1 rising (k1)", "per clock, exact 128 ticks old"],
          cls="time", gap=19)
    g.arrow([(400, 486), (443, 486)], "data", "k0, k1", (421, 476))

    g.box(445, 428, 250, 118, "256-clock accumulator",
          ["sums 256 codes (5.12 µs)", "→ REF_RISE, REF_FALL", "(Q8.8 taps / half-clk; rst 0x9100)"],
          cls="time", gap=19)
    g.arrow([(570, 546), (570, 582)], "ctl")
    g.text(570, 600, "also feeds Timed outputs (tap count n)", "lc", "middle")

    g.arrow([(695, 486), (738, 486)], "data", "REF", (716, 476))

    g.box(740, 428, 340, 118, "Serial restoring divider",
          ["24 clks (12b rise + 12b fall); live +32 clks",
           "R = min(floor(2^26 / (REF + 384)), 4095)",
           "one R per polarity (reset 1789)"],
          cls="time", gap=19)

    # Calibration factor R feeding Calibrate & stamp above
    g.arrow([(885, 428), (885, 262)], "ctl", "R_rise / R_fall", (874, 370), anchor="end")

    g.legend(40, 626, 1160, DATA_CTL + [("dash", "direct to PAU when active")],
             [("ql / qh", "low-half / high-half latch banks (dllrq_1 / dlhrq_1)"),
              ("tick_enc", "2-stage encoder: 14 coarse groups → 18-tap fine scan"),
              ("k", "tap code (0 … 225): edge travelled k + 1.5 taps"),
              ("REF_RISE / FALL", "256-clock summed reference codes (Q8.8)"),
              ("R", "12-bit reciprocal calibration factor per polarity"),
              ("TICK_PINS / CFG", "pin & channel enable / raw mode (TICK_CFG[0])")],
             cols=3)
    return g


# ---------------------------------------------------------------------- PAU

def pau():
    g = Drawing(1240, 775, "PAU: Protocol Acceleration Unit",
                "An optional parametric line layer between OUT/IN pins and the pins, timed in ticks. "
                "Transmitting, it queues bits, stuffs, encodes by PAU_CODE, and places edges at tx_t += H "
                "through the timed outputs. Receiving, it consumes Channel A events to recover timing; "
                "Channel A also feeds the wired-AND monitor, and Channel B supplies an external bit clock.")
    g.text(40, 36, "Transmit (when TX is on)", "group")
    g.text(40, 82, "OUT pins, n", "term"); g.text(40, 100, "bits from OSR", "small")
    g.arrow([(138, 88), (173, 88)])
    g.box(175, 58, 140, 62, "TX queue", ["16 bits waiting"], cls="q")
    g.arrow([(315, 88), (353, 88)])
    g.box(355, 53, 175, 72, "Stuffing", ["adds bit after", "STUFF_LEN bits"], cls="pau")
    g.arrow([(530, 88), (568, 88)])
    g.box(570, 53, 195, 72, "Encoder", ["PAU_CODE table:", "NRZ, NRZI, Manch…"], cls="pau")
    g.arrow([(765, 88), (803, 88)])
    g.box(805, 53, 195, 72, "Timed outputs", ["tx_t += H ticks", "(OUT_TIMED or s(tx_t))"], cls="time")
    g.arrow([(1000, 88), (1048, 88)])
    g.text(1056, 84, "pin out_base", "term"); g.text(1056, 102, "(+1: comp or clk)", "small")

    g.text(40, 176, "Receive (when RX is on)", "group")
    g.text(1056, 224, "RX pin (ch A)", "term"); g.text(1056, 242, "(TICK_PINS)", "small")
    g.arrow([(1048, 230), (1002, 230)])
    g.box(805, 194, 195, 72, "Channel A events", ["{instant, level}", "up to now − 384"], cls="time")
    g.arrow([(803, 230), (767, 230)])
    g.box(570, 194, 195, 72, "Decoder", ["rx_t phase accum:", "e + H or e + H/2"], cls="pau")
    g.arrow([(568, 230), (532, 230)])
    g.box(355, 194, 175, 72, "Destuffing", ["drops stuffed bit;", "bad → stuff_err"], cls="pau")
    g.arrow([(353, 230), (317, 230)])
    g.box(175, 200, 140, 62, "RX queue", ["16 bits waiting"], cls="q")
    g.arrow([(173, 230), (140, 230)])
    g.text(40, 224, "IN pins, n", "term"); g.text(40, 242, "bits to ISR", "small")

    # CRC, Monitor, Bit timing
    g.box(40, 314, 455, 96, "CRC: checksum, 1 to 32 bits",
          ["1 bit/clk: TX (before stuffing), RX (after destuffing), or ISR",
           "pau crc_append sends it · CRC == CRC_RES → crc_ok"], gap=20)
    g.arrow([(328, 88), (328, 312)], "ctl")
    g.arrow([(344, 230), (344, 312)], "ctl")

    g.box(520, 314, 275, 96, "Monitor (wired-AND)",
          ["checks TX bit vs ch A at t_start + H",
           "(or ch B edge): bit_err releases pins"], gap=20)
    g.arrow([(860, 266), (860, 290), (658, 290), (658, 312)], "ctl", "ch A", (760, 283))

    g.box(820, 314, 380, 96, "Bit timing (H in ticks)",
          ["EXT = 0: own clock, H ≥ 256 ticks / half-bit",
           "EXT = 1: Channel B events (CPOL / CPHA)"], cls="time", gap=20)
    # Bit timing ctl feeds TX, Decoder, and Monitor
    g.arrow([(1022, 314), (1022, 152), (902, 152), (902, 127)], "ctl")
    g.arrow([(902, 152), (667, 152), (667, 192)], "ctl", "H / ch B", (785, 144))
    g.arrow([(820, 362), (797, 362)], "ctl")

    g.text(1200, 434, "12 PAU status bits go to conditions", "small", "end")
    g.box(40, 448, 565, 112, "The program controls it",
          ["SET pau_ctl [@t]: tx, rx, stuff, crc, monitor",
           "time half d: H = d << U ticks (live autobaud)",
           "pau crc_reset · crc_append · tx_abort · crc_feed n"], gap=22)
    g.box(635, 448, 565, 112, "The host sets it up",
          ["PAU_CODE (line code) · PAU_HALF_LO/HI (H in ticks)",
           "PAU_MODE (PIN2, INV, ALIGN, EXT, CPOL, CPHA, stuffing)",
           "PAU_CFG (RUN) · TICK_PINS (ch A/B) · OUT_TIMED · CRC_*"], gap=22)

    g.legend(40, 586, 1160, DATA_CTL,
             [("PAU", "Protocol Acceleration Unit"), ("TX / RX", "transmit / receive"),
              ("H", "half-bit duration in ticks (≥ 256; 1 tick = 78 ps)"),
              ("ch A / ch B", "timed input channels: RX & monitor / EXT clock"),
              ("NRZ / NRZI", "level / toggle on 0 (USB, HDLC)"),
              ("Manchester", "two halves per bit, 1 = low→high (10BASE-T)"),
              ("BMC / FM0", "biphase mark / space (USB PD)"),
              ("Miller", "MFM: 1 flips mid-bit, 0 after 0 at start"),
              ("CRC", "Cyclic Redundancy Check (1 to 32 bits)")])
    return g


if __name__ == "__main__":
    (HERE / "blocks").mkdir(exist_ok=True)
    (HERE / "architecture.svg").write_text(architecture().svg())
    for name, fn in [("core", core), ("alu", alu), ("conditions", conditions), ("irq", irq), ("osr", osr),
                     ("isr", isr), ("fifo", fifo), ("timed_out", timed_out), ("timed_in", timed_in), ("pau", pau)]:
        (HERE / "blocks" / f"{name}.svg").write_text(fn().svg())
    print("ok")
