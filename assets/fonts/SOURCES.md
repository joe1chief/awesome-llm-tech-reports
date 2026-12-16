# Offline README figure lettering

The generated GitHub README figures draw the ASCII glyph outlines stored in
`header-glyphs.json`, plus en dash, middle dot, and a mono Ü for the engraving credit. This avoids relying on GitHub
SVG image rendering to download live fonts. Other characters use the viewer's
fallback fonts. Pages prefer the matching web families and local Noto Serif SC
and Noto Sans SC for Chinese.

| Family, weight | Static source | SHA-256 |
| --- | --- | --- |
| [Newsreader, 400](LICENSE-Newsreader.txt) | [Google Fonts TTF, v26](https://fonts.gstatic.com/s/newsreader/v26/cY9qfjOCX1hbuyalUrK49dLac06G1ZGsZBtoBCzBDXXD9JVF438weI_ADA.ttf) | `b8f5e0a8bdd6a12c722ca5635d9da87e77ccbb2d0172112e34e00c4e55f2cd5a` |
| [Inter, 400](LICENSE-Inter.txt) | [Google Fonts TTF, v20](https://fonts.gstatic.com/s/inter/v20/UcCO3FwrK3iLTeHuS_nVMrMxCp50SjIw2boKoduKmMEVuLyfMZg.ttf) | `1b08e7fc267a5c7e1d614100f604b83e7e8a0be241f0f288faa2b3ac93a683ba` |
| [IBM Plex Mono, 400](LICENSE-IBMPlexMono.txt) | [Google Fonts TTF, v23](https://fonts.gstatic.com/s/ibmplexmono/v23/-F63fjptAgt5VM-kVkqdyU8n5ig.ttf) | `5cbc4288c3489acb668caf9bb59fcab8767f961575ad74c1366c40bc43a8cde3` |

Reproduction only: save the verified files as `Newsreader.ttf`, `Inter.ttf`,
and `IBMPlexMono.ttf` in a local directory and run
`uv run --with fonttools==4.69.1 --with pillow scripts/prepare_header_assets.py --font-sources /path/to/fonts`.
Normal generation and CI use the checked-in outlines and need no font download.

## Pages fonts

The static site serves Latin WOFF2 subsets from `docs/assets/fonts/`. These
are unchanged files from [Fontsource](https://fontsource.org/) packages
`@fontsource-variable/newsreader@5.3.1`,
`@fontsource-variable/inter@5.3.2`, and
`@fontsource/ibm-plex-mono@5.3.2`. Their SIL Open Font Licenses are bundled
alongside them. The browser falls back to locally available CJK fonts, without
making a third-party font request.
