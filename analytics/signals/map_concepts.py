"""Map public academic metadata without models and build explicitly time-scoped features."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import fmean, pstdev
import unicodedata

from analytics.extraction.taxonomy import ID, load_taxonomy, short_term
from analytics.normalization.institutions import FLAGSHIP, load_institutions

UTC = timezone.utc
ARXIV = re.compile(r"(?:[0-9]{4}\.[0-9]{4,5}|[a-z-]+(?:\.[A-Z]{2})?/[0-9]{7})", re.I)
CODE = re.compile(r"https?://(?:www\.)?(?:github\.com|huggingface\.co)/[^\s<>{}\[\])\"']+", re.I)
SEPARATORS = re.compile(r"[\s_\-\u2010-\u2015]+")
SHORT = {
    # Independent groups must all match inside one local window around the alias.
    "dsa": (r"\b(?:attention|attn)\b", r"\b(?:sparse|indexer|deepseek)\b"),
    "pd": (r"\bprefill\b", r"\b(?:decode|decoding)\b"),
    "p/d": (r"\bprefill\b", r"\b(?:decode|decoding)\b"),
    "fp4": (r"\b(?:quantiz\w*|floating point|tensor|e2m1)\b",),
    "fp8": (r"\b(?:quantiz\w*|floating point|precision|tensor|e4m3|e5m2)\b",),
    "moe": (r"\b(?:expert\w*|routing|router|mixture)\b",),
    "grpo": (r"\b(?:policy|reward\w*|rollout\w*|reinforcement)\b",),
    "rl": (r"\b(?:reinforcement|policy|reward\w*|rollout\w*|environment)\b",),
    "ppo": (r"\b(?:reward\w*|rollout\w*|reinforcement|policy)\b",),
    "dpo": (r"\b(?:preference\w*|chosen|rejected|alignment)\b",),
    "sft": (r"\b(?:supervised|fine tun\w*|alignment|post training)\b",),
    "qat": (r"\bquantiz\w*\b", r"\btrain\w*\b"),
    "awq": (r"\bquantiz\w*\b", r"\b(?:weight\w*|activation\w*)\b"),
    "swa": (r"\b(?:sliding|local|window\w*)\b", r"\battention\b"),
    "msa2": (r"\b(?:sparse|attention|shared kv|minimax)\b",),
    "mqa": (r"\b(?:attention|key value|kv)\b",),
    "gqa": (r"\b(?:attention|key value|kv)\b",),
    "mla": (r"\b(?:attention|latent|key value|deepseek)\b",),
    "rlvr": (r"\b(?:verif\w*|rollout\w*)\b", r"\b(?:reward\w*|reinforcement)\b"),
}
NEGATIVE = {
    "dsa": re.compile(
        r"\b(?:digital subtraction angiograph\w*|angiogram\w*|data structures (?:and|&) algorithms|"
        r"digital signature algorithm)\b"
    ),
    "pd": re.compile(r"\b(?:parkinson\w* disease|peritoneal dialysis|palladium)\b"),
    "rl": re.compile(r"\b(?:right left|return loss)\b"),
}


def normalized(text):
    return SEPARATORS.sub(" ", unicodedata.normalize("NFKC", text).casefold()).strip()


def _taxonomy(concepts):
    rows = concepts["concepts"] if isinstance(concepts, dict) else list(concepts)
    ids = [c["concept_id"] for c in rows]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate concept ID")
    return rows


class ConceptMapper:
    """Compiled, normalized matches; ambiguous short aliases are opt-in."""

    def __init__(self, concepts):
        self.patterns = []
        labels = defaultdict(set)
        options = {}
        extended = isinstance(concepts, dict) and concepts.get("schema_version") == "2.0"

        def phrase(term):
            return re.compile(rf"(?<!\w){re.escape(normalized(term))}(?!\w)")

        for c in _taxonomy(concepts):
            cid = c["concept_id"]
            config = c.get("disambiguation", {})
            ambiguous = {normalized(x) for x in config.get("ambiguous_terms", [])}
            options[cid] = (ambiguous,
                            tuple(phrase(x) for x in config.get("require_any_anchor", [])),
                            tuple(phrase(x) for x in config.get("exclude_anchors", [])))
            for alias in {c["canonical_name"], *c.get("aliases", []), *ambiguous}:
                key = normalized(alias)
                if key:
                    labels[key].add(cid)
        for key, ids in sorted(labels.items()):
            if len(ids) != 1:
                continue  # one shared label does not resolve either sense
            cid = next(iter(ids))
            terms, any_anchors, exclude = options[cid]
            if key in terms:
                # The term itself is never its own disambiguation anchor.
                anchors = tuple(rx for rx in any_anchors if rx.pattern != phrase(key).pattern)
                if anchors:
                    self.patterns.append((cid, key, phrase(key), (), anchors, exclude))
            elif not short_term(key):
                self.patterns.append((cid, key, phrase(key), (), (), ()))
            elif not extended and key in SHORT:
                self.patterns.append((cid, key, phrase(key), tuple(re.compile(g) for g in SHORT[key]),
                                      (), (NEGATIVE[key],) if key in NEGATIVE else ()))

    def match(self, title, abstract):
        result = set()
        for index, raw in enumerate((title, abstract, " ".join((title or "", abstract or "")))):
            text = normalized(raw or "")
            for cid, term, pattern, gates, any_anchors, exclude in self.patterns:
                if cid in result or (index == 2) != bool(gates or any_anchors) or term not in text:
                    continue
                for found in pattern.finditer(text):
                    context = text[max(0, found.start()-120):found.end()+120]
                    if (not any(g.search(context) for g in exclude) and all(g.search(context) for g in gates)
                            and (not any_anchors or any(g.search(context) for g in any_anchors))):
                        result.add(cid)
                        break
        return result


def match_concepts(concepts, title, abstract):
    return ConceptMapper(concepts).match(title, abstract)


def parse_day(value):
    if not isinstance(value, str):
        raise ValueError("Expected an ISO calendar date")
    day = date.fromisoformat(value)
    if day.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return day


def timestamp(value, *, date_allowed=False):
    if not isinstance(value, str):
        raise ValueError("Unknown timestamp")
    if len(value) == 10 and date_allowed:
        return datetime.combine(parse_day(value), time.max, UTC)
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Timestamp must include timezone")
    return dt.astimezone(UTC)


def _citation_window(row, cutoff, *, years=3):
    """Return annualized counts and the greatest complete source year read."""
    try:
        cutoff = timestamp(cutoff, date_allowed=True) if isinstance(cutoff, str) else cutoff
        if years < 1 or timestamp(row.get("observed_at")) > cutoff:
            return None
    except (TypeError, ValueError):
        return None
    counts = row.get("counts_by_year")
    if not isinstance(counts, list):
        return None
    buckets = {}
    for r in counts:
        if not isinstance(r, dict):
            return None
        y = r.get("year")
        if type(y) is not int or not cutoff.year-years <= y < cutoff.year:
            continue
        n = r.get("cited_by_count")
        if type(n) is not int or n < 0 or y in buckets:
            return None
        buckets[y] = n
    if not buckets:
        return None
    return sum(buckets.values()) / years, max(buckets)


def citation_velocity_pit(row, cutoff, *, years=3):
    """Annualized citations in completed years only; require metadata known by cutoff."""
    receipt = _citation_window(row, cutoff, years=years)
    return receipt[0] if receipt else None


def _month(day):
    return day.year * 12 + day.month - 1


def _month_start(i):
    return date(i // 12, i % 12 + 1, 1)


def _utc_end(i):
    return datetime.combine(_month_start(i + 1), time.min, UTC) - timedelta(microseconds=1)


def _arxiv_key(value):
    key = re.sub(r"v[1-9][0-9]*$", "", value or "")
    return key if ARXIV.fullmatch(key) else None


def _institution_ids(items):
    ids = set()
    for raw in items or ():
        if isinstance(raw, dict) and "openalex_ids" in raw:
            ids.update(_institution_ids(raw["openalex_ids"]))
            continue
        val = raw.get("id", raw.get("institution_id")) if isinstance(raw, dict) else raw
        if isinstance(val, str):
            code = val.rstrip("/").split("/")[-1].upper()
            if re.fullmatch(r"I[0-9]+", code):
                ids.add(code)
    return ids


def _affiliation_ids(meta, canonical_ids):
    values = meta.get("institution_ids")
    if not isinstance(values, list):
        values = _institution_ids(meta.get("institutions"))
    return {canonical_ids.get(code, code) for code in values
            if isinstance(code, str) and (ID.fullmatch(code) or re.fullmatch(r"I[0-9]+", code))}


def _known_id_links(visible_metadata):
    """Collapse old OpenAlex IDs only using mappings observed by this cutoff."""
    candidates = defaultdict(set)
    for meta in visible_metadata:
        for row in meta.get("institutions") or ():
            if not isinstance(row, dict):
                continue
            code, alias = row.get("id"), row.get("institution_id")
            if (isinstance(code, str) and re.fullmatch(r"I[0-9]+", code)
                    and isinstance(alias, str) and ID.fullmatch(alias)):
                candidates[code].add(alias)
    return {code: next(iter(values)) for code, values in candidates.items() if len(values) == 1}


def _code_link(row, paper):
    supplied = [u for u in row.get("code_links", ()) or () if isinstance(u, str)]
    return bool(CODE.search(paper.get("abstract") or "") or any(CODE.fullmatch(u) for u in supplied))


def _growth(counts, period):
    past = sum(counts[-2*period:-period])
    return (sum(counts[-period:]) - past) / past if past else None


def _normal_meta(rows):
    records = defaultdict(list)
    for row in rows.values() if isinstance(rows, dict) else rows:
        try:
            key, observed = _arxiv_key(row.get("arxiv_id")), timestamp(row.get("observed_at"))
        except (ValueError, TypeError):
            continue
        if key:
            records[key].append((observed, json.dumps(row, sort_keys=True), row))
    for values in records.values():
        values.sort(key=lambda v: (v[0], v[1]))
    return records


def _known(histories, cutoff):
    for key, history in histories.items():
        for observed, _, row in reversed(history):
            if observed <= cutoff:
                yield key, row
                break


def _echo_index(events):
    echoes = defaultdict(list)
    for e in events:
        if (e.get("stance") not in {"cited_only", "ablated_rejected"} or not e.get("evidence_ids")
                or e.get("verified_in_source") is not True or not e.get("concept_id")
                or not e.get("doc_id") or not e.get("release_unit_id")):
            continue
        try:
            observed = timestamp(e.get("observed_at"))
        except ValueError:
            continue
        echoes[e["concept_id"]].append((observed, e["doc_id"], e["release_unit_id"]))
    return echoes


def aggregate_features(concepts, papers, openalex=(), core_echoes=(), frontier_ids=(), *, as_of, since=None,
                       mode="pit", flagship_slugs=None, institution_registry_sha256=None):
    """Return concept/month features.

    `pit` limits each row to versions actually observed within its timestamp.
    `descriptive` projects papers in the current snapshot back to v1 months;
    that publication trend is not training input or a historical backtest.
    """
    if mode not in {"pit", "descriptive"}:
        raise ValueError("Expected pit or descriptive mode")
    as_of = timestamp(as_of, date_allowed=True)
    close = _month(as_of.date())
    start = _month(parse_day(since)) if since else close - 35
    if not 0 <= close - start <= 180:
        raise ValueError("Unsupported month window")
    mapper = ConceptMapper(concepts)
    concepts = _taxonomy(concepts)
    domains = {r["concept_id"]: set(r.get("domains", ())) for r in concepts}
    heads = _institution_ids(frontier_ids)
    paper_rows = []
    for p in papers:
        try:
            first = parse_day(p.get("published_v1_date"))
            update = timestamp(p.get("updated_at"), date_allowed=True)
            observed = timestamp(p.get("observed_at"))
            if not first <= update.date() or update > observed or observed > as_of:
                continue
        except (TypeError, ValueError):
            continue
        if not _arxiv_key(p.get("arxiv_id")):
            continue
        paper_rows.append({**p, "_month": _month(first), "_concepts": sorted(mapper.match(p.get("title"), p.get("abstract")))})
    histories, metadata = _normal_meta(paper_rows), _normal_meta(openalex)
    echo_index = _echo_index(core_echoes)
    def current_affiliation(meta):
        return institution_registry_sha256 is None or meta.get("institution_registry_sha256") == institution_registry_sha256

    rows = []
    for month in range(start, close + 1):
        cutoff = min(as_of, _utc_end(month))
        visible_at = as_of if mode == "descriptive" else cutoff
        by_concept = defaultdict(list)
        affiliation = dict(_known(metadata, visible_at))
        canonical_ids = _known_id_links(m for m in affiliation.values() if current_affiliation(m))
        canon_frontier = {canonical_ids.get(code, code) for code in heads}
        known_papers = 0
        latest_known_paper = None
        for key, paper in _known(histories, visible_at):
            if paper["_month"] > month:
                continue
            known_papers += 1
            seen = timestamp(paper["observed_at"])
            latest_known_paper = max(latest_known_paper or seen, seen)
            meta = affiliation.get(key, {})
            for cid in paper["_concepts"]:
                by_concept[cid].append((key, paper, meta))
        for cid in sorted(domains):
            group = by_concept[cid]
            counts = Counter(p["_month"] for _, p, _ in group)
            windows = [counts[k] for k in range(month - 12, month + 1)]
            complete_month = cutoff == _utc_end(month)
            trend = windows[-12:] if complete_month else windows[:-1]
            recent = [r for r in group if r[1]["_month"] >= month-5]
            supplied = [(m.get("institutions") or (),
                         _affiliation_ids(m if current_affiliation(m) else {"institutions": m.get("institutions")},
                                          canonical_ids)) for _, _, m in recent]
            known_aff = [(raw, ids) for raw, ids in supplied if ids]
            all_aff = set().union(*(ids for _, ids in known_aff))
            explicit_labels = any("frontier" in i for raw, _ in known_aff for i in raw if isinstance(i, dict))
            frontier_cohort = [ids for m in (row[2] for row in recent)
                               if current_affiliation(m) and (ids := _affiliation_ids(m, canonical_ids))]
            if flagship_slugs is None:
                frontier_papers = sum(bool(ids & canon_frontier) or any(isinstance(i, dict) and i.get("frontier") is True
                                                             for i in raw) for raw, ids in known_aff)
            else:
                frontier_papers = sum(bool(ids & (flagship_slugs | canon_frontier)) for ids in frontier_cohort)
            cites = [q for _, _, m in group if (q := _citation_window(m, cutoff)) is not None]
            bridge = sum(any(other != cid and (domains[other] & {"infrastructure", "data", "evaluation"})
                             for other in p["_concepts"]) for _, p, _ in recent) if "algorithm" in domains[cid] else 0
            mu = fmean(trend[-7:-1])
            sigma = pstdev(trend[-7:-1])
            selected = sorted(recent, key=lambda rec: (rec[1]["published_v1_date"], rec[0]), reverse=True)[:3]
            echo_events = [(t,d,r) for t,d,r in echo_index.get(cid, ()) if t <= cutoff]
            dated_echoes = {(d,r) for _,d,r in echo_events}
            observations = [t for t,_,_ in echo_events]
            if latest_known_paper is not None:
                observations.append(latest_known_paper)
            observations.extend(timestamp(m["observed_at"]) for _,_,m in group if m)
            latest_observation = max(observations, default=None)
            rows.append({
                "concept_id": cid, "month": _month_start(month).isoformat()[:7],
                "as_of": cutoff.date().isoformat(),
                "observed_cutoff": cutoff.isoformat().replace("+00:00", "Z"),
                "inputs_observed_at": latest_observation.isoformat().replace("+00:00", "Z") if latest_observation else None,
                "citation_max_year_used": max((year for _, year in cites), default=None),
                "month_complete": complete_month,
                "trend_through_month": _month_start(month if complete_month else month-1).isoformat()[:7],
                "time_basis": "pit_observed_versions" if mode == "pit" else "retrospective_v1_projection_not_for_backtest",
                "coverage_papers_known": known_papers,
                "paper_count_m": windows[-1],
                "paper_count_6m": sum(windows[-6:]),
                "paper_growth_3m": _growth(trend, 3),
                "paper_growth_6m": _growth(trend, 6),
                "burst_zscore": (trend[-1]-mu)/sigma if sigma else None,
                "unique_institutions_6m": len(all_aff) if known_aff else None,
                "frontier_lab_paper_share_6m": (
                    frontier_papers / len(frontier_cohort)
                    if frontier_cohort and (heads or explicit_labels or flagship_slugs is not None) else None
                ),
                "citation_velocity_pit": round(sum(value for value, _ in cites), 8) if cites else None,
                "code_release_rate_6m": sum(_code_link(m, p) for _, p, m in recent)/len(recent) if recent else None,
                "cross_domain_bridge_6m": bridge,
                "core_layer_early_echo": len(dated_echoes),
                "coverage": {"affiliation_papers_6m": len(known_aff), "frontier_affiliation_papers_6m": len(frontier_cohort), "citation_papers": len(cites), "papers_6m": len(recent)},
                "representative_papers": [
                    {"arxiv_id": key, "title": (p.get("title") or "")[:220], "published_v1_date": p["published_v1_date"],
                     "url": "https://arxiv.org/abs/" + key} for key,p,_ in selected
                ],
            })
    return rows


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--taxonomy", type=Path, default=Path("data/taxonomy/seed_taxonomy.yaml"))
    p.add_argument("--papers", type=Path, default=Path(".cache/signal_layer/arxiv.jsonl"))
    p.add_argument("--openalex", type=Path, default=Path(".cache/signal_layer/openalex.jsonl"))
    p.add_argument("--frontier", type=Path, default=Path("data/taxonomy/frontier_institutions.yaml"))
    p.add_argument("--core-echoes", type=Path)
    p.add_argument("--as-of", required=True)
    p.add_argument("--since")
    p.add_argument("--mode", choices=("pit", "descriptive"), default="pit")
    p.add_argument("--output", type=Path, default=Path(".cache/signal_layer/features.jsonl"))
    args = p.parse_args(argv)
    if not args.output.resolve().is_relative_to(Path(".cache/signal_layer").resolve()):
        p.error("Raw features only belong under .cache/signal_layer")
    registry = load_institutions(args.frontier)
    frontiers = [row for row in registry if row.tier == FLAGSHIP]
    frontier = {provider for row in frontiers for provider in row.openalex_ids}
    flagship_slugs = {row.institution_id for row in frontiers}
    rows = aggregate_features(load_taxonomy(args.taxonomy), read_jsonl(args.papers),
                              read_jsonl(args.openalex) if args.openalex.is_file() else (),
                              read_jsonl(args.core_echoes) if args.core_echoes else (), frontier,
                              as_of=args.as_of, since=args.since, mode=args.mode, flagship_slugs=flagship_slugs,
                              institution_registry_sha256=sha256(args.frontier.read_bytes()).hexdigest())
    from analytics.operations.state import install
    install(Path.cwd(), args.output, "".join(json.dumps(row, ensure_ascii=False, allow_nan=False, sort_keys=True)+"\n"
                                             for row in rows).encode())
    print(f"{len(rows)} concept-month rows · {args.mode}")


if __name__ == "__main__":
    main()
