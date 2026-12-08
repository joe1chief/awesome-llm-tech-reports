"""Typed publisher observations and conservative guards for draft comparisons."""
from __future__ import annotations

from collections import Counter, defaultdict
from html import escape
import math
import re

from report_observatory import need, nonempty, shape, unique

# Normalize dimensions, not experimental protocols.
METRICS = {
    "ttft": ("measurement", "s", {"s": 1, "min": 60}),
    "tpot": ("measurement analytical_estimate", "ms", {"ms": 1}),
    "per_gpu_throughput_ratio": ("reported_upper_ratio", "times", {"times": 1}),
    "task_success": ("measurement", "percent", {"percent": 1}),
    "comparison_sample_size": ("sample_size", "count", {"count": 1}),
}
POSITIVE_INT = {"tp", "batch", "input_tokens", "output_tokens", "output_token_cap", "repeat_count"}
TEXT_CONDITION = {"model", "gpu", "engine", "benchmark", "protocol", "task_revision", "harness", "thinking",
                  "effort", "reference_model", "attempt_policy", "score_source", "input_length_label", "output_length_label"}
CORE_MATCH = ("model", "gpu", "tp", "batch", "input_length_label", "protocol")
PROTOCOL_FIELDS = {"benchmark", "task_revision", "protocol", "harness", "thinking", "effort", "output_token_cap",
                   "attempt_policy", "score_source", "reference_model", "repeat_count", "engine"}
KIND_LABEL = {
    "measurement": "Reported measurement", "analytical_estimate": "Analytical estimate",
    "reported_upper_ratio": "Reported upper ratio", "sample_size": "Sample size (not a score)",
}


def validate_conditions(x):
    need(isinstance(x, dict) and set(x) <= POSITIVE_INT | TEXT_CONDITION, "Unknown condition field")
    for k, v in x.items():
        if v is not None:
            need((type(v) is int and v > 0) if k in POSITIVE_INT else nonempty(v), f"Invalid condition: {k}")
    return x


def compare(left, right):
    """Only allow a labeled, in-report TTFT configuration contrast in this pilot."""
    a, b = left["conditions"], right["conditions"]
    reasons = []
    if left["metric"] != right["metric"]:
        reasons.append("Different metric")
    if left["kind"] != right["kind"]:
        reasons.append("Different result type")
    if left["case_id"] != right["case_id"] or left["source_sha256"] != right["source_sha256"]:
        reasons.append("Different experiment or source")
    for k in sorted(PROTOCOL_FIELDS):
        if a.get(k) != b.get(k):
            reasons.append(f"Different {k.replace('_', ' ')}")
    if not reasons:
        if left["metric"] != "ttft" or left["kind"] != "measurement":
            reasons.append("Matched protocol not established")
        else:
            for k in CORE_MATCH:
                if a.get(k) is None or b.get(k) is None:
                    reasons.append(f"Missing {k.replace('_', ' ')}")
                elif a[k] != b[k]:
                    reasons.append(f"Different {k.replace('_', ' ')}")
            if {left["arm"], right["arm"]} != {"full_attention", "optimized_stack"}:
                reasons.append("Unreviewed treatment pair")
    return {"observations": [left["id"], right["id"]],
            "status": "blocked" if reasons else "within_report_contrast", "reasons": reasons}


