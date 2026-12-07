"""One-time offline preparation of the checked-in plate and glyph paths.

Requires Pillow and fontTools only when replacing artwork or fonts.
Run from the repository root: python scripts/prepare_header_assets.py
"""
import json
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets/source"
FONTS = ROOT / "assets/fonts"


def main():
    with Image.open(SOURCE / "durer-northern-sky.jpg") as plate:
        # Keep the original composition (including the chart's engraved title).
        plate = ImageOps.grayscale(plate)
        alpha = ImageOps.autocontrast(plate, cutoff=(1, 4)).point(lambda value: round((255 - value) * .89))
        # Indexed PNG: 32 ink densities, over transparent paper.
        indexed = alpha.point(lambda value: value // 16).convert("P")
        indexed.putpalette([11, 25, 115] * 256)
        indexed.save(SOURCE / "durer-northern-sky-ink.png", transparency=bytes(min(i * 16, 255) for i in range(16)),
                     optimize=True, bits=4)
    result = {}
    characters = "".join(chr(i) for i in range(32, 127)) + "–·"
    for role, filename in (("serif", "DejaVuSerif"), ("sans", "DejaVuSans"), ("mono", "DejaVuSansMono")):
        font = TTFont(FONTS / (filename + ".ttf"))
        glyphs, cmap = font.getGlyphSet(), font.getBestCmap()
        paths = {}
        for char in characters:
            glyph = glyphs[cmap[ord(char)]]
            pen = SVGPathPen(glyphs)
            glyph.draw(pen)
            paths[char] = [int(glyph.width), pen.getCommands()]
        result[role] = {"units": font["head"].unitsPerEm, "paths": paths}
    (FONTS / "header-glyphs.json").write_text(json.dumps(result, sort_keys=True, separators=(",", ":")) + "\n")


if __name__ == "__main__":
    main()
