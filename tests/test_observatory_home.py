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
