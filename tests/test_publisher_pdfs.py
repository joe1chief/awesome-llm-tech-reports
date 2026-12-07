import hashlib
import json

import pytest

import report_resolution as resolver
from report_catalog import portal_models, read_catalog
from report_watch import SOURCES, project, try_report

REV = "a" * 40
REPO = "MiniMax-AI/MiniMax-M4"
ROOT = f"https://raw.githubusercontent.com/{REPO}/{REV}/"
PATH = "docs/MiniMax_M4_Technical_Report.pdf"
PDF = b"%PDF-1.7\nfixture\n%%EOF"
CONFIG = json.loads(SOURCES.read_text())


class EmptyArxiv:
    def query(self, **_):
        return []


@pytest.fixture
def m4():
    return next(row for row in read_catalog() if row["model"] == "MiniMax M4")


@pytest.fixture
def publisher(monkeypatch):
    def setup(readme, *, cover="MiniMax-M4: Scaling Model Intelligence Under Compute Constraints", pdf=PDF):
        calls = []
        def fetch(url, hosts, limit):
            calls.append(url)
            if url.startswith("https://api.github.com/"):
                assert hosts == {"api.github.com"}
                assert limit == 1_000_000
                return json.dumps({"sha": REV}).encode(), {}
            assert hosts == {"raw.githubusercontent.com"}
            if url == ROOT + "README.md":
                assert limit == 1_000_000
                return readme.encode(), {}
            assert url == ROOT + PATH
            assert limit == resolver.MAX_PDF
            return pdf, {}

        monkeypatch.setattr(resolver, "fetch", fetch)
        monkeypatch.setattr(resolver, "pdf_evidence", lambda _: ([cover], "Verified title and abstract."))
        return calls

    return setup


@pytest.mark.parametrize("link", [PATH, f"https://github.com/{REPO}/blob/main/{PATH}"])
def test_publisher_readme_selects_the_pdf_from_its_immutable_commit(m4, publisher, link):
    calls = publisher(f"[Technical report]({link})")
    report, warnings = resolver.resolve_report(m4, None, CONFIG["minimax"], EmptyArxiv())
    assert not warnings
    assert calls == [f"https://api.github.com/repos/{REPO}/commits/HEAD", ROOT + "README.md", ROOT + PATH]
    assert report["url"] == ROOT + PATH
    assert report["kind"] == "technical report"
    assert report["revision"] == hashlib.sha256(PDF).hexdigest()

    row = {**m4, "report": report}
    older = {**report, "url": ROOT.replace(REV, "b" * 40) + PATH}
    older["pdf"] = older["url"]
    assert resolver.publisher_pdf({**row, "report": older}, CONFIG["minimax"])["url"] == older["url"]
    assert not try_report(row, CONFIG["minimax"], EmptyArxiv(), "2026-12-07")
    assert row["retry_on"] == "2026-12-14"


@pytest.mark.parametrize(
    ("readme", "cover", "payload", "warning"),
    [
        ("[Report](https://github.com/other/repo/blob/main/" + PATH + ")", "MiniMax M4", PDF, "README"),
        ("[Report](docs/other.pdf)", "MiniMax M4", PDF, "README"),
        (f"[Report]({PATH})", "MiniMax M3 Technical Report", PDF, "subject"),
        (f"[Report]({PATH})", "MiniMax M4", b"%PDF-1.7", "incomplete PDF"),
        (f"[Report]({PATH})", "MiniMax M4", b"<html>unavailable</html>", "did not return a PDF"),
    ],
)
def test_bad_candidates_keep_the_previous_document(m4, publisher, readme, cover, payload, warning):
    initial = m4["report"]
    calls = publisher(readme, cover=cover, pdf=payload)
    warnings = try_report(m4, CONFIG["minimax"], EmptyArxiv(), "2026-12-07")
    assert warnings and warning in warnings[0]
    assert m4["report"] == initial
    if warning == "README":
        assert ROOT + PATH not in calls


def test_extensionless_publisher_pdf_survives_projection(monkeypatch):
    row = next(x for x in read_catalog() if x["model"] == "Molmo3-4B")
    url = "https://allenai.org/papers/molmo3"
    def fetch(target, hosts, limit):
        assert target == url and hosts == {"allenai.org"} and limit == resolver.MAX_PDF
        return PDF, {}
    monkeypatch.setattr(resolver, "fetch", fetch)
    monkeypatch.setattr(resolver, "pdf_evidence", lambda _: (["Molmo3: Technical Report"], "A family report."))
    report, errors = resolver.resolve_report(row, None, CONFIG["allenai"], EmptyArxiv())
    assert not errors
    model, = portal_models(project([{**row, "report": report}], CONFIG))["models"]
    assert model["pdf_url"] == url
    assert model["report_kind"] == "technical report"


def test_family_mapping_does_not_extend_to_gigachat_37b(monkeypatch):
    def unexpected_fetch(*_):
        pytest.fail("The 708B README must not be fetched for the 37B row")
    monkeypatch.setattr(resolver, "fetch", unexpected_fetch)
    assert resolver.publisher_pdf({"model": "GigaChat4-37B-A4B"}, CONFIG["sber"]) is None
