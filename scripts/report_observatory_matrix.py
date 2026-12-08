"""Build deterministic Observatory Phase 2 disclosure and evidence views."""
from __future__ import annotations

import argparse
from collections import defaultdict
from html import escape
import json
from pathlib import Path

from report_design import colophon
from report_catalog import CATALOG, ROOT, https_url, put
from report_observatory import DATA, DOMAINS, build_audit, check_evidence, load, read_catalog
from report_observatory_llm import data_context, load_responses

UNKNOWN = "unknown"
LABELS = {
    "checked": "Source-checked",
    "mentioned": "Mention only",
    "candidate": "LLM draft",
    "uncertain": "Unresolved",
    UNKNOWN: "Unknown",
}


def evidence_state(row):
    if row["status"] in ("unknown", "conflicting", "external_estimate"):
        return "uncertain"
    if row["review_status"] == "unreviewed":
        return "candidate"
    return "mentioned" if row["relation"] == "mentions" else "checked"


def choose_state(states):
    return next((state for state in ("uncertain", "checked", "mentioned", "candidate") if state in states), UNKNOWN)


def matrix(rows, concepts, docs, facts, candidates, catalog_bytes):
    releases = {row["id"]: row for row in rows}
    cells = defaultdict(lambda: {"states": set(), "fact_ids": set(), "candidate_ids": set()})
    for fact in facts:
        key = (docs[fact["document_id"]]["catalog_id"], fact["concept_id"])
        cell = cells[key]
        cell["states"].add(evidence_state(fact))
        cell["fact_ids"].add(fact["id"])
    for candidate in candidates:
        key = (candidate["catalog_id"], candidate["concept_id"])
        cell = cells[key]
        cell["states"].add("candidate")  # The model's proposed relation is never consumed.
        cell["candidate_ids"].add(candidate["id"])
    records = []
    domain_states = defaultdict(set)
    for (release_id, concept_id), cell in sorted(cells.items()):
        if release_id not in releases or concept_id not in concepts:
            raise ValueError("Matrix input contains an unknown release or concept")
        state = choose_state(cell["states"])
        records.append({"release_id": release_id, "concept_id": concept_id, "status": state,
                        "fact_ids": sorted(cell["fact_ids"]), "candidate_ids": sorted(cell["candidate_ids"])})
        for domain in concepts[concept_id]["domains"]:
            domain_states[(domain, state)].add(release_id)
    domain_counts = {}
    for domain in DOMAINS:
        groups = {k: domain_states[(domain, k)] for k in LABELS if k != UNKNOWN}
        seen = set().union(*groups.values())
        domain_counts[domain] = {**{k: len(ids) for k, ids in groups.items()}, "unknown": len(rows) - len(seen)}
    audit = build_audit(rows, catalog_bytes)
    sample_ids = sorted({x["release_id"] for x in records}, key=lambda key: (releases[key]["model"].casefold(), key))
    return {
        "version": 1, "audit": audit, "domain_release_counts": domain_counts,
        "domain_count_scope": "Distinct catalog releases per state and domain; states may overlap across concepts.",
        "matrix_scope": "Best available evidence for at least one documented scope, not all variants in a release.",
        "unknown": "No evidence currently recorded; not equivalent to non-adoption.",
        "counts": {"source_checked_facts": sum(evidence_state(f) == "checked" for f in facts),
                   "unreviewed_llm_candidates": len(candidates), "sampled_releases": len(sample_ids)},
        "sample_releases": [{"id": key, "model": releases[key]["model"]} for key in sample_ids],
        "concepts": [dict(concepts[key]) for key in sorted(concepts)],
        "cells": records, "documents": [docs[key] for key in sorted(docs)],
        "facts": sorted(facts, key=lambda fact: fact["id"]),
        "unreviewed_candidates": [
            {key: value for key, value in item.items() if key != "proposed_relation"}
            for item in sorted(candidates, key=lambda candidate: candidate["id"])
        ],
    }


