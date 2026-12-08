"""Research proposals, kept separate from observational data and forecasts."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
from html import escape
import json
from urllib.parse import urlparse

from report_observatory import day, need, nonempty, shape, unique

POLICY = {
    "state": "draft_not_run",
    "before_execution": "Freeze input hashes, test units and sample size, precise thresholds, analysis and stop rules before seeing test outcomes.",
    "decision": "Use paired uncertainty intervals at the registered unit. Support only when gain and guardrails clear all declared thresholds. A precise failure of a threshold is not supported; otherwise mark inconclusive.",
    "novelty": "Checked against selected primary sources; not a systematic novelty or patent search.",
    "forecast": "Not a forecast, backtest, or result. Do not join these rows into observed claims or graph edges.",
}
PROTOCOL_KEYS = "control treatment fixed primary_metric guardrail success_criterion not_supported_if paired_units"


def ids(value, known, label):
    need(isinstance(value, list) and value and all(isinstance(x, str) and x in known for x in value)
         and len(value) == len(set(value)), label)


def build(authored, topics):
    shape(authored, "version reviewed_on sources questions", "research register")
    need(authored["version"] == 1, "Research schema version")
    reviewed = day(authored["reviewed_on"])
    sources = unique(authored["sources"], "id", "primary sources")
    for page in sources.values():
        shape(page, "id title url known_result", "primary source")
        url = urlparse(page["url"])
        need(url.scheme == "https" and url.hostname and not url.username and not url.password and not url.query
             and nonempty(page["title"]) and nonempty(page["known_result"]), "Invalid primary source metadata")
    cases = {case["id"]: topic["id"] for topic in topics for case in topic["cases"]}
    topic_ids = {topic["id"] for topic in topics}
    questions = unique(authored["questions"], "id", "research questions")
    used, coverage = set(), Counter()
    for key, row in questions.items():
        shape(row, "id topic question status evidence_cases related_work remaining_question hypothesis protocol", key)
        need(row["status"] == "proposal" and row["topic"] in topic_ids, "Research rows must remain proposals")
        ids(row["evidence_cases"], cases, "Unknown or duplicate source case")
        need(all(cases[k] == row["topic"] for k in row["evidence_cases"]), "Evidence case outside topic")
        ids(row["related_work"], sources, "Missing or unknown related work")
        need(all(nonempty(row[k]) for k in ("question", "remaining_question", "hypothesis")), "Missing research question")
        p = row["protocol"]
        shape(p, PROTOCOL_KEYS, "experimental protocol")
        need(all(map(nonempty, p.values())) and p["control"] != p["treatment"], "A distinct control and falsification rule are required")
        coverage[row["topic"]] += 1
        used.update(row["related_work"])
    need(len(questions) >= 10 and set(coverage) == topic_ids and min(coverage.values()) >= 3, "Unbalanced research coverage")
    need(used == set(sources), "Unused primary source")
    payload = json.dumps(authored, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return {**authored, "reviewed_on": reviewed.isoformat(), "register_sha256": sha256(payload).hexdigest(),
            "counts": {"proposals": len(questions), "by_topic": dict(coverage), "primary_sources": len(used)}, "policy": POLICY}


def render(data, topics):
    sources = {page["id"]: page for page in data["sources"]}
    lookup = {t["id"]: t for t in topics}
    groups = []
    for topic, t in lookup.items():
        cases = {c["id"]: c for c in t["cases"]}
        entries = []
        for n, row in enumerate((r for r in data["questions"] if r["topic"] == topic), 1):
            refs = "".join(f'<li><a href="{escape(sources[k]["url"], quote=True)}">{escape(sources[k]["title"])}</a>: '
                           f'{escape(sources[k]["known_result"])}</li>' for k in row["related_work"])
            evidence = " · ".join(f'<a href="#{k}">{escape(cases[k]["label"])}</a>' for k in row["evidence_cases"])
            p = row["protocol"]
            dt = [
                ("Control", p["control"]), ("Treatment", p["treatment"]), ("Hold fixed", p["fixed"]),
                ("Primary metric", p["primary_metric"]), ("Guardrail", p["guardrail"]),
                ("Support criterion", p["success_criterion"]), ("Not supported if", p["not_supported_if"]),
                ("Pairing and resampling unit", p["paired_units"]),
            ]
            protocol = "".join(f'<dt><b>{label}</b></dt><dd>{escape(body)}</dd>' for label, body in dt)
            entries.append(f'<details id="rq-{row["id"]}"><summary>{n:02d} · {escape(row["question"])}</summary>'
                           f'<p><b>Hypothesis:</b> {escape(row["hypothesis"])}</p><p>Observed evidence: {evidence}</p>'
                           f'<p><b>Related work:</b></p><ul>{refs}</ul><p><b>What remains:</b> '
                           f'{escape(row["remaining_question"])}</p><dl>{protocol}</dl></details>')
        groups.append(f'<h3>{escape(t["title"])}</h3>{"".join(entries)}')
    c, policy = data["counts"], data["policy"]
    return f"""<section id="research-register"><h2>Research question register</h2>
<p>{c["proposals"]} untested proposals · {c["primary_sources"]} primary references checked · {data["reviewed_on"]}.</p>
<p>{escape(policy["novelty"])} {escape(policy["forecast"])}</p>
<p><b>Before execution:</b> {escape(policy["before_execution"])}</p>
<details><summary>How to decide the outcome</summary><p>{escape(policy["decision"])}</p></details>
{"".join(groups)}</section>"""
