"""Shared renderer tokens for the technical almanac's generated assets."""

PAPER = "#faf9f5"
WHITE = "#ffffff"
INK = "#14171f"
SECONDARY = "#4b5563"
MUTED = "#717886"
NAVY = "#141b34"
SLATE = "#4f6b9b"
PLATE = "#eef2f8"
TINT = "#e8edf5"
BORDER = "#dddad0"
GRID = "#eceae2"

COLOPHON = "ARCHIVAL EDITION · REV 2026.12 · SET IN NEWSREADER, NOTO SERIF SC & IBM PLEX MONO"


def colophon():
    return f'<p class="almanac-colophon"><span>{COLOPHON.replace("&", "&amp;")}</span></p>'
