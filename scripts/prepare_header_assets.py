"""One-time offline preparation of the checked-in plate and glyph paths.

Requires Pillow and fontTools only when replacing artwork or fonts.
Font download details and reproduction steps are in assets/fonts/SOURCES.md.
"""
import argparse
import json
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets/source"
FONTS = ROOT / "assets/fonts"


def prepare_engraving():
    # A fixed crop preserves the chart's circular boundary while removing the scan's title rule.
    with Image.open(SOURCE / "durer-northern-sky.jpg") as original:
        rgba = original.convert("RGBA")
        white = Image.new("RGBA", rgba.size, "#ffffff")
        gray = ImageOps.grayscale(Image.alpha_composite(white, rgba)).crop((13, 53, 686, 735))
    hist = gray.histogram()
    if sum(hist[:89]) > gray.width * gray.height / 2:
        gray = ImageOps.invert(gray)
    # A clean scan uses the guide's 220/255 white point. Quantize ink
    # density, not raw RGB, to keep the checked-in plate small.
    alpha = gray.point(lambda value: max(0, min(15, round((220 - value) * 15 / 220))))
    colors = [(234, 241, 248), (62, 108, 132), (27, 77, 137)]
    palette = []
    for level in range(16):
        pos = 2 * level / 15
        left = min(int(pos), 1)
        fraction = pos - left
        palette.extend(round(a + (b - a) * fraction) for a, b in zip(colors[left], colors[left + 1], strict=True))
    plate = Image.frombytes("P", alpha.size, alpha.tobytes())
    plate.putpalette(palette + [0] * (768 - len(palette)))
    plate.save(SOURCE / "durer-northern-sky-ink.png", optimize=True, bits=4)
    assets = ROOT / "docs/assets/diagrams"
    plate.save(assets / "durer-northern-sky-ink.png", optimize=True, bits=4)
    web = plate.convert("RGB").resize((440, 446), Image.Resampling.LANCZOS)
    web.save(assets / "durer-northern-sky-web.webp", "WEBP", quality=78, method=6)


def prepare_glyphs(fonts_dir):
    result = {}
    characters = "".join(chr(i) for i in range(32, 127)) + "–·"
    for role, filename in (("serif", "Newsreader"), ("sans", "Inter"), ("mono", "IBMPlexMono")):
        font = TTFont(fonts_dir / (filename + ".ttf"))
        glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
        paths = {}
        for char in characters + ("Ü" if role == "mono" else ""):
            glyph = glyphs[cmap[ord(char)]]
            pen = SVGPathPen(glyphs)
            glyph.draw(pen)
            paths[char] = [int(glyph.width), pen.getCommands()]
        result[role] = {"units": font["head"].unitsPerEm, "paths": paths}
    (FONTS / "header-glyphs.json").write_text(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font-sources", type=Path)
    parser.add_argument("--prepare-engraving", action="store_true")
    args = parser.parse_args()
    if args.prepare_engraving:
        prepare_engraving()

    if args.font_sources:
        prepare_glyphs(args.font_sources)
    elif not args.prepare_engraving:
        parser.error("provide --font-sources or --prepare-engraving")
