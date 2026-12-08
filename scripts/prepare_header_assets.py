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
    with Image.open(SOURCE / "durer-northern-sky.jpg") as plate:
        # Keep the original composition (including the chart's engraved title).
        plate = ImageOps.grayscale(plate)
        alpha = ImageOps.autocontrast(plate, cutoff=(1, 4)).point(lambda value: round((255 - value) * .89))
        # Indexed PNG: 32 ink densities, over transparent paper.
        indexed = alpha.point(lambda value: value // 16).convert("P")
        indexed.putpalette([11, 25, 115] * 256)
        indexed.save(SOURCE / "durer-northern-sky-ink.png", transparency=bytes(min(i * 16, 255) for i in range(16)),
                     optimize=True, bits=4)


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
    parser.add_argument("--font-sources", type=Path, required=True)
    parser.add_argument("--prepare-engraving", action="store_true")
    args = parser.parse_args()
    if args.prepare_engraving:
        prepare_engraving()
    prepare_glyphs(args.font_sources)
