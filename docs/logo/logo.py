#!/usr/bin/env python3
"""logo.py - the Ticksplitter logo and its theme, in one place.

The mark: two clock edges (the bars) and a signal crossing them, its edge falling between the two:
an edge placed inside a clock, which is what the chip does. The title: the name in Source Code Pro
Semibold, outlined (an SVG shows the same everywhere, with no font installed), on a ruler of ticks
whose one accent tick sits under the mark's edge.

The theme, for anything made later (pages, figures, slides): THEMES below. Dark is the palette of
theotacconi.pages.dev, which web/ uses; light keeps its hues for white pages, the accent darkened
to #b87800 (3.7:1 on white, where #ffb000 would be 1.8:1).

Writes, beside this file, mark-{dark,light}.svg (200 x 200) and title-{dark,light}.svg (the README's
head, shown by theme with <picture>); into web/assets/, the site's: favicon.svg (dark or light with
the browser), lockup.svg (the mark and the name, for the page's header) and, with --png (Chrome and
Pillow), the PNG icons, favicon.ico and social.png (the 1200 x 630 card a shared link shows).

    pip install fonttools [pillow] && python3 docs/logo/logo.py [--png]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
WEB = HERE.parents[1] / "web" / "assets"
FONT = "/usr/share/fonts/adobe-source-code-pro-fonts/SourceCodePro-Semibold.otf"   # SIL OFL 1.1

THEMES = {
    # page and surface: backgrounds; ink: the clocks, the title, text; muted: secondary text;
    # rule: lines, the ruler; accent: the signal, links, what matters
    "dark": dict(page="#141210", surface="#1a1714", ink="#e6e1d6", muted="#9a9388", rule="#4a4036",
                 accent="#ffb000"),
    "light": dict(page="#f6f3ee", surface="#ffffff", ink="#141210", muted="#6b645a", rule="#cfc6b8",
                  accent="#b87800"),
}

EDGE = 106          # the signal's edge in the mark's 200-unit box: right of the middle, inside the clock


def mark(t: dict, x: float = 0, y: float = 0, s: float = 1.0) -> str:
    """The mark in a 200 x 200 box, placed at (x, y) and scaled by s."""
    return (f'<g transform="translate({x:g},{y:g}) scale({s:g})">'
            f'<rect x="44" y="30" width="20" height="140" fill="{t["ink"]}"/>'
            f'<rect x="136" y="30" width="20" height="140" fill="{t["ink"]}"/>'
            f'<path d="M14 132 H{EDGE} V68 H186" fill="none" stroke="{t["accent"]}" stroke-width="16"/></g>')


def text_path(txt: str, size: float) -> tuple[str, float]:
    """`txt` as one SVG path of outlined glyphs, baseline at y = 0; and its width."""
    font = TTFont(FONT)
    glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
    k = size / font["head"].unitsPerEm
    pen, x = SVGPathPen(glyphs), 0.0
    for ch in txt:
        g = cmap[ord(ch)]
        glyphs[g].draw(TransformPen(pen, (k, 0, 0, -k, x, 0)))
        x += glyphs[g].width * k
    return pen.getCommands(), x


def title(t: dict) -> str:
    """The mark above, the name below on its ruler of ticks."""
    W, M = 640, 150
    mx = (W - M) / 2
    d, tw = text_path("Ticksplitter", 64)
    tx, base = (W - tw) / 2, M + 70
    ry = base + 34
    parts = [mark(t, mx, 6, M / 200),
             f'<path transform="translate({tx:.1f},{base})" d="{d}" fill="{t["ink"]}"/>',
             f'<rect x="{tx:.1f}" y="{ry}" width="{tw:.1f}" height="2" fill="{t["rule"]}"/>']
    for i in range(33):
        x, h = tx + tw * i / 32, 10 if i % 8 == 0 else 5
        parts.append(f'<rect x="{x - 1:.1f}" y="{ry - h}" width="2" height="{h}" fill="{t["rule"]}"/>')
    edge = mx + EDGE * M / 200                       # the mark's edge, carried down to the ruler
    parts.append(f'<rect x="{edge - 2:.1f}" y="{ry - 16}" width="4" height="18" fill="{t["accent"]}"/>')
    H = ry + 6
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
            f'role="img" aria-label="Ticksplitter">{"".join(parts)}</svg>\n')


def mark_svg(t: dict) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="200" viewBox="0 0 200 200" '
            f'role="img" aria-label="Ticksplitter">{mark(t)}</svg>\n')


def favicon_svg() -> str:
    """The mark in the browser's theme: light ink on a dark tab bar, dark ink on a light one."""
    d, l = THEMES["dark"], THEMES["light"]
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200"><style>'
            f'.i{{fill:{d["ink"]}}}.a{{stroke:{d["accent"]}}}'
            f'@media (prefers-color-scheme: light){{.i{{fill:{l["ink"]}}}.a{{stroke:{l["accent"]}}}}}</style>'
            '<rect class="i" x="44" y="30" width="20" height="140"/><rect class="i" x="136" y="30" width="20" height="140"/>'
            f'<path class="a" d="M14 132 H{EDGE} V68 H186" fill="none" stroke-width="16"/></svg>\n')


