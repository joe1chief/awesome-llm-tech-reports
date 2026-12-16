"""Shared renderer tokens for the technical almanac's generated assets."""

PAPER = "#faf9f5"
WHITE = "#ffffff"
INK = "#181619"
SECONDARY = "#4a4e54"
MUTED = "#626971"
NAVY = "#1b4d89"
SLATE = "#3e6c84"
PLATE = "#eaf1f8"
TINT = "#eaf1f8"
BORDER = "#ddd9d0"
COBALT_VIVID = "#2470c4"
STEEL_MID = "#6b9bb3"
PLUM = "#5c4c69"
PLUM_WASH = "#e8e2ee"
TERRACOTTA = "#b54b3c"
TERRACOTTA_WASH = "#faf0ed"
GRID = "#ece9e2"
COBALT_WASH = "#dde8f5"
OLIVE = "#443b1c"
OLIVE_WASH = "#e9e6d2"
STEEL_WASH = "#dcebf2"
GOLD_WASH = "#fcecb3"
CORAL_WASH = "#f8e0d8"
TERRACOTTA_DEEP = "#9e3b2e"

COLOPHON = "ARCHIVAL EDITION · REV 2026.12 · SET IN NEWSREADER, NOTO SERIF SC & IBM PLEX MONO"


def colophon():
    return f'<p class="almanac-colophon"><span>{COLOPHON.replace("&", "&amp;")}</span></p>'