STYLES = """
:root { color-scheme:light; --paper:var(--bg-page); --ink:var(--ink-primary); --navy:var(--accent-cobalt); --line:var(--border-hairline);
        --muted:var(--ink-secondary); --tint:var(--bg-plate); color:var(--ink); background:var(--paper); }
* { box-sizing:border-box; }
body { margin:auto; max-width:var(--measure-grid); padding:30px clamp(14px,4vw,44px) 60px; font:16px/1.55 var(--font-sans); }
nav { display:flex; flex-wrap:wrap; justify-content:space-between; gap:.8rem; }
a { color:var(--navy); text-underline-offset:3px; }
header { border-block:1px solid var(--line); margin:25px 0 18px; padding:26px 0; }
h1,h2 { font-family:var(--font-serif); font-weight:normal; line-height:1.12; }
h1 { font-size:clamp(2.4rem,7vw,5rem); margin:.14em 0; }
h2 { font-size:clamp(1.7rem,4vw,2.4rem); margin-bottom:.4em; }
.kicker { text-transform:uppercase; font: .78rem var(--font-mono); color:var(--navy); letter-spacing:.06em; }
.lead { max-width:var(--measure-prose); color:var(--muted); }
.summary { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:1px;
           background:var(--line); border:1px solid var(--line); }
.snapshot-notice { display:block; width:100%; height:92px; border:0; margin:0 0 16px; }
.summary div { background:var(--bg-surface); padding:12px 16px; }
.summary b { display:block; font-size:2rem; line-height:1.2; color:var(--navy); }
section { margin-top:32px; }
@media (max-width:550px) { .summary { grid-template-columns:repeat(2,minmax(0,1fr)); } }
.scroll { overflow-x:auto; border:1px solid var(--line); }
table { border-collapse:collapse; background:var(--bg-surface); width:100%; font-size:.88rem; }
th,td { padding:.65rem .75rem; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }
th { background:var(--bg-subtle); }
tbody th { min-width:145px; background:transparent; }
caption { text-align:left; padding:.6rem .75rem; font-weight:600; }
.checked { color:var(--accent-cobalt); background:var(--bg-plate); }
.candidate { color:var(--accent-plum); background:var(--bg-plate-plum); }
.mentioned,.uncertain { background:var(--bg-subtle); color:var(--status-muted-ink); }
.unknown { color:var(--muted); }
small,.muted { color:var(--muted); }
details { border-bottom:1px solid var(--line); padding:.6em .05em; }
summary { cursor:pointer; font-weight:600; }
blockquote { margin:8px 0; padding-left:12px; border-left:2px solid var(--line); }
code { overflow-wrap:anywhere; }
footer { border-top:1px solid var(--line); margin-top:30px; padding-top:12px; }
"""