def lockup_svg(t: dict) -> str:
    """The mark, then the name: one line, for a page's header (40 units tall)."""
    d, tw = text_path("Ticksplitter", 26)
    W = 50 + tw
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W:.0f}" height="40" viewBox="0 0 {W:.1f} 40" '
            f'role="img" aria-label="Ticksplitter">{mark(t, 0, 0, 0.2)}'
            f'<path transform="translate(50,29)" d="{d}" fill="{t["ink"]}"/></svg>\n')


def png(html: str, size: tuple[int, int], out: Path) -> None:
    """`html` rendered by headless Chrome at `size` pixels into `out`."""
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(f'<!doctype html><body style="margin:0">{html}</body>')
        subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
                        f"--user-data-dir={tmp}/profile", f"--window-size={size[0]},{size[1]}",
                        f"--screenshot={out}", page.as_uri()], check=True, capture_output=True)


def web_png() -> None:
    """The icons (the mark on the dark page), favicon.ico and the social card."""
    from PIL import Image
    t = THEMES["dark"]

    def tile(px: int, fill: float) -> str:
        m = px * fill
        return (f'<svg width="{px}" height="{px}" viewBox="0 0 {px} {px}"><rect width="{px}" height="{px}" fill="{t["page"]}"/>'
                f'{mark(t, (px - m) / 2, (px - m) / 2, m / 200)}</svg>')
    png(tile(512, 0.78), (512, 512), WEB / "icon-512.png")
    png(tile(512, 0.62), (512, 512), WEB / "icon-maskable.png")    # inside the 80% safe circle
    big = Image.open(WEB / "icon-512.png").convert("RGB")
    big.resize((192, 192), Image.LANCZOS).save(WEB / "icon-192.png")
    big.resize((180, 180), Image.LANCZOS).save(WEB / "apple-touch-icon.png")
    big.save(WEB / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48)])
    card = (f'<div style="width:1200px;height:630px;background:{t["page"]};display:flex;flex-direction:column;'
            f'align-items:center;justify-content:center;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif">'
            f'<div style="width:760px">{title(t).replace("<svg ", "<svg style=\'width:100%;height:auto\' ", 1)}</div>'
            f'<div style="color:{t["muted"]};font-size:30px;margin-top:34px">'
            f'Write a program, run it on the chip, see every edge at its tick</div></div>')
    png(card, (1200, 630), WEB / "social.png")


if __name__ == "__main__":
    WEB.mkdir(parents=True, exist_ok=True)
    (WEB / "favicon.svg").write_text(favicon_svg())
    (WEB / "lockup.svg").write_text(lockup_svg(THEMES["dark"]))
    if "--png" in sys.argv:
        web_png()
    print("web/assets/: favicon.svg lockup.svg" + (" icon-512.png icon-maskable.png icon-192.png "
          "apple-touch-icon.png favicon.ico social.png" if "--png" in sys.argv else ""))

    for name, t in THEMES.items():
        (HERE / f"mark-{name}.svg").write_text(mark_svg(t))
        (HERE / f"title-{name}.svg").write_text(title(t))
        print(f"docs/logo/mark-{name}.svg docs/logo/title-{name}.svg")