def build(authored, cases, root, verify):
    shape(authored, "version case_conditions observations pairs", "experiment ledger")
    need(authored["version"] == 1 and set(authored["case_conditions"]) == set(cases), "Experiment case coverage")
    for conditions in authored["case_conditions"].values():
        validate_conditions(conditions)
    observations = {}
    anchors = defaultdict(list)
    for i, row in unique(authored["observations"], "id", "observations").items():
        shape(row, "id case_id metric kind value unit arm label locator conditions", i)
        need(row["metric"] in METRICS and row["case_id"] in cases and nonempty(row["arm"]) and nonempty(row["label"]),
             f"{i}: invalid experiment identity")
        kinds, unit, factors = METRICS[row["metric"]]
        val, raw_unit = row["value"], row["unit"]
        need(row["kind"] in kinds.split() and raw_unit in factors and type(val) in {int, float}
             and math.isfinite(val) and val > 0, f"{i}: invalid result or unit")
        need((unit != "percent" or val <= 100) and (unit != "count" or type(val) is int), f"{i}: invalid result range")
        loc = row["locator"]
        shape(loc, "page quote", i)
        need(type(loc["page"]) is int and loc["page"] > 0 and nonempty(loc["quote"])
             and len(loc["quote"].split()) <= 14, f"{i}: invalid numerical locator")
        need(re.search(rf"(?<![\d.]){re.escape(str(val))}(?![\d]|\.\d)", loc["quote"]) is not None,
             f"{i}: value missing from its cited excerpt")
        case = cases[row["case_id"]]
        anchors[row["case_id"]].append(loc)
        conditions = {**authored["case_conditions"][row["case_id"]], **validate_conditions(row["conditions"])}
        need(nonempty(conditions.get("model")), f"{i}: model is required")
        observations[i] = {**row, "conditions": conditions, "source": case["source"],
                           "source_sha256": case["source_sha256"],
                           "normalized": {"value": round(val * factors[raw_unit], 10), "unit": unit}}
    need(set(anchors) == set(cases), "Missing observations")
    for key, locators in anchors.items():
        verify(cases[key]["document"], locators, root)
    outcomes = []
    seen_pairs = set()
    for pair in authored["pairs"]:
        need(isinstance(pair, list) and len(pair) == 2 and pair[0] != pair[1] and all(p in observations for p in pair),
             "Unknown or repeated observation in pair")
        signature = tuple(sorted(pair))
        need(signature not in seen_pairs, "Duplicate requested pair")
        seen_pairs.add(signature)
        outcomes.append(compare(*(observations[p] for p in pair)))
    return {"version": 1, "observations": list(observations.values()), "comparisons": outcomes,
            "comparison_counts": dict(Counter(r["status"] for r in outcomes))}


def render(data):
    obs = {x["id"]: x for x in data["observations"]}
    rows = []
    for x in obs.values():
        value = f'{x["value"]} {x["unit"]}'
        rows.append(f'<tr><th scope="row"><a href="#{x["case_id"]}">{escape(x["conditions"]["model"])}</a>'
                    f'<br>{escape(x["label"])}</th><td>{escape(x["metric"].replace("_", " ").upper())}</td>'
                    f'<td>{escape(value)}</td><td>{KIND_LABEL[x["kind"]]}</td>'
                    f'<td><a href="{escape(x["source"], quote=True)}">Pinned PDF p. {x["locator"]["page"]}</a></td></tr>')
    decisions, charts = [], []
    for c in data["comparisons"]:
        left, right = (obs[i] for i in c["observations"])
        labels = " vs ".join(f'{o["conditions"]["model"]} ({o["label"]})' for o in (left, right))
        verdict = "; ".join(c["reasons"]) or "Within-report stack comparison only"
        decisions.append(f'<li><b>{escape(labels)}:</b> {escape(verdict)}</li>')
        if c["status"] == "within_report_contrast":
            vals = [o["normalized"]["value"] for o in (left, right)]
            bars = "".join(f'<li>{escape(o["label"])}: <b>{v:g} s</b> '
                           f'<meter min="0" max="{max(vals):g}" value="{v:g}" '
                           f'aria-label="{escape(o["label"], quote=True)} time to first token in seconds"></meter></li>'
                           for o, v in zip((left, right), vals))
            charts.append(f'<figure><figcaption>{escape(left["conditions"]["model"])} TTFT, same reported setup. '
                          f'Stack changes are bundled; lower is better.</figcaption><ul>{bars}</ul></figure>')
    return f"""<section id="experiment-ledger"><h2>Experiment ledger</h2>
<p>Source units remain in the table; JSON also includes normalized units and test conditions.
Unknown conditions stay null. An estimated bound or sample size is not a measured performance score.</p>
{"".join(charts)}<div class="scroll" tabindex="0"><table><thead><tr><th scope="col">Configuration</th>
<th scope="col">Metric</th><th scope="col">Reported value</th><th scope="col">Result type</th>
<th scope="col">Source</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<details><summary>Comparison decisions ({len(decisions)} candidate pairs)</summary><ul>{"".join(decisions)}</ul></details>
</section>"""
