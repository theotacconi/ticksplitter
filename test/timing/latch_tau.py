#!/usr/bin/env python3
"""latch_tau.py - the delay lines' latches against metastability, from the IHP PDK's transistors.

Both latches of a tap (sg13cmos5l_dlhrq_1 and _dllrq_1, their transistor netlists from the PDK):
the gate closes at TCLOSE and D rises DT later (DT < 0: before). By bisection on DT, the instant
DT0 where Q can go either way; then for DT0 - delta (Q resolves high), the time Q takes to cross
VDD / 2 after the gate closes: t(delta) = a + tau ln(1 / delta) (the regenerative loop), fitted
over delta = 1e-13..1e-18 s.

MTBF: a latch is still unresolved after t when D moved within 2 exp((a - t) / tau) of DT0. The
budget t is the sign-off's: the latch's GATE->Q arc plus the worst slack of the paths from the
lines' latches (tick.sdc: half a period to the encoders' flip-flops), from LibreLane's
stapostpnr reports. Every one of the 3 x 452 latches closes once a clock (50 MHz) and sees at
most two edges a clock (an edge every half period, as the reference line's clock), each at a
phase uniform against its gate: failures per second = 3 x 226 x f_d x f_c x 2 exp((a - t) / tau)
per cell type.

Needs ngspice and OpenVAF (the dev container) and the PDK's ngspice files, fetched here into
.pdk_lib/ihp (a sparse clone at the flow's PDK commit, OSDI models compiled on first use).

    scripts/dev.sh python3 test/timing/latch_tau.py <LibreLane NN-openroad-stapostpnr directory>
"""
from __future__ import annotations

import math
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PDK = ROOT / ".pdk_lib" / "ihp"
SHA = "89d42ee6d2fd9b50b86a1aada6fee6673c3e6008"      # the flow's PDK (agents/KNOWLEDGE.md)
CMOS5L = PDK / "ihp-sg13cmos5l"
OSDI = CMOS5L / "libs.tech/ngspice/osdi"
CORNERS = {"typ": ("mos_tt", 25, 1.20, "nom_typ_1p20V_25C"), "slow": ("mos_ss", 125, 1.08, "nom_slow_1p08V_125C"),
           "fast": ("mos_ff", -40, 1.32, "nom_fast_1p32V_m40C")}
CELLS = ("dlhrq", "dllrq")                            # closes on GATE falling / GATE_N rising
F_C, F_D = 50e6, 100e6
TCLOSE, SLEW, LOAD = 2e-9, 50e-12, 5e-15             # GATE falls at 2 ns; edges 50 ps; 5 fF on Q


def fetch() -> None:
    if not (CMOS5L / "libs.ref/sg13cmos5l_stdcell/spice").exists():
        subprocess.run(["git", "clone", "-q", "--filter=blob:none", "--no-checkout",
                        "https://github.com/IHP-GmbH/IHP-Open-PDK.git", str(PDK)], check=True)
        subprocess.run(["git", "sparse-checkout", "set", "--no-cone", "/ihp-sg13g2/libs.tech/ngspice",
                        "/ihp-sg13g2/libs.tech/verilog-a", "/ihp-sg13cmos5l/libs.tech/ngspice",
                        "/ihp-sg13cmos5l/libs.tech/verilog-a", "/ihp-sg13cmos5l/libs.ref/sg13cmos5l_stdcell/spice"],
                       cwd=PDK, check=True)
        subprocess.run(["git", "checkout", "-q", SHA], cwd=PDK, check=True)
    if not (OSDI / "psp103.osdi").exists():
        subprocess.run(["bash", "openvaf-compile-va.sh"], cwd=CMOS5L / "libs.tech/verilog-a",
                       check=True, capture_output=True)


