import hashlib
import json
from pathlib import Path
import re
import socket

import pytest

from analytics.extraction import parser


HTML = b"""<!doctype html><html><body><nav>Not a report fact</nav>
<main><article class="ltx_document"><section id="method"><h1>Methods</h1>
<p>We train the <strong>model</strong>. It uses grouped query attention and a stable
initialization for experiments on the benchmark suite.</p>
<script>untrusted script</script><table><tr><th>Metric</th><th>Score</th></tr>
<tr><td>Speed</td><td>55</td></tr></table>
</section></article></main></body></html>"""


def test_html_and_tables_have_clean_text_and_real_anchor():
    engine, blocks, _ = parser._parse(HTML)
    assert engine == "html"
    plain = "\n".join(b["text"] for b in blocks)
    assert "We train the model." in plain
    assert "Not a report fact" not in plain and "untrusted script" not in plain
    assert "| Metric | Score |\n| --- | --- |\n| Speed | 55 |" in plain
    for block in blocks:
        assert block["section_path"][0] == "Methods"
        assert block["anchor"] == "method"
        assert block["page"] is None
        assert re.fullmatch(r"s\d{5}", block["section_id"])


def test_prioritizes_arxiv_html_and_reuses_remote_parse(tmp_path, monkeypatch):
    calls = []
    def fetch(url):
        calls.append(url)
        return url, "text/html", HTML
    monkeypatch.setattr(parser, "_fetch", fetch)
    doc = {"doc_id": "doc:test", "arxiv_id": "2501.02345v2", "url": "https://arxiv.org/abs/2501.02345v2",
           "archive_path": "2025/publisher/example.pdf", "content_sha256": "a" * 64}
    first = parser.parse_document(tmp_path, doc)
    second = parser.parse_document(tmp_path, doc)
    third = parser.parse_document(tmp_path, doc, offline=True)
    assert calls == ["https://arxiv.org/html/2501.02345v2"]
    assert first["source_kind"] == "arxiv_html" and first["source_sha256"] == hashlib.sha256(HTML).hexdigest()
    assert not first["cache_hit"] and second["cache_hit"] and third["offline_cache"]
    assert first["doc_text_hash"] == third["doc_text_hash"]
    assert len(list((tmp_path / ".cache/parsed_docs").glob("doc:test_*.json"))) == 1


def test_blocks_private_hosts_and_https_redirect_schemes(monkeypatch):
    for url in ("http://example.org/x", "https://user@example.org/report",
                "https://metadata.internal/x", "https://example.org:444/x", "file:///etc/hosts"):
        with pytest.raises(parser.ParserError):
            parser._url_parts(url)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 0, "", ("192.168.1.4", 443)),
    ])
    with pytest.raises(parser.ParserError, match="non-public"):
        parser._addresses("example.org")


def test_verified_archive_integrity_and_page_number(tmp_path):
    root = Path(__file__).resolve().parents[1]
    docs = [json.loads(line) for line in (root / "data/normalized/documents.jsonl").read_text().splitlines()]
    source = next(d for d in docs if d["archive_path"] == "2025/deepseek/2025-01_deepseek-r1.pdf")
    target = tmp_path / source["archive_path"]
    target.parent.mkdir(parents=True)
    target.write_bytes((root / source["archive_path"]).read_bytes())
    parsed = parser.parse_document(tmp_path, source, offline=True)
    assert parsed["source_sha256"] == source["content_sha256"]
    assert parsed["source_kind"] == "archived_pdf"
    assert len({section["page"] for section in parsed["sections"]}) > 5
    with pytest.raises(parser.ParserError, match="SHA-256 mismatch"):
        parser.parse_document(tmp_path, {**source, "content_sha256": "b" * 64}, offline=True)
    assert parser.parse_document(tmp_path, source, offline=True)["cache_hit"]


def test_arxiv_proxy_never_follows_another_host_or_paper():
    policy = parser._ArxivRedirect("2501.02345v2")
    for url in ("https://127.0.0.1/html/2501.02345v2", "https://arxiv.org/html/2501.02346v2",
                "https://arxiv.org/html/2501.02345v1", "https://arxiv.org/html/2501.02345v2?redirect=other"):
        with pytest.raises(parser.ParserError):
            policy.redirect_request(None, None, 302, "", {}, url)
