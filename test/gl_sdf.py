#!/usr/bin/env python3
"""gl_sdf.py <LibreLane final dir> <PDK_ROOT>: the hardened netlist, the PDK's cell models and
OpenSTA's SDFs, made readable for Icarus, into test/gl_sdf/ for `make GATES=yes GL_SDF=1`.

The delay lines only have taps with delays: this is the gate-level run that measures them, with
the routed delays of each corner (fast, typ, slow). Icarus wants
  - plain instance names: escaped ones (\\g_tap[3].u_buf) become g_tap_3__u_buf, in the netlist
    and the SDFs alike;
  - cell models at 1 fs precision and without `ifnone` paths;
  - SDF triples (a:b:c), not OpenSTA's (a::c); no TIMINGCHECK; no SRAM cells (its indexed
    IOPATHs stop the annotator; the SRAMs keep their model's timing);
  - INTERCONNECTs only where they matter, non-zero ones on the clock, the lines and the inputs
    (not on the top's output buses, which it rejects);
  - the reference line's first tap with its neighbour's delay: STA disables that arc (the clock
    as data) and OpenSTA writes it as 0, a tap the reference would get for free.
"""
import random
import re
import sys
from pathlib import Path

TOP = "tt_um_theotacconi_ticksplitter"
OUT = Path(__file__).resolve().parent / "gl_sdf"
CORNERS = {"fast": "nom_fast_1p32V_m40C", "typ": "nom_typ_1p20V_25C", "slow": "nom_slow_1p08V_125C"}
KEY_NETS = ("clk", "u_ref_", "g_ch_", "ui_in", "uio_in", "rst_n")


