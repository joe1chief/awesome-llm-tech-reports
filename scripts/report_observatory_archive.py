"""Build a bounded, reproducible page-level co-occurrence view from local archives."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from hashlib import sha256
from html import escape
from io import BytesIO
from itertools import combinations
import json
from pathlib import Path
from math import cos, pi, sin
from urllib.parse import quote

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from report_catalog import CATALOG, PDF_PATH, ROOT, put, read_catalog
from report_observatory import DATA, mention_candidates, validate_taxonomy
from report_observatory_matrix import STYLES

MAX_ARCHIVES = 120
MAX_PAGES = 3
MAX_BYTES = 16 * 1024 * 1024
MAX_TEXT = 18_000
TAXONOMY = DATA / "taxonomy.json"
REPO = "https://github.com/joe1chief/awesome-llm-tech-reports"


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


def scan_pdf(path, root, aliases):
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


def build(rows, root, catalog_bytes, taxonomy_bytes):
    concepts, aliases = validate_taxonomy(json.loads(taxonomy_bytes))
    paths = list(allocate(rows))
    scans = [scan_pdf(path, root, aliases) for path in paths[:MAX_ARCHIVES]]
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
                        f'stroke="#8d9cc6" stroke-opacity=".55" stroke-width="{width}"/>')
    for node in nodes:
        key = node["id"]
        x, y = pos[key]
        n = node["supporting_documents"]
        elements.append(f'<circle cx="{x}" cy="{y}" r="{min(28, 9+n)}" fill="#0b1973"/>')
        elements.append(f'<text x="{x}" y="{y+43}" text-anchor="middle" '
                        f'font-size="14" fill="#141413">{escape(labels[key])}</text>')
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
<title>Archive Landscape · Technical Observatory</title>
<style>{STYLES} svg {{ width:100%; height:auto; background:white; border:1px solid var(--line); }}</style>
<nav><a href="./">← Evidence matrix</a><a href="archive-cooccurrence.json">Download graph data (JSON)</a></nav>
<header><div class="kicker">Technical Observatory / sampled archive</div><h1>Concept landscape</h1>
<p class="lead">Two concepts are connected if their vocabulary appears on the same sampled PDF page.
These are navigation signals, not claims of adoption, causality, or research novelty.</p></header>
<iframe class="snapshot-notice" title="Snapshot freshness" src="status.html"></iframe>
<main>
<div class="summary"><div><b>{counts["eligible_paths"]}</b>Catalog PDF paths</div>
<div><b>{counts["attempted_paths"]}</b>Attempted paths</div>
<div><b>{graph_data["unique_documents_with_text"]}</b>Distinct PDFs with text</div>
<div><b>{counts["pages_with_text"]}</b>Pages with text</div></div>
<section><h2>01 / Co-occurrence preview</h2>
<p class="muted">Up to eight concepts ranked by distinct PDF support. Circle size shows document count;
edge width shows shared document count. Only the first {data["limits"]["pages_per_archive"]} pages per sampled archive are eligible.</p>
{graph_svg(graph_data, labels)}</section>
<section><h2>02 / Inspect a connection</h2><div class="scroll" tabindex="0"><table>
<caption>Top same-page concept pairs</caption><thead><tr><th scope="col">Pair</th><th scope="col">Distinct PDFs</th>
<th scope="col">Pages</th><th scope="col">Sample evidence location</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table></div></section>
<section><h2>03 / Coverage and limits</h2><p class="muted">{escape(data["selection"])}
Missing or unsampled files are not negative observations. Local PDF paths only; this is not the full report catalog.</p>
<div class="scroll" tabindex="0"><table><thead><tr><th scope="col">Status</th><th scope="col">Paths</th></tr></thead>
<tbody>{state_rows}</tbody></table></div></section>
</main><footer>Catalog snapshot SHA-256: <code>{data["catalog_sha256"]}</code></footer></html>
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("build", "check"))
    p.add_argument("--output-dir", type=Path, default=ROOT / "docs/observatory")
    args = p.parse_args()
    data = build(read_catalog(), ROOT, (ROOT / CATALOG).read_bytes(), TAXONOMY.read_bytes())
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
