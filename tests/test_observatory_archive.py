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
