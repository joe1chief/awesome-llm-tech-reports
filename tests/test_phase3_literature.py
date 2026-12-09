import json
from urllib.error import HTTPError

import pytest

from analytics.prediction import literature


def _arxiv(title="Sparse attention for long context", updated="2026-01-02"):
    return f"""<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom"><entry>
      <id>http://arxiv.org/abs/2601.12345v1</id><title>{title}</title>
      <published>2026-01-02T00:00:00Z</published><updated>{updated}T00:00:00Z</updated>
      <arxiv:doi>10.1234/attention</arxiv:doi></entry></feed>""".encode()


def _openalex(*, date="2026-01-02"):
    return json.dumps({"results": [{
        "id": "https://openalex.org/W123",
        "title": "Sparse attention for long context",
        "doi": "https://doi.org/10.1234/attention",
        "publication_date": date,
    }]}).encode()


def test_dedup_cache_and_strict_cutoff(tmp_path, monkeypatch):
    calls = []

    def request(source, url):
        calls.append(source)
        return _arxiv() if source == "arxiv" else _openalex()

    monkeypatch.setattr(literature, "_request", request)
    args = tmp_path, "sparse attention | long context"
    result = literature.check_literature(*args, as_of="2026-02-01", network=True)
    assert result["novelty_status"] == "already_studied"
    assert len(result["papers"]) == 1
    assert result["papers"][0]["sources"] == ["arxiv", "openalex"]
    assert result == literature.check_literature(*args, as_of="2026-02-01")
    assert calls == ["arxiv", "openalex"]
    result = literature.check_literature(*args, as_of="2026-01-01", network=True)
    assert result["status"] == "searched"
    assert result["novelty_status"] == "unverified"
    assert result["papers"] == []


def test_missing_provider_cannot_assert_coverage(tmp_path, monkeypatch):
    def request(source, url):
        if source == "openalex":
            raise HTTPError(url, 429, "quota", None, None)
        return _arxiv()

    monkeypatch.setattr(literature, "_request", request)
    result = literature.check_literature(
        tmp_path, "sparse attention | long context", as_of="2026-02-01", network=True,
    )
    assert result["status"] == "partial"
    assert result["novelty_status"] == "unverified"
    assert result["source_states"]["openalex"]["error"] == "HTTP 429"
    assert len(result["papers"]) == 1


def test_invalid_feed_and_post_cutoff_arxiv_revision_are_not_evidence(tmp_path, monkeypatch):
    def request(source, url):
        if source == "openalex":
            return b'{"unexpected": []}'
        return _arxiv(updated="2026-02-02")

    monkeypatch.setattr(literature, "_request", request)
    result = literature.check_literature(
        tmp_path, "sparse attention | long context", as_of="2026-02-01", network=True,
    )
    assert result["source_states"]["openalex"]["error"] == "invalid_response"
    assert result["papers"] == []


def test_no_network_default_invalid_inputs_and_no_hits(tmp_path, monkeypatch):
    def never_request(*args):
        pytest.fail("offline default must not make a request")

    monkeypatch.setattr(literature, "_request", never_request)
    result = literature.check_literature(tmp_path, "sparse attention", as_of="2026-02-01")
    assert result["status"] == "unavailable"
    assert result["novelty_status"] == "unverified"
    with pytest.raises(ValueError):
        literature.check_literature(tmp_path, "what is the", as_of="2026-02-01")
    with pytest.raises(ValueError):
        literature.check_literature(tmp_path, "sparse attention", as_of="2026-02-30")
