"""Validate and publish a stratified, frozen archive screening register."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import file_digest, sha256
from html import escape

from observatory_views import CATALOG_LINK, assets, navigation
import json
import re
from urllib.parse import quote

from pypdf import PdfReader

from report_design import colophon
from report_catalog import CATALOG, PDF_PATH, ROOT, https_url, put
from report_observatory import DATA, DOMAINS, day, load, need, nonempty, normalized, shape
from report_observatory_archive import REPO
from report_observatory_matrix import STYLES
import report_observatory_time as history

KINDS = {"technical report", "model card", "system card", "publisher snapshot"}
DIGEST = re.compile(r"[a-f0-9]{64}")
MAX_BYTES = 64 * 1024 * 1024


def verify_locator(row, root):
    path = (root / row["archive_path"]).resolve()
    need(path.is_relative_to(root.resolve()) and path.is_file() and path.stat().st_size <= MAX_BYTES,
         f"{row['catalog_id']}: archive missing, unsafe or too large")
    with path.open("rb") as f:
        need(file_digest(f, "sha256").hexdigest() == row["sha256"], f"{row['catalog_id']}: archive hash changed")
    reader = PdfReader(path)
    page = row["anchor"]["page"]
    need(page <= len(reader.pages), f"{row['catalog_id']}: invalid screening page")
    text = reader.pages[page - 1].extract_text() or ""
    need(normalized(row["anchor"]["quote"]) in normalized(text), f"{row['catalog_id']}: screening title not found")


def build(corpus, evidence, catalog_bytes, root=ROOT, verify=verify_locator, receipts=None):
    shape(corpus, "version sample_id screened_on archive_commit documents", "corpus")
    checked = day(corpus["screened_on"])
    need(corpus["version"] == 1 and re.fullmatch(r"core-[0-9-]+v[0-9]+", corpus["sample_id"])
         and re.fullmatch(r"[a-f0-9]{40}", corpus["archive_commit"]), "corpus: invalid freeze metadata")
    rows = corpus["documents"]
    need(isinstance(rows, list) and 40 <= len(rows) <= 60, "corpus: expected 40 to 60 documents")
    seen_ids, seen_hashes, seen_paths = set(), set(), set()
    strata, kinds = Counter(), Counter()
    for row in rows:
        shape(row, "catalog_id model publisher catalog_release_date source_url archive_path sha256 kind stratum rationale anchor",
              "screened document")
        key, p, digest = row["catalog_id"], row["archive_path"], row["sha256"]
        need(all(nonempty(row[k]) for k in ("catalog_id", "model", "publisher", "rationale")), "corpus: missing label")
        need(key not in seen_ids and digest not in seen_hashes and p not in seen_paths, f"{key}: duplicate source")
        need(PDF_PATH.fullmatch(p) and DIGEST.fullmatch(digest) and https_url(row["source_url"]),
             f"{key}: invalid archive or source")
        need(row["stratum"] in DOMAINS and row["kind"] in KINDS, f"{key}: invalid source category")
        released = row["catalog_release_date"]
        need(re.fullmatch(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2})?", released)
             and day(released if len(released) == 10 else released + "-01") <= checked, f"{key}: invalid catalog date")
        anchor = row["anchor"]
        shape(anchor, "page quote", f"{key}: screening anchor")
        need(type(anchor["page"]) is int and 1 <= anchor["page"] <= 8 and nonempty(anchor["quote"])
             and 3 <= len(anchor["quote"]) <= 160, f"{key}: invalid screening anchor")
        verify(row, root)
        seen_ids.add(key)
        seen_hashes.add(digest)
        seen_paths.add(p)
        strata[row["stratum"]] += 1
        kinds[row["kind"]] += 1
    need(set(strata) == set(DOMAINS) and min(strata.values()) >= 10, "corpus: unbalanced primary strata")
    facts = defaultdict(list)
    by_document = {doc["id"]: (doc["catalog_id"], doc["sha256"]) for doc in evidence["documents"]}
    for item in evidence["facts"]:
        if item["review_status"] in {"source_checked", "human_reviewed"}:
            facts[by_document[item["document_id"]]].append(item["id"])
    matched = [{**row, "source_checked_fact_ids": sorted(facts[(row["catalog_id"], row["sha256"])])} for row in rows]
    time_data = {"historical_coverage": history.build(receipts, corpus, root)} if receipts is not None else {}
    return {**corpus, **time_data, "catalog_sha256": sha256(catalog_bytes).hexdigest(),
            "method": "Purposive screening by primary reading stratum; not a probability sample or dated acquisition ledger.",
            "counts": {"screened_documents": len(rows), "publishers": len({r["publisher"] for r in rows}),
                       "documents_with_checked_claims": sum(bool(r["source_checked_fact_ids"]) for r in matched),
                       "claims": sum(len(r["source_checked_fact_ids"]) for r in matched),
                       "by_stratum": dict(strata), "by_type": dict(kinds)},
            "documents": matched}


def render(bundle):
    counts = bundle["counts"]
    stats = [
        (counts["screened_documents"], "Screened documents"),
        (counts["publishers"], "Publisher labels"),
        (counts["documents_with_checked_claims"], "With checked claims"),
        (counts["claims"], "Source-checked records"),
    ]
    cards = "".join(f"<div><b>{n}</b>{label}</div>" for n, label in stats)
    sections = []
    for domain in DOMAINS:
        rows = []
        for row in bundle["documents"]:
            if row["stratum"] != domain:
                continue
            anchor = row["anchor"]
            archive = f'{REPO}/blob/{bundle["archive_commit"]}/{quote(row["archive_path"])}'
            fact_ids = row["source_checked_fact_ids"]
            links = " · ".join(f'<a href="index.html#{quote(key)}">Record {i}</a>' for i, key in enumerate(fact_ids, 1))
            rows.append(f'<tr><th scope="row">{escape(row["model"])}<br><small>{escape(row["publisher"])}</small></th>'
                        f'<td>{escape(row["kind"])} · {escape(row["catalog_release_date"])}</td>'
                        f'<td>{escape(row["rationale"])}</td>'
                        f'<td><a href="{archive}">Pinned PDF p. {anchor["page"]}</a>'
                        f'<br><small>{escape(anchor["quote"])}</small></td>'
                        f'<td>{links or "Claim review pending"}</td></tr>')
        sections.append(f'<section id="{domain}"><h2>{domain.title()} · {counts["by_stratum"][domain]}</h2>'
                        '<div class="scroll" tabindex="0"><table><thead><tr><th scope="col">Catalog entry</th>'
                        '<th scope="col">Document type / catalog date</th><th scope="col">Why sampled</th>'
                        '<th scope="col">Screening anchor</th><th scope="col">Claim review</th></tr></thead>'
                        f'<tbody>{"".join(rows)}</tbody></table></div></section>')
    timeline = history.render(bundle["historical_coverage"]) if "historical_coverage" in bundle else ""
    jumps = "".join(f'<a href="#{d}">{d.title()}</a>' for d in DOMAINS)
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Source Corpus · Technical Observatory</title><link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css">
<style>{STYLES}</style>
{assets('corpus.js', charts=False)}
<body class="almanac-reading v22-reading">{CATALOG_LINK}{navigation('corpus.html')}
<header><div class="kicker">Living Technical Almanac / Source Corpus</div><h1>Source Corpus</h1>
<p class="lead">Browse the document inventory tied to the Evidence Atlas, with original sources and the actual verified quote coverage.</p></header>
<iframe class="snapshot-notice" title="Snapshot freshness" src="status.html"></iframe>
<main><section id="v22-corpus" aria-label="Source Corpus"></section><details class="v22-reference"><summary>Historical reading collection</summary><div class="summary">{cards}</div><section><h2>How to read this sample</h2>
<p>Each document has one primary reading stratum, not an exclusive domain label. Publisher files are neither
independent replications nor representative of all models. Dates are catalog metadata, not archive public availability.
Use the pinned PDF to inspect the screening anchor and follow evidence records for individually checked claims.</p>
<nav aria-label="Corpus strata">{jumps}{"<a href='#historical-coverage'>Historical coverage</a>" if timeline else ""}</nav>
</section>{timeline}{"".join(sections)}<p><a href="corpus.json">Download historical corpus (JSON)</a></p></details></main><footer>{colophon()}</footer></body></html>
"""


def main():
    import argparse
    from pathlib import Path

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("build", "check"))
    p.add_argument("--output-dir", type=Path, default=ROOT / "docs/observatory")
    args = p.parse_args()
    bundle = build(load(DATA / "corpus.json"), load(DATA / "evidence.json"), (ROOT / CATALOG).read_bytes(),
                   receipts=load(DATA / "archive-receipts.json"))
    if args.command == "build":
        put(args.output_dir / "corpus.json", json.dumps(bundle, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
        put(args.output_dir / "corpus.html", render(bundle))
    print(f"Core corpus: {bundle['counts']}")


if __name__ == "__main__":
    main()