def san(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def models(pdk: Path) -> None:
    lib = pdk / "ihp-sg13cmos5l" / "libs.ref"
    for f in (lib / "sg13cmos5l_io/verilog/sg13cmos5l_io.v",
              lib / "sg13cmos5l_stdcell/verilog/sg13cmos5l_udp.v",
              lib / "sg13cmos5l_stdcell/verilog/sg13cmos5l_stdcell.v",
              lib / "sg13cmos5l_sram/verilog/RM_IHPSG13_1P_256x16_c2_bm_bist.v",
              lib / "sg13cmos5l_sram/verilog/RM_IHPSG13_1P_core_behavioral_bm_bist.v"):
        s = f.read_text().replace("`timescale 1ns/10ps", "`timescale 1ns/1fs")
        s = re.sub(r"\bifnone\b[ \t]*\r?\n[ \t]*", "\t\t", s)
        (OUT / f.name).write_text(s)


def netlist(final: Path) -> None:
    inst = re.compile(r"^(\s*(?:sg13cmos5l_\w+|RM_IHP\w+)\s+)\\(\S+)\s")
    fill = re.compile(r"^\s*sg13cmos5l_fill_\d+\s+\S+\s*\(\s*\)\s*;\s*$")
    seen, out = set(), []
    for line in (final / "nl" / f"{TOP}.nl.v").read_text().splitlines(keepends=True):
        if fill.match(line):
            continue
        m = inst.match(line)
        if m:
            name = san(m.group(2))
            assert name not in seen, f"two instances sanitize to {name}"
            seen.add(name)
            line = m.group(1) + name + " " + line[m.end():]
        out.append(line)
    (OUT / f"{TOP}.v").write_text("".join(out))


def pin(tok: str) -> str:
    """An SDF pin reference: the instance part sanitized when escaped, then .PIN."""
    parts = re.split(r"(?<!\\)\.", tok)
    if len(parts) == 1:
        return tok.replace("\\", "")
    inst = ".".join(p.replace("\\", "") for p in parts[:-1])
    return (san(inst) if "\\" in tok else inst) + "." + parts[-1]


def sdf(final: Path, corner: str, lib: str) -> None:
    t = (final / "sdf" / lib / f"{TOP}__{lib}.sdf").read_text()
    t = re.sub(r"([0-9.eE+-]+)::([0-9.eE+-]+)", r"\1:\2:\2", t)
    t = re.sub(r"\(INSTANCE ([^)]+)\)",
               lambda m: f"(INSTANCE {san(m.group(1).replace(chr(92), ''))})" if "\\" in m.group(1)
               else m.group(0), t)
    t = re.sub(r"\(INTERCONNECT (\S+) (\S+) ",
               lambda m: f"(INTERCONNECT {pin(m.group(1))} {pin(m.group(2))} ", t)
    tap = r"(\(INSTANCE u_ref_u_line_g_tap_{}__u_buf\)\s*\(DELAY\s*\(ABSOLUTE\s*)(\(IOPATH A X [^\n]*\))"
    arc = re.search(tap.format(1), t).group(2)
    t, n = re.subn(tap.format(0), lambda m: m.group(1) + arc, t)
    assert n == 1, "the reference line's first tap"
    out_bus = re.compile(r"\s(?:uo_out|uio_out|uio_oe)\[\d+\]\s")
    zero = re.compile(r"^\s*\(INTERCONNECT \S+ \S+ \(0\.000:0\.000:0\.000\)( \(0\.000:0\.000:0\.000\))?\)\s*$")
    lines, out, i = t.splitlines(keepends=True), [], 0
    while i < len(lines):
        line = lines[i]
        sram = 'CELLTYPE "RM_IHPSG13' in line
        if sram or "(TIMINGCHECK" in line:                        # skip the whole block
            if sram and out and out[-1].strip() == "(CELL":
                out.pop()
            depth = 1 if sram else line.count("(") - line.count(")")
            i += 0 if sram else 1
            while i < len(lines) and depth > 0:
                depth += lines[i].count("(") - lines[i].count(")")
                i += 1
            continue
        if "(INTERCONNECT " not in line or (
                not out_bus.search(line) and not zero.match(line) and any(k in line for k in KEY_NETS)):
            out.append(line)
        i += 1
    (OUT / f"{corner}.sdf").write_text("".join(out))


LINE_CELL = re.compile(r"\(INSTANCE (\S*(?:g_tap|g_fine)_\d+__u_buf)\)")
TRIPLE = re.compile(r"\(([0-9.]+):([0-9.]+):([0-9.]+)\)")


def mismatch(corner: str, sigma: float, seed: int) -> Path:
    """The corner's SDF with local mismatch on the delay lines: every buffer of every line (input,
    reference, placer, fine) gets its own delay, each arc scaled by 1 + N(0, sigma), drawn per
    buffer and edge from `seed`. Written as <corner>_mm<seed>.sdf, for `make CORNER=...`."""
    rng = random.Random(seed)
    out, cell = [], None
    for line in (OUT / f"{corner}.sdf").read_text().splitlines(keepends=True):
        m = LINE_CELL.search(line)
        if m:
            cell = m.group(1)
        elif "(CELL" in line:
            cell = None
        if cell and "(IOPATH" in line:
            def scaled(t):
                k = max(0.5, 1 + rng.gauss(0, sigma))         # one factor an edge: min, typ, max
                return "(" + ":".join(f"{float(v) * k:.4f}" for v in t.groups()) + ")"
            line = TRIPLE.sub(scaled, line)
        out.append(line)
    path = OUT / f"{corner}_mm{seed}.sdf"
    path.write_text("".join(out))
    return path


def main() -> None:
    if sys.argv[1] == "--mismatch":                  # gl_sdf.py --mismatch SIGMA SEED [CORNER]
        sigma, seed = float(sys.argv[2]), int(sys.argv[3])
        corner = sys.argv[4] if len(sys.argv) > 4 else "typ"
        print(mismatch(corner, sigma, seed))
        return
    final, pdk = Path(sys.argv[1]), Path(sys.argv[2])
    OUT.mkdir(exist_ok=True)
    models(pdk)
    netlist(final)
    for corner, lib in CORNERS.items():
        sdf(final, corner, lib)
    print(f"{OUT}: netlist, models, SDF {', '.join(CORNERS)}")


if __name__ == "__main__":
    main()