def render(snapshot):
    audit, counts = snapshot["audit"], snapshot["counts"]
    totals = audit["all"]
    metrics = [("Catalog releases", totals["releases"]), ("With document", totals["with_document"]),
               ("With parameter count", totals["with_total_parameters"]), ("Sampled releases", counts["sampled_releases"])]
    summary = "".join(f"<div><b>{count}</b>{label}</div>" for label, count in metrics)
    status_order = ("checked", "mentioned", "candidate", "uncertain", UNKNOWN)
    domain_header = "".join(f"<th scope='col'>{LABELS[key]}</th>" for key in status_order)
    domain_rows = []
    for d in DOMAINS:
        values = snapshot["domain_release_counts"][d]
        domain_rows.append(f"<tr><th scope='row'>{d.title()}</th>"
                           + "".join(f"<td class='{key}'>{values[key]}</td>" for key in status_order) + "</tr>")
    years = []
    for year, row in audit["by_release_year"].items():
        years.append(f"<tr><th scope='row'>{year}</th><td>{row['releases']}</td><td>{row['with_document']}</td>"
                     f"<td>{row['without_document']}</td><td>{row['with_total_parameters']}</td></tr>")
    samples = snapshot["sample_releases"]
    table_header = "".join(f"<th scope='col'>{escape(r['model'])}</th>" for r in samples)
    cell_index = {(c["release_id"], c["concept_id"]): c for c in snapshot["cells"]}
    table_rows = []
    checked_ids = {fact["id"] for fact in snapshot["facts"] if evidence_state(fact) == "checked"}
    used = {c["concept_id"] for c in snapshot["cells"]}
    for concept in snapshot["concepts"]:
        if concept["id"] not in used:
            continue
        cells = []
        for release in samples:
            cell = cell_index.get((release["id"], concept["id"]))
            state = cell["status"] if cell else UNKNOWN
            label = LABELS[state]
            if cell and state == "checked":
                target = next(fact_id for fact_id in cell["fact_ids"] if fact_id in checked_ids)
                label = f'<a href="#{escape(target, quote=True)}">{label}</a>'
            cells.append(f"<td class='{state}'>{label}</td>")
        table_rows.append(f'<tr><th scope="row">{escape(concept["label"])}<br><small>'
                          f'{escape(", ".join(concept["domains"]))}</small></th>{"".join(cells)}</tr>')
    docs = {doc["id"]: doc for doc in snapshot["documents"]}
    evidence = []
    for fact in snapshot["facts"]:
        if evidence_state(fact) != "checked":
            continue
        doc, ev, scope = docs[fact["document_id"]], fact["evidence"], fact["scope"]
        if not https_url(doc["source_url"]):
            raise ValueError("Invalid publisher URL for evidence view")
        evidence.append(f'<details id="{escape(fact["id"], quote=True)}"><summary>{escape(scope["variant"])}: '
                        f'{escape(fact["claim"])}</summary><blockquote>{escape(ev["quote"])}</blockquote>'
                        f'<p><a href="{escape(doc["source_url"], quote=True)}">Publisher source</a> · '
                        f'Archived PDF p. {ev["page"]} · {escape(ev["section"])}. {escape(scope["conditions"])}</p></details>')
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Technical Observatory · Evidence and Disclosure</title><link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css"><style>{STYLES}</style>
<body class="almanac-reading">
<nav aria-label="Primary"><a class="almanac-mastlink" href="../">← Technical reports catalog</a><a href="landscape.html">Concept landscape</a><a href="corpus.html">Core reading corpus</a><a href="topics.html">Technical briefs</a><a href="matrix.json">Download data (JSON)</a></nav>
<header><div class="kicker">Field notes / evidence pilot</div><h1>Technical Observatory</h1>
<p class="lead">What is documented, what is only mentioned, and what is still unknown across data, algorithms,
infrastructure, and evaluation.</p></header>
<iframe class="snapshot-notice" title="Snapshot freshness" src="status.html"></iframe>
<div class="summary">{summary}</div>
<main>
<section><h2>01 / Catalog disclosure</h2><p class="muted">Release rows, not unique model families.
A missing field is not evidence that a publisher never disclosed it.</p>
<div class="scroll" tabindex="0"><table><caption>Catalog metadata by release year</caption><thead><tr>
<th scope="col">Year</th><th scope="col">Releases</th><th scope="col">With document</th>
<th scope="col">Missing document</th><th scope="col">Parameter count recorded</th>
</tr></thead><tbody>{"".join(years)}</tbody></table></div></section>
<section><h2>02 / Evidence by domain</h2><p class="muted">Counts use the full catalog. A release may appear in more
than one column when different concepts have different evidence. The sample is not representative and these are not adoption rates.</p>
<div class="scroll" tabindex="0"><table><caption>Distinct releases per domain and evidence state</caption>
<thead><tr><th scope="col">Domain</th>{domain_header}</tr></thead><tbody>{"".join(domain_rows)}</tbody></table></div></section>
<section><h2>03 / Pilot concept matrix</h2><p class="muted">Cells refer to at least one scoped record, not all variants.
An LLM draft is a page-checked candidate awaiting semantic review. Unknown does not mean not used.</p>
<div class="scroll" tabindex="0"><table><caption>Concept evidence in {counts["sampled_releases"]} sampled releases</caption>
<thead><tr><th scope="col">Concept</th>{table_header}</tr></thead><tbody>{"".join(table_rows)}</tbody></table></div></section>
<section><h2>04 / Source-checked records</h2><p class="muted">{counts["source_checked_facts"]} source-checked facts;
{counts["unreviewed_llm_candidates"]} model drafts are excluded from this section. Publisher statements are not independent replications.</p>
{"".join(evidence)}</section>
</main><footer>Catalog snapshot SHA-256: <code>{audit["catalog_sha256"]}</code>{colophon()}</footer>
</body></html>
"""


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("build", "check"))
    p.add_argument("--output-dir", type=Path, default=ROOT / "docs/observatory")
    args = p.parse_args()
    samples, by_id, concepts = data_context()
    rows = read_catalog()
    bundle = load(DATA / "evidence.json")
    docs = check_evidence(bundle, rows, concepts, verify_quotes=True)
    candidates = load_responses(load(DATA / "llm-pilot.json"), samples, by_id, concepts)
    snapshot = matrix(rows, concepts, docs, bundle["facts"], candidates, (ROOT / CATALOG).read_bytes())
    contents = {"index.html": render(snapshot),
                "matrix.json": json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n"}
    for name, text in contents.items():
        f = args.output_dir / name
        if args.command == "build":
            put(f, text)
        elif not f.is_file() or f.read_text(encoding="utf-8") != text:
            raise ValueError(f"Stale Observatory output: {name}; run make observatory-build")


if __name__ == "__main__":
    main()
