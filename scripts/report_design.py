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


def favicon(prefix=""):
    return f'<link rel="icon" href="{prefix}assets/ex-libris.svg" type="image/svg+xml">'


def colophon(prefix=""):
    return (f'<p class="almanac-colophon"><img src="{prefix}assets/ex-libris.svg" width="24" height="24" alt="">'
            f'<span>{COLOPHON.replace("&", "&amp;")}</span></p>')
