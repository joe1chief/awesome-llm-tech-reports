from pathlib import Path

from report_observatory_archive import allocate, build, graph, render


def test_archive_allocation_is_fair_and_ignores_untrusted_paths():
    paths = ["2025/a/z.pdf", "2025/a/b.pdf", "2026/b/c.pdf", "2026/b/c.pdf", "pdf/legacy.pdf", "../x.pdf"]
    rows = [{"report": {"file": p}} for p in paths]
    assert list(allocate(rows)) == ["2025/a/b.pdf", "2026/b/c.pdf", "pdf/legacy.pdf", "2025/a/z.pdf"]
    assert list(allocate(rows[::-1])) == list(allocate(rows))


def test_graph_counts_pages_and_unique_bytes_without_cross_page_edges():
    def page(n, *ids):
        return {"page": n, "concept_ids": list(ids)}
    expected = [
        {"status": "scanned", "path": "a", "sha256": "one", "pages": [page(1, "a", "a", "b"), page(2, "a", "b")]},
        {"status": "scanned", "path": "copy", "sha256": "one", "pages": [page(1, "a", "b")]},
        {"status": "scanned", "path": "b", "sha256": "two", "pages": [page(1, "a"), page(2, "c")]},
        {"status": "parse_error", "path": "c", "pages": []},
    ]
    g = graph(expected)
    assert [node["id"] for node in g["nodes"]] == ["a", "b", "c"]
    assert g["unique_documents_with_text"] == 2
    [edge] = g["edges"]
    assert (edge["source"], edge["target"], edge["supporting_documents"], edge["supporting_pages"]) == ("a", "b", 1, 2)
    assert {p["path"] for p in edge["mentions"]} == {"a"}


def test_an_unavailable_archive_appears_in_coverage_not_the_graph(tmp_path):
    taxonomy = Path("data/observatory/taxonomy.json").read_bytes()
    rows = [{"report": {"file": "2025/x/absent.pdf"}}]
    result = build(rows, tmp_path, b"test catalog", taxonomy)
    assert result["coverage"]["status_counts"] == {"missing_or_unsafe_path": 1}
    assert result["graph"]["edges"] == [] and result["graph"]["unique_documents_with_text"] == 0
    assert "navigation signals, not claims of adoption" in render(result)


def test_archive_cache_reuses_bytes_and_invalidates_on_input_changes(tmp_path, monkeypatch):
    import json

    import report_observatory_archive as archive

    taxonomy = Path("data/observatory/taxonomy.json").read_bytes()
    docs = ["2025/x/a.pdf", "2025/x/b.pdf"]
    rows = [{"report": {"file": name}} for name in docs]
    (tmp_path / docs[0]).parent.mkdir(parents=True)
    for name, content in zip(docs, [b"a", b"b"]):
        (tmp_path / name).write_bytes(content)
    cache = tmp_path / "memo.json"
    calls = []

    class FakeReader:
        is_encrypted = False

        def __init__(self, data):
            calls.append(data.getvalue())
            self.pages = [self]

        def extract_text(self):
            return "mixture of experts / private sentinel"

    monkeypatch.setattr(archive, "PdfReader", FakeReader)
    cold = build(rows, tmp_path, b"catalog one", taxonomy, cache)
    assert calls == [b"a", b"b"]
    assert "private sentinel" not in cache.read_text()
    calls.clear()
    assert build(rows, tmp_path, b"catalog one", taxonomy, cache) == cold
    assert build(rows, tmp_path, b"unrelated catalog change", taxonomy, cache)["graph"] == cold["graph"]
    assert calls == []

    (tmp_path / docs[1]).write_bytes(b"new b")
    updated = build(rows, tmp_path, b"catalog one", taxonomy, cache)
    assert calls == [b"new b"]
    calls.clear()
    assert updated != cold
    assert updated == build(rows, tmp_path, b"catalog one", taxonomy)
    assert calls == [b"a", b"new b"]

    calls.clear()
    build(rows, tmp_path, b"catalog one", taxonomy + b"\n", cache)
    assert calls == [b"a", b"new b"]

    calls.clear()
    monkeypatch.setattr(archive, "parser_version", "different")
    build(rows, tmp_path, b"catalog one", taxonomy + b"\n", cache)
    assert calls == [b"a", b"new b"]

    calls.clear()
    data = json.loads(cache.read_text())
    fingerprint = archive.sha256(b"a").hexdigest()
    data["records"][fingerprint][0]["concept_ids"] = ["not-in-taxonomy"]
    cache.write_text(json.dumps(data))
    build(rows, tmp_path, b"catalog one", taxonomy + b"\n", cache)
    assert calls == [b"a"]

    calls.clear()
    cache.write_text("{ incomplete")
    build(rows, tmp_path, b"catalog one", taxonomy + b"\n", cache)
    assert calls == [b"a", b"new b"]


def test_archive_failure_is_retried_instead_of_cached(tmp_path, monkeypatch):
    import report_observatory_archive as archive

    taxonomy = Path("data/observatory/taxonomy.json").read_bytes()
    path = "2025/x/a.pdf"
    (tmp_path / path).parent.mkdir(parents=True)
    (tmp_path / path).write_bytes(b"retry")
    calls = []

    def fail(data):
        calls.append(data.getvalue())
        raise ValueError("temporary parse error")

    monkeypatch.setattr(archive, "PdfReader", fail)
    for _ in range(2):
        out = build([{"report": {"file": path}}], tmp_path, b"catalog", taxonomy, tmp_path / "memo.json")
        assert out["coverage"]["status_counts"] == {"parse_error": 1}
    assert calls == [b"retry", b"retry"]
