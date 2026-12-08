from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_observatory_has_a_homepage_section_and_local_destinations():
    home = (DOCS / "index.html").read_text(encoding="utf-8")
    assert 'href="#technical-observatory"' in home.split("</nav>", 1)[0]
    _, section = home.split('id="technical-observatory"', 1)
    section = section.split("</section>", 1)[0]
    assert ">Technical Observatory</h2>" in section
    for link in ("observatory/", "observatory/landscape.html", "observatory/corpus.html", "observatory/topics.html"):
        assert f'href="{link}"' in section
        target = DOCS / (link + "index.html" if link.endswith("/") else link)
        assert target.is_file()


def test_pages_share_the_almanac_tokens():
    assert (DOCS / "css/almanac.css").is_file()
    for path in ("index.html", "timeline.html"):
        assert 'href="css/almanac.css"' in (DOCS / path).read_text(encoding="utf-8")
    for path in ("index.html", "landscape.html", "corpus.html", "topics.html", "status.html"):
        assert 'href="../css/almanac.css"' in (DOCS / "observatory" / path).read_text(encoding="utf-8")
    asset = "assets/diagrams/durer-northern-sky-ink.png"
    assert f'src="{asset}"' in (DOCS / "index.html").read_text(encoding="utf-8")
    assert (DOCS / asset).read_bytes() == (DOCS.parent / "assets/source/durer-northern-sky-ink.png").read_bytes()


def test_archival_imprint_and_provenance_are_generated_in_the_published_views():
    for path in ("index.html", "timeline.html", "observatory/index.html", "observatory/landscape.html",
                 "observatory/corpus.html", "observatory/topics.html"):
        contents = (DOCS / path).read_text(encoding="utf-8")
        prefix = "../" if "/" in path else ""
        assert f'<link rel="icon" href="{prefix}assets/ex-libris.svg"' in contents
        assert 'class="almanac-colophon"' in contents
        assert "ARCHIVAL EDITION · REV 2026.12" in contents
    landscape = (DOCS / "observatory/landscape.html").read_text(encoding="utf-8")
    assert landscape.index('class="almanac-plot"') < landscape.index('MORE INFO')
    assert 'class="source-chip" href="archive-cooccurrence.json"' in landscape