def run(corner: str, cell: str, dt: float) -> tuple[float, float | None]:
    """Q at the end (V) and when it crossed VDD / 2 after the gate closed (s), D rising at TCLOSE + dt."""
    lib, temp, vdd, _ = CORNERS[corner]
    g0, g1 = (vdd, 0) if cell == "dlhrq" else (0, vdd)
    deck = f"""* latch metastability
.lib {CMOS5L}/libs.tech/ngspice/models/cornerMOSlv.lib {lib}
.include {CMOS5L}/libs.ref/sg13cmos5l_stdcell/spice/sg13cmos5l_stdcell.spice
.temp {temp}
.option reltol=1e-5 method=gear
VDD vdd 0 {vdd}
VR rst 0 {vdd}
VG g 0 PWL(0 {g0} {TCLOSE - SLEW / 2!r} {g0} {TCLOSE + SLEW / 2!r} {g1})
VD d 0 PWL(0 0 {TCLOSE + dt - SLEW / 2!r} 0 {TCLOSE + dt + SLEW / 2!r} {vdd})
X1 q d g rst vdd 0 sg13cmos5l_{cell}_1
CL q 0 {LOAD}
.tran 0.5p 8n
.meas tran vend FIND v(q) AT=7.9n
.meas tran tq WHEN v(q)={vdd / 2} RISE=1 FROM={TCLOSE}
.end
"""
    with tempfile.TemporaryDirectory() as d:
        Path(d, ".spiceinit").write_text("".join(f"osdi '{OSDI}/{m}.osdi'\n" for m in ("psp103", "psp103_nqs")))
        Path(d, "deck.sp").write_text(deck)
        r = subprocess.run(["ngspice", "-b", "deck.sp"], cwd=d, capture_output=True, text=True)
    m = re.search(r"vend\s*=\s*(\S+)", r.stdout)
    if not m:
        raise RuntimeError(f"ngspice, {corner} {cell}, DT {dt:.3e}: {(r.stdout + r.stderr)[-800:]}")
    t = re.search(r"tq\s*=\s*([-\d.e+]+)", r.stdout)
    v = float(m[1])
    return v, float(t[1]) - TCLOSE if t else None


def tau(corner: str, cell: str) -> tuple[float, float, float]:
    """(tau, the fit's a, DT0) for a latch in a corner."""
    vdd = CORNERS[corner][2]
    lo, hi = -300e-12, 300e-12                         # D early: Q high; late: Q low
    assert run(corner, cell, lo)[0] > vdd / 2 and run(corner, cell, hi)[0] < vdd / 2
    while hi - lo > 1e-19:
        mid = (lo + hi) / 2
        if run(corner, cell, mid)[0] > vdd / 2:
            lo = mid
        else:
            hi = mid
    deltas = (1e-13, 1e-14, 1e-15, 1e-16, 1e-17, 1e-18)
    edges = {repr(TCLOSE + lo - d - SLEW / 2) for d in deltas}   # each delta its own deck: the
    assert len(edges) == len(deltas), edges                     # times keep every digit (repr)
    pts = [(math.log(1 / d), run(corner, cell, lo - d)[1]) for d in deltas]
    assert all(t is not None for _, t in pts), (corner, cell, pts)
    mx, mt = sum(x for x, _ in pts) / len(pts), sum(t for _, t in pts) / len(pts)
    slope = sum((x - mx) * (t - mt) for x, t in pts) / sum((x - mx) ** 2 for x, _ in pts)
    return slope, mt - slope * mx, lo


def budget(sta: Path, corner: str) -> float:
    """The latches' worst sign-off budget in a corner (s): GATE->Q plus the path's slack."""
    worst, start = math.inf, ""
    for line in (sta / CORNERS[corner][3] / "max.rpt").read_text().splitlines():
        if line.startswith("Startpoint:"):
            start = line.split()[1]
        elif "u_line" in start and re.search(r"u_line\.g_tap\[\d+\]\.u_[hl]/Q \(sg13cmos5l_dl", line):
            arc = float(line.split()[3])
        elif "u_line" in start and line.strip().endswith("slack (MET)"):
            worst = min(worst, arc + float(line.split()[0]))
        elif "u_line" in start and "slack (VIOLATED)" in line:
            raise SystemExit(f"{corner}: a latch path violates")
    assert worst < math.inf, f"{corner}: no latch path in max.rpt"
    return worst * 1e-9


def main() -> None:
    sta = Path(sys.argv[1])
    fetch()
    for corner in CORNERS:
        t_r, ln_rates = budget(sta, corner), []
        for cell in CELLS:
            t, a, dt0 = tau(corner, cell)
            ln_rates.append(math.log(3 * 226 * F_D * F_C * 2) + (a - t_r) / t)
            print(f"{corner} {cell}: tau {t * 1e12:.1f} ps, t(delta) = {a * 1e12:.0f} ps + tau ln(1 / delta), "
                  f"DT0 {dt0 * 1e12:+.1f} ps")
        top = max(ln_rates)
        years = -(top + math.log(sum(math.exp(x - top) for x in ln_rates))) / math.log(10) - math.log10(3.156e7)
        print(f"{corner}: budget {t_r * 1e9:.2f} ns, MTBF 1e{years:.1f} years")


if __name__ == "__main__":
    main()
