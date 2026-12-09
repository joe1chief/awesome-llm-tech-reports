"""Build editorial topic briefs from locally checked, pinned source excerpts."""
from __future__ import annotations

import argparse
from hashlib import file_digest, sha256
from html import escape

from observatory_views import CATALOG_LINK, assets, navigation
import json
from pathlib import Path
from urllib.parse import quote

from pypdf import PdfReader

from report_design import colophon
from report_catalog import CATALOG, ROOT, put
from report_observatory import DATA, load, need, nonempty, normalized, shape, unique
from report_observatory_archive import REPO
from report_observatory_corpus import MAX_BYTES
from report_observatory_matrix import STYLES
import report_observatory_experiments as experiments
import report_observatory_research as research

TOPIC_IDS = {"inference-efficiency", "agent-evaluation"}


def verify_anchors(row, anchors, root):
    path = (root / row["archive_path"]).resolve()
    need(path.is_relative_to(root.resolve()) and path.is_file() and path.stat().st_size <= MAX_BYTES,
         f"{row['catalog_id']}: topic archive missing or unsafe")
    with path.open("rb") as stream:
        need(file_digest(stream, "sha256").hexdigest() == row["sha256"], "Topic source hash changed")
    pdf = PdfReader(path)
    pages = {}
    for a in anchors:
        n = a["page"]
        need(n <= len(pdf.pages), "Topic source page out of range")
        if n not in pages:
            pages[n] = normalized((pdf.pages[n - 1].extract_text() or "").replace("\u200b", ""))
        need(normalized(a["quote"]) in pages[n], f"{row['catalog_id']} p. {n}: topic source excerpt not found")


def build(authored, corpus, catalog_bytes, root=ROOT, verify=verify_anchors, ledger=None, questions=None):
    shape(authored, "version topics", "topic index")
    topics = unique(authored["topics"], "id", "topics")
    need(authored["version"] == 1 and set(topics) == TOPIC_IDS, "Invalid topic set")
    documents = {row["catalog_id"]: row for row in corpus["documents"]}
    seen = set()
    results = []
    experiment_cases = {}
    for topic in authored["topics"]:
        shape(topic, "id title question takeaways comparison_gate follow_up cases", "topic")
        need(all(nonempty(topic[k]) for k in ("title", "question", "comparison_gate", "follow_up")),
             "Topic missing comparison guidance")
        need(isinstance(topic["takeaways"], list) and topic["takeaways"] and all(map(nonempty, topic["takeaways"])),
             "Topic missing takeaways")
        cases = []
        need(len(topic["cases"]) >= 3, "Topic needs three checked cases")
        for item in unique(topic["cases"], "id", "topic cases").values():
            shape(item, "id catalog_id label metric conditions result boundary anchors", "topic evidence")
            need(item["id"] not in seen and item["catalog_id"] in documents, "Duplicate case or unknown core source")
            seen.add(item["id"])
            row = documents[item["catalog_id"]]
            need(all(nonempty(item[k]) for k in ("label", "metric", "conditions", "result", "boundary")),
                 "A result must state its metric, conditions and comparison boundary")
            anchors = item["anchors"]
            need(isinstance(anchors, list) and 2 <= len(anchors) <= 4, "Case needs two to four source locators")
            for a in anchors:
                shape(a, "page quote", "topic source anchor")
                need(type(a["page"]) is int and a["page"] > 0 and nonempty(a["quote"]) and len(a["quote"].split()) <= 14,
                     "Invalid topic quote locator")
            verify(row, anchors, root)
            case = {**item, "source_sha256": row["sha256"],
                    "source": f'{REPO}/blob/{corpus["archive_commit"]}/{quote(row["archive_path"])}'}
            cases.append(case)
            experiment_cases[item["id"]] = {**case, "document": row}
        results.append({**topic, "cases": cases})
    return {"version": 1,
            **({"experiments": experiments.build(ledger, experiment_cases, root, verify)} if ledger is not None else {}),
            **({"research_register": research.build(questions, results)} if questions is not None else {}),
            "catalog_sha256": sha256(catalog_bytes).hexdigest(), "topics": results,
            "comparison_policy": "No cross-report ranking. These are scoped publisher results, not independent replication."}


def render(data):
    sections = []
    for topic in data["topics"]:
        list_items = "".join(f"<li>{escape(x)}</li>" for x in topic["takeaways"])
        rows = []
        for c in topic["cases"]:
            anchors = "".join(f'<li>p. {a["page"]} · <q>{escape(a["quote"])}</q></li>' for a in c["anchors"])
            rows.append(f'<article id="{c["id"]}"><h3>{escape(c["label"])}</h3>'
                        f'<p><b>{escape(c["metric"])}:</b> {escape(c["result"])}</p>'
                        f'<p><b>Conditions:</b> {escape(c["conditions"])}</p>'
                        f'<p><b>Comparison limit:</b> {escape(c["boundary"])}</p>'
                        f'<details><summary>Check the source</summary><ul>{anchors}</ul>'
                        f'<a href="{escape(c["source"], quote=True)}">Pinned source PDF</a></details></article>')
        sections.append(f'<section id="{topic["id"]}"><h2>{escape(topic["title"])}</h2>'
                        f'<p>{escape(topic["question"])}</p><ul>{list_items}</ul>{"".join(rows)}'
                        f'<p><b>For a fair comparison:</b> {escape(topic["comparison_gate"])}</p>'
                        f'<p><b>Next experiment:</b> {escape(topic["follow_up"])}</p></section>')
    ledger_html = experiments.render(data["experiments"]) if "experiments" in data else ""
    research_html = research.render(data["research_register"], data["topics"]) if "research_register" in data else ""
    nav = " · ".join(f'<a href="#{t["id"]}">{escape(t["title"])}</a>' for t in data["topics"])
    if ledger_html:
        nav += ' · <a href="#experiment-ledger">Experiment ledger</a>'
    if research_html:
        nav += ' · <a href="#research-register">Research questions</a>'
    return f"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Technical briefs · Technical Observatory</title><link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css">
<style>{STYLES} article {{border-top:1px solid var(--line); padding:.75rem 0;}} summary {{cursor:pointer;}}</style>
{assets('technical-briefs.js', charts=True)}
<body class="almanac-reading v22-reading atlas">
{CATALOG_LINK}{navigation('topics.html')}
<header><div class="kicker">Technical Observatory / topic briefs</div><h1>Technical Briefs</h1>
<p class="lead">Read the metric with its test conditions, not as a standalone number.</p></header>
<iframe class="snapshot-notice" title="Snapshot freshness" src="status.html"></iframe>
<main><div id="observatory-briefs"></div><details class="v22-reference"><summary>Historical articles and experiment ledger</summary><p>{escape(data["comparison_policy"])}</p><p>{nav}</p>{"".join(sections)}{ledger_html}{research_html}<p><a href="topics.json">Download historical briefs (JSON)</a></p></details></main><footer>{colophon()}</footer></body></html>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("build",))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "docs/observatory")
    args = parser.parse_args()
    data = build(load(DATA / "topics.json"), load(DATA / "corpus.json"), (ROOT / CATALOG).read_bytes(),
                 ledger=load(DATA / "experiments.json"), questions=load(DATA / "research-questions.json"))
    put(args.output_dir / "topics.json", json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n")
    put(args.output_dir / "topics.html", render(data))
    print(f"Technical briefs: {len(data['topics'])} topics, {sum(len(t['cases']) for t in data['topics'])} cases")


if __name__ == "__main__":
    main()
