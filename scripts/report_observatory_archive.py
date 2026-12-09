"""Build a bounded, reproducible page-level co-occurrence view from local archives."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from hashlib import sha256
from html import escape

from observatory_views import CATALOG_LINK, assets, navigation
from io import BytesIO
from itertools import combinations
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from math import cos, pi, sin
from urllib.parse import quote

from pypdf import PdfReader, __version__ as parser_version
from pypdf.errors import PyPdfError

from report_design import colophon
from report_catalog import CATALOG, PDF_PATH, ROOT, put, read_catalog
from report_observatory import DATA, mention_candidates, validate_taxonomy
from report_observatory_matrix import STYLES

MAX_ARCHIVES = 120
MAX_PAGES = 3
MAX_BYTES = 16 * 1024 * 1024
MAX_TEXT = 18_000
TAXONOMY = DATA / "taxonomy.json"
REPO = "https://github.com/joe1chief/awesome-llm-tech-reports"



class ArchiveCache:
    """Optional, bounded memoization of page metadata, never PDF bytes or page text."""

    MAX_CACHE_BYTES = 2 * 1024 * 1024

    def __init__(self, path, taxonomy_bytes, concepts):
        self.path = path
        self.concepts = concepts
        self.stats = Counter()
        self.current = {}
        self.previous = {}
        source = Path(__file__).resolve()
        self.identity = {
            "archive_code": sha256(source.read_bytes()).hexdigest(),
            "alias_code": sha256(source.with_name("report_observatory.py").read_bytes()).hexdigest(),
            "taxonomy": sha256(taxonomy_bytes).hexdigest(),
            "parser": parser_version,
            "limits": [MAX_PAGES, MAX_BYTES, MAX_TEXT],
        }
        try:
            if not path.is_file():
                return
            with path.open("rb") as stream:
                raw = stream.read(self.MAX_CACHE_BYTES + 1)
            if len(raw) > self.MAX_CACHE_BYTES:
                raise ValueError("cache exceeds size limit")
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("identity") == self.identity:
                records = data.get("records")
                if isinstance(records, dict) and len(records) <= MAX_ARCHIVES:
                    self.previous = records
        except (OSError, ValueError, RecursionError):
            self.stats["read_error"] += 1

    def get(self, digest):
        pages = self.current.get(digest, self.previous.get(digest))
        if self.valid_pages(pages):
            self.stats["reused"] += 1
            self.current[digest] = pages
            return pages
        self.stats["parsed"] += 1
        return None

    def valid_pages(self, pages):
        if not isinstance(pages, list) or len(pages) > MAX_PAGES:
            return False
        for i, page in enumerate(pages, 1):
            if not isinstance(page, dict) or page.keys() != {"page", "has_text", "text_truncated", "concept_ids"}:
                return False
            if (type(page["page"]) is not int or page["page"] != i
                    or type(page["has_text"]) is not bool or type(page["text_truncated"]) is not bool):
                return False
            ids = page["concept_ids"]
            if (not isinstance(ids, list) or len(ids) > len(self.concepts)
                    or any(not isinstance(key, str) or key not in self.concepts for key in ids)
                    or ids != sorted(set(ids)) or (ids and not page["has_text"])):
                return False
        return True

    def save(self):
        # Keep only this build's working set; failed extractions are never reused.
        raw = json.dumps({"identity": self.identity, "records": self.current}, sort_keys=True).encode()
        if len(raw) > self.MAX_CACHE_BYTES:
            self.stats["write_error"] += 1
            return
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(raw)
            temporary.replace(self.path)
        except OSError:
            self.stats["write_error"] += 1
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def log(self):
        print(f"Archive cache: {self.stats['reused']} reused, {self.stats['parsed']} parse attempts; "
              f"{self.stats['read_error']} read errors, {self.stats['write_error']} write errors")

def allocate(rows):
    """Unique paths, then round-robin strata by archive year and organization."""
    grouped = defaultdict(set)
    for row in rows:
        path = (row.get("report") or {}).get("file")
        if path and PDF_PATH.fullmatch(path):
            parts = path.split("/")
            stratum = tuple(parts[:2]) if len(parts) == 3 else ("flat", "archive")
            grouped[stratum].add(path)
    queues = [deque(sorted(files)) for _, files in sorted(grouped.items())]
    while queues:
        for files in queues:
            yield files.popleft()
        queues = [files for files in queues if files]


def scan_pdf(path, root, aliases, cache=None):
    candidate = root / path
    base = {"path": path, "pages": []}
    try:
        if not candidate.resolve().is_relative_to(root.resolve()) or not candidate.is_file():
            return {**base, "status": "missing_or_unsafe_path"}
        if candidate.stat().st_size > MAX_BYTES:
            return {**base, "status": "size_limit"}
        with candidate.open("rb") as stream:
            contents = stream.read(MAX_BYTES + 1)
        if len(contents) > MAX_BYTES:
            return {**base, "status": "size_limit"}
        base["sha256"] = sha256(contents).hexdigest()
        cached = cache.get(base["sha256"]) if cache is not None else None
        if cached is not None:
            return {**base, "pages": cached, "status": "scanned" if any(p["has_text"] for p in cached) else "no_text"}
        reader = PdfReader(BytesIO(contents))
        if reader.is_encrypted:
            return {**base, "status": "encrypted"}
        for i in range(min(MAX_PAGES, len(reader.pages))):
            text = reader.pages[i].extract_text() or ""
            extracted = bool(text.strip())
            concepts = [key for key, _ in mention_candidates(text[:MAX_TEXT], aliases)] if extracted else []
            base["pages"].append({"page": i + 1, "has_text": extracted, "text_truncated": len(text) > MAX_TEXT,
                                  "concept_ids": concepts})
    except (PyPdfError, ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        return {**base, "pages": [], "status": "parse_error"}
    if cache is not None:
        cache.current[base["sha256"]] = base["pages"]
    return {**base, "status": "scanned" if any(p["has_text"] for p in base["pages"]) else "no_text"}


def graph(scans):
    support = defaultdict(list)
    node_support = defaultdict(set)
    seen = set()
    for entry in scans:
        if entry["status"] != "scanned" or entry["sha256"] in seen:
            continue
        fingerprint = entry["sha256"]
        seen.add(fingerprint)
        for p in entry["pages"]:
            ids = sorted(set(p["concept_ids"]))
            for key in ids:
                node_support[key].add(fingerprint)
            for key in combinations(ids, 2):
                support[key].append({"path": entry["path"], "document_sha256": fingerprint, "page": p["page"]})
    edges = [
        {"source": a, "target": b, "supporting_documents": len({v["document_sha256"] for v in evidence}),
         "supporting_pages": len(evidence), "mentions": evidence}
        for (a, b), evidence in support.items()
    ]
    return {
        "nodes": [{"id": k, "supporting_documents": len(v)} for k, v in
                  sorted(node_support.items(), key=lambda kv: (-len(kv[1]), kv[0]))],
        "edges": sorted(edges, key=lambda e: (-e["supporting_documents"], -e["supporting_pages"],
                                              e["source"], e["target"])),
        "unique_documents_with_text": len(seen),
    }


def build(rows, root, catalog_bytes, taxonomy_bytes, cache_path=None):
    concepts, aliases = validate_taxonomy(json.loads(taxonomy_bytes))
    paths = list(allocate(rows))
    cache = ArchiveCache(cache_path, taxonomy_bytes, concepts) if cache_path is not None else None
    scans = [scan_pdf(path, root, aliases, cache) for path in paths[:MAX_ARCHIVES]]
    if cache is not None:
        cache.save()
        cache.log()
    topology = graph(scans)
    seen = set()
    for row in scans:
        if row["status"] == "scanned":
            fingerprint = row["sha256"]
            if fingerprint in seen:
                row["status"] = "duplicate_bytes"
            seen.add(fingerprint)
    return {
        "version": 1, "method": "taxonomy aliases in the same sampled PDF page; not adoption",
        "catalog_sha256": sha256(catalog_bytes).hexdigest(), "taxonomy_sha256": sha256(taxonomy_bytes).hexdigest(),
        "limits": {"archives": MAX_ARCHIVES, "pages_per_archive": MAX_PAGES, "bytes_per_archive": MAX_BYTES,
                   "characters_per_page": MAX_TEXT},
        "selection": "Round-robin by archive year and organization; deterministic path order within groups.",
        "coverage": {"eligible_paths": len(paths), "attempted_paths": len(scans),
                     "status_counts": dict(sorted(Counter(s["status"] for s in scans).items())),
                     "outside_sample_paths": paths[MAX_ARCHIVES:],
                     "pages_with_text": sum(p["has_text"] for s in scans if s["status"] == "scanned" for p in s["pages"])},
        "archives": scans, "graph": topology,
        "concept_labels": {key: concepts[key]["label"] for key in sorted(concepts)},
    }


def graph_svg(topology, labels, limit=8):
    nodes = topology["nodes"][:limit]
    if not nodes:
        return "<p>No matching concepts found in this sample.</p>"
    count = len(nodes)
    pos = {node["id"]: (round(405 + 218 * cos(-pi / 2 + 2 * pi * i / count)),
                        round(213 + 144 * sin(-pi / 2 + 2 * pi * i / count)))
           for i, node in enumerate(nodes)}
    elements = [
        '<svg viewBox="0 0 810 425" role="img" aria-labelledby="graph-title" xmlns="http://www.w3.org/2000/svg">',
        '<title id="graph-title">Top sampled concepts; edges are same-page mentions</title>',
    ]
    for e in topology["edges"]:
        if e["source"] not in pos or e["target"] not in pos:
            continue
        x1, y1 = pos[e["source"]]
        x2, y2 = pos[e["target"]]
        width = min(6, 1 + e["supporting_documents"])
        elements.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                        f'stroke="var(--accent-steel)" stroke-opacity=".82" stroke-width="{width}"/>')
    for node in nodes:
        key = node["id"]
        x, y = pos[key]
        n = node["supporting_documents"]
        elements.append(f'<circle cx="{x}" cy="{y}" r="{min(28, 9+n)}" fill="var(--accent-cobalt-vivid)"/>')
        elements.append(f'<text x="{x}" y="{y+43}" text-anchor="middle" '
                        f'font-size="13" font-family="var(--font-mono)" fill="var(--ink-primary)">{escape(labels[key])}</text>')
    elements.append("</svg>")
    return "\n".join(elements)


def render(data):
    counts, graph_data, labels = data["coverage"], data["graph"], data["concept_labels"]
    state_rows = "".join(f'<tr><th scope="row">{escape(k.replace("_", " ").title())}</th><td>{v}</td></tr>'
                         for k, v in sorted({**counts["status_counts"], "outside_sample": len(counts["outside_sample_paths"])}.items()))
    rows = []
    for edge in graph_data["edges"][:16]:
        source, target = (escape(labels[edge[k]]) for k in ("source", "target"))
        hit = edge["mentions"][0]
        archive = f'{REPO}/blob/main/{quote(hit["path"])}'
        rows.append(f'<tr><th scope="row">{source} · {target}</th><td>{edge["supporting_documents"]}</td>'
                    f'<td>{edge["supporting_pages"]}</td><td><a href="{archive}">Archive, p. {hit["page"]}</a></td></tr>')
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Concept Star-Map · Technical Observatory</title><link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css">
<style>{STYLES}</style>
{assets('star.js', charts=True)}
<body class="almanac-reading v22-reading">
{CATALOG_LINK}{navigation('landscape.html')}
<header><div class="kicker">Living Technical Almanac / Concept Star-Map</div><h1>Concept Star-Map</h1>
<p class="lead">Explore verified adoption and scoped concept co-occurrence on the Evidence Atlas star chart.</p></header>
<iframe class="snapshot-notice" title="Snapshot freshness" src="status.html"></iframe>
<main>
<section id="v22-star" aria-label="Concept Star-Map"></section>
<details class="v22-reference"><summary>Historical same-page archive analysis</summary>
<p>These are navigation signals, not claims of adoption, causality, or research novelty.</p>
<div class="summary"><div><b>{counts["eligible_paths"]}</b>Catalog PDF paths</div>
<div><b>{counts["attempted_paths"]}</b>Attempted paths</div>
<div><b>{graph_data["unique_documents_with_text"]}</b>Distinct PDFs with text</div>
<div><b>{counts["pages_with_text"]}</b>Pages with text</div></div>
<section><h2>01 / Co-occurrence preview</h2>
<figure class="almanac-plot">{graph_svg(graph_data, labels)}</figure>
<p class="plot-note">● DISTINCT PDFs · — SAME-PAGE CONNECTIONS</p>
<details class="plot-note"><summary>MORE INFO ⓘ</summary><p>Up to eight concepts ranked by distinct PDF support. Circle size shows document count;
edge width shows shared document count. Only the first {data["limits"]["pages_per_archive"]} pages per sampled archive are eligible.
{graph_data["unique_documents_with_text"]} distinct PDFs yielded text in this snapshot.</p>
<p><a class="source-chip" href="archive-cooccurrence.json">Graph data (JSON)</a><a class="source-chip" href="status.html">Snapshot status</a></p></details></section>
<section><h2>02 / Inspect a connection</h2><div class="scroll" tabindex="0"><table>
<caption>Top same-page concept pairs</caption><thead><tr><th scope="col">Pair</th><th scope="col">Distinct PDFs</th>
<th scope="col">Pages</th><th scope="col">Sample evidence location</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></section>
<section><h2>03 / Coverage and limits</h2><p class="muted">{escape(data["selection"])}
Missing or unsampled files are not negative observations. Local PDF paths only; this is not the full report catalog.</p>
<div class="scroll" tabindex="0"><table><thead><tr><th scope="col">Status</th><th scope="col">Paths</th></tr></thead>
<tbody>{state_rows}</tbody></table></div></section>
</details></main><footer>Catalog snapshot SHA-256: <code>{data["catalog_sha256"]}</code>{colophon()}</footer></body></html>
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("build", "check"))
    p.add_argument("--output-dir", type=Path, default=ROOT / "docs/observatory")
    args = p.parse_args()
    cache = os.environ.get("OBSERVATORY_ARCHIVE_CACHE") if args.command == "build" else None
    data = build(read_catalog(), ROOT, (ROOT / CATALOG).read_bytes(), TAXONOMY.read_bytes(),
                 cache_path=Path(cache) if cache else None)
    outputs = {"archive-cooccurrence.json": json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
               "landscape.html": render(data)}
    for name, content in outputs.items():
        p = args.output_dir / name
        if args.command == "build":
            put(p, content)
        elif not p.is_file() or p.read_text(encoding="utf-8") != content:
            raise ValueError(f"Stale graph output: {name}. Run make observatory-publish.")
    print(f"Archive sample: {data['coverage']['attempted_paths']}/{data['coverage']['eligible_paths']} paths; "
          f"{data['graph']['unique_documents_with_text']} unique PDFs with text; {len(data['graph']['edges'])} pairs")


if __name__ == "__main__":
    main()
