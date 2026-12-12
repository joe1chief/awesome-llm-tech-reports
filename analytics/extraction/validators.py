"""Fail-closed, offline admissibility checks for Phase 2 LLM proposals.

A match proves that a passage occurs in the pinned source, not that all
compiler/model interpretations of it are correct. Production writes must call
both validate_response and reconcile_conflicts, including for cache hits.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re
import unicodedata

from analytics.extraction.table_evidence import table_measurements


FIELDS = ("facts", "experiments", "candidates")
STANCES = {"adopted_production", "ablated_rejected", "baseline_compared", "cited_only", "not_disclosed"}
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
MULT = {
    "": 1, "k": 1000, "thousand": 1000, "m": 1000000, "million": 1000000,
    "b": 1000000000, "billion": 1000000000, "t": 1000000000000, "trillion": 1000000000000,
}
METRICS = {
    "total_params": ("total_params", "parameters", r"\btotal\b|(?:number of|model (?:size|has|contains)).{0,35}param"),
    "active_params": ("active_params", "parameters", r"\bactiv(?:e|ated)\b|\bper token\b"),
    "context_length": ("context_length", "tokens", r"\bcontext\b|sequence length"),
    "context_window": ("context_length", "tokens", r"\bcontext\b|sequence length"),
    "training_tokens": ("training_tokens", "tokens", r"\b(?:train(?:ed|ing)?|corpus|pretrain(?:ed|ing)?)\b"),
    "training_data_tokens": ("training_tokens", "tokens", r"\b(?:train(?:ed|ing)?|corpus|pretrain(?:ed|ing)?)\b"),
    "score": ("score", "score", None),
    "accuracy": ("accuracy", "score", None),
    "pass_at_1": ("pass_at_1", "score", None),
    "data_mixture": ("data_mixture", "score", r"ratio|mix|mixture|portion|proportion|distribution"),
    "throughput": ("throughput", "throughput", None),
    "latency": ("latency", "time", None),
    "ttft": ("ttft", "time", r"\bttft\b|time.to.first.token"),
    "tpot": ("tpot", "time", r"\btpot\b|time.per.output.token"),
    "speedup": ("speedup", "factor", r"\bspeed\w*\b|\bfaster\b"),
}
# Shared by the outbound extraction contract and the authoritative offline gate.
BASE_ITEM_FIELDS = frozenset({"release_unit_id", "variant_id", "section_id", "section_path", "verbatim_quote"})
ITEM_FIELDS = {
    "facts": frozenset({"concept_id", "stance"}),
    "experiments": frozenset({"metric", "value", "unit", "conditions"}),
    "candidates": frozenset({"canonical_name", "reason"}),
}
CONDITION_KEYS = frozenset({
    "benchmark", "task", "split", "protocol", "hardware", "batch_size", "precision", "configuration",
    "temperature", "sequence_length", "dataset", "workload", "metric_variant", "benchmark_version",
})
UNIT_DIMENSIONS = {
    "parameters": frozenset({"parameters"}), "tokens": frozenset({"tokens"}),
    "score": frozenset({"percent", "points"}), "time": frozenset({"ms"}),
    "throughput": frozenset({"tokens/s", "requests/s"}), "factor": frozenset({"×"}),
}
PREFERRED_SOURCE_UNITS = {
    "parameters": ("parameters", "thousand parameters", "million parameters", "billion parameters", "trillion parameters"),
    "tokens": ("tokens", "thousand tokens", "million tokens", "billion tokens", "trillion tokens"),
    "score": ("percent", "points"), "time": ("s", "ms", "us"),
    "throughput": ("tokens/s", "requests/s"), "factor": ("×",),
}


def extraction_contract(collections):
    contract = {"items": {
        field: {
            "required_keys": sorted((BASE_ITEM_FIELDS | ITEM_FIELDS[field]) - {"variant_id"}),
            "optional_keys": ["variant_id"],
            "additional_keys_allowed": False,
        } for field in collections
    }}
    if "facts" in collections:
        contract["stances"] = sorted(STANCES)
    if "experiments" in collections:
        contract["metric_units"] = {
            name: PREFERRED_SOURCE_UNITS[kind] for name, kind, _ in METRICS.values()
        }
        contract["condition_keys"] = sorted(CONDITION_KEYS)
        contract["max_conditions"] = 12
    return contract


CUES = {
    "author_use": re.compile(r"\b(?:we\s+(?:(?:also|further|then|jointly|explicitly|now)\s+)?(?:use|adopt|employ|implement|integrate|introduce|utili[sz]e|deploy|train|pretrain|design)|(?:our|the proposed|this)\s+(?:model|architecture|approach|method|system|implementation|training|framework|decoder)\b[^.;\n]{0,75}\b(?:uses?|adopts?|employs?|integrates?|incorporates?|features?|consists|leverages?|trains?|implements?|applies)|(?:is|are|was|were)\s+(?:trained|pretrained|implemented|built|equipped|deployed)\s+(?:with|using|on))\b", re.I),
    "baseline": re.compile(r"\bbaselines?\b|\bas (?:a|the) baseline\b|\bcompared (?:to|with|against)\b", re.I),
    "ablation": re.compile(r"\bablat(?:ion|ions|ed|ing)\b|\bremove(?:s|d)?\b|\bdisable(?:s|d)?\b|\bomitt?ed\b|\bnot (?:used|adopted|included|selected)\b", re.I),
    "reject": re.compile(r"\bnot (?:used|adopted|included|selected|retained|chosen)\b|\b(?:reject(?:ed)?|drop(?:ped)?|discard(?:ed)?|omit(?:ted)?|excluded?)\b|\bwe (?:do|did) not (?:use|adopt|include|retain|choose)\b", re.I),
    "non_disclosure": re.compile(r"\b(?:not|never)\s+(?:(?:publicly|explicitly)\s+)?(?:disclos|report|releas|provid|specif|document)\w*\b|\bwe\s+(?:do|did|will)\s+not\s+(?:disclos|report|releas|provid|specif|document)\w*\b|\b(?:undisclosed|unreported|not available|withheld)\b", re.I),
    "citation": re.compile(r"\b(?:prior|previous|related|earlier)\s+(?:work|studies|research)|\bet al\.\b|\b(?:cites?|reviews?|mentions?)\b", re.I),
    "negated_adoption": re.compile(r"\b(?:do|does|did|will|can|could|would|was|were|is|are|have|has)\s+not\s+(?:adopt|use|integrate|include|incorporate|employ|implement)|\b(?:not|without|rather than|instead of|in place of|in contrast to|unlike|future work)\b|\b(?:could|might|may)\s+(?:adopt|use|employ)\b", re.I),
}
# Section titles are intentionally much stricter than mention of baseline words in prose.
RELATED = re.compile(r"\b(?:related work|prior work|bibliography|references|background|literature review)\b", re.I)
ABLATION = re.compile(r"\bablat(?:ion|ions|ive)\b", re.I)
BASELINE = re.compile(r"\bbaselines?\b", re.I)


class Reject(ValueError):
    """A message-free machine-readable reject reason."""


def _norm(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", value).replace("\u00ad", "").replace("\u200b", "")).strip()


def _id(kind, *parts):
    data = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return f"{kind}:" + hashlib.sha256(data).hexdigest()[:24]


def _text(value, max_length=300):
    if not isinstance(value, str) or not value.strip() or len(value) > max_length:
        raise Reject("invalid_string")
    return value.strip()


def _quote_index(raw):
    """Offsets survive whitespace collapsing and compatibility normalization."""
    chars = []
    offsets = []
    i = 0
    while i < len(raw):
        start = i
        i += 1
        while i < len(raw) and unicodedata.combining(raw[i]):
            i += 1
        for ch in unicodedata.normalize("NFKC", raw[start:i]):
            if ch in "\u00ad\u200b":
                continue
            if ch.isspace():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                    offsets.append((start, i))
                elif offsets:
                    offsets[-1] = (offsets[-1][0], i)
            else:
                chars.append(ch)
                offsets.append((start, i))
    return "".join(chars), offsets


def _find_quote(proposed, raw, quote_index):
    if not isinstance(proposed, str) or not 8 <= len(proposed) <= 2000:
        raise Reject("invalid_quote")
    target = _norm(proposed)
    if len(target) < 8:
        raise Reject("invalid_quote")
    normalized, offsets = quote_index
    at = normalized.find(target)
    if at == -1:
        raise Reject("quote_not_found_in_section")
    if normalized.find(target, at + 1) != -1:
        raise Reject("ambiguous_quote_in_section")
    start, stop = offsets[at][0], offsets[at + len(target) - 1][1]
    # Inspect the source sentence as well as the model-selected span. Otherwise
    # a proposal could clip "only for the baseline" or "not in production".
    boundary = re.compile(r"[.!?](?=\s|$)|\n[ \t]*\n")
    left = 0
    for mark in boundary.finditer(raw, 0, start):
        left = mark.end()
    end_before = any(mark.end() == stop for mark in boundary.finditer(raw, start, stop + 1))
    right_match = None if end_before else boundary.search(raw, stop)
    right = stop if end_before else right_match.end() if right_match else len(raw)
    return raw[start:stop], raw[left:right].strip()


def _term(text, term):
    clean = _norm(term)
    # A source's acronym may have any case, but never matches inside another token.
    return re.search(r"(?<!\w)" + re.escape(clean) + r"(?!\w)", _norm(text), re.I) is not None


def _stance(value, section, context, aliases, names=()):
    if value not in STANCES:
        raise Reject("invalid_stance")
    section_title = " / ".join(section["section_path"])
    mentions = [
        clause for clause in re.split(r"[.!?](?=\s|$)|;|\n[ \t]*\n", context)
        if any(_term(clause, term) for term in aliases)
    ]
    support = " ".join(mentions)
    related = RELATED.search(section_title)
    if value == "adopted_production":
        if related or ABLATION.search(section_title) or BASELINE.search(section_title):
            raise Reject("adoption_in_excluded_section")
        # The quote must assert a positive author action. An isolated comparison,
        # negation, proposal for future work or rejection cannot establish it.
        architecture_self = (
            bool(re.search(r"\barchitecture\b", section_title, re.I))
            and any(re.search(
                rf"(?:^|\.\s){re.escape(_norm(name))}(?:\s+(?:series|models?))?\s+(?:is|are|uses?|supports?|retains?)\b",
                re.sub(r"^(?:\d+(?:\.\d+)*[. ]+)?(?:model\s+)?architecture\s+", "", _norm(section["text"][:700]), count=1, flags=re.I),
                re.I,
            ) for name in names)
            and bool(re.search(r"\b(?:specifically,?\s+)?the architecture\s+(?:incorporates?|uses?|employs?|integrates?)\b",
                               _norm(support), re.I))
        )
        if (not (CUES["author_use"].search(support) or architecture_self) or
            any(CUES[name].search(context) for name in
                ("negated_adoption", "non_disclosure", "reject", "baseline", "ablation", "citation"))):
            raise Reject("adoption_not_explicit")
    elif value == "not_disclosed" and (related or not CUES["non_disclosure"].search(support)):
        raise Reject("missing_explicit_non_disclosure")
    elif value == "ablated_rejected" and (
        not (ABLATION.search(section_title) or CUES["ablation"].search(context))
        or not CUES["reject"].search(support)
    ):
        # A removal in an experiment is not evidence that the final method omitted it.
        raise Reject("missing_explicit_ablation_rejection")
    elif value == "baseline_compared" and not (
        BASELINE.search(section_title) or CUES["baseline"].search(support)
    ):
        raise Reject("missing_baseline_signal")
    elif value == "cited_only" and not (
        related or CUES["citation"].search(support)
    ):
        raise Reject("missing_citation_signal")
    return value


def _decimal(value):
    try:
        if isinstance(value, bool) or not isinstance(value, (str, float, int, Decimal)):
            raise InvalidOperation
        raw = _norm(str(value)).replace(",", "")
        if not re.fullmatch(r"[+-]?\d{1,18}(?:\.\d{1,12})?", raw):
            raise InvalidOperation
        return Decimal(raw)
    except InvalidOperation:
        raise Reject("invalid_numeric_value") from None


def _dimension(unit):
    u = _norm(unit).casefold()
    if u in ("param", "params", "parameter", "parameters"):
        return "parameters", 1
    if u in ("token", "tokens", "tok"):
        return "tokens", 1
    if u in ("%", "percent", "percentage"):
        return "percent", 1
    if u in ("ratio", "fraction"):
        return "percent", 100
    if u in ("point", "points", "score"):
        return "points", 1
    if u in ("s", "sec", "seconds", "second"):
        return "ms", 1000
    if u in ("ms", "milliseconds", "millisecond"):
        return "ms", 1
    if u in ("us", "μs", "microsecond", "microseconds"):
        return "ms", Decimal(".001")
    if u in ("tokens/s", "token/s", "tok/s", "tokens per second"):
        return "tokens/s", 1
    if u in ("req/s", "request/s", "requests/s", "requests per second"):
        return "requests/s", 1
    if u in ("x", "×", "times"):
        return "×", 1
    match = re.fullmatch(r"(thousand|million|billion|trillion)\s+(?:params?|parameters?|tokens?)", u)
    if match:
        return ("tokens" if u.endswith(("token", "tokens")) else "parameters"), MULT[match[1]]
    raise Reject("unsupported_unit")


def _values(text, kind, dim, metric):
    """Require a full source number. A naked or adjacent unrelated number is not support."""
    text = _norm(text)
    left, right = r"(?<![\w.+-])", r"(?!\w)"
    result = set()
    if kind in {"parameters", "tokens"}:
        terms = r"(?:(?:active|total|activated)\s+)?(?:parameters?|params?)" if kind == "parameters" else r"tokens?"
        pat = rf"{left}(?P<num>{NUMBER})\s*(?P<scale>thousand|million|billion|trillion|[kmbt])?\s*[- ]?\s*(?:{terms})\b"
        for m in re.finditer(pat, text, flags=re.I):
            result.add(_decimal(m["num"]) * MULT[(m["scale"] or "").lower()])
        # In text like "128K context window", the noun provides the unit.
        if metric == "context_length":
            pat = rf"{left}(?P<num>{NUMBER})\s*(?P<scale>[km])(?=\s*(?:[- ]\s*)?context\b)"
            for m in re.finditer(pat, text, flags=re.I):
                result.add(_decimal(m["num"]) * MULT[m["scale"].lower()])
        return result
    units = {
        "percent": r"%|percent\b",
        "points": r"points?\b",
        "ms": r"milliseconds?\b|ms\b|microseconds?\b|μs\b|us\b|seconds?\b|secs?\b|s\b",
        "tokens/s": r"tokens?\s*/\s*s\b|tok\s*/\s*s\b|tokens? per second\b",
        "requests/s": r"(?:requests?|req)\s*/\s*s\b|requests? per second\b",
        "×": r"×|x\b|times\b",
    }
    for m in re.finditer(rf"{left}(?P<num>{NUMBER})\s*(?P<unit>{units[dim]}){right}", text, flags=re.I):
        n = _decimal(m["num"])
        if dim == "ms":
            u = m["unit"].casefold()
            if u in {"s", "sec", "secs", "second", "seconds"}:
                n *= 1000
            elif u in {"us", "μs", "microsecond", "microseconds"}:
                n *= Decimal(".001")
        result.add(n)
    return result


def _conditions(item, quote):
    ctx = item.get("conditions", {})
    if not isinstance(ctx, dict) or len(ctx) > 12:
        raise Reject("invalid_conditions")
    result = {}
    for key, val in ctx.items():
        if key not in CONDITION_KEYS:
            raise Reject("unknown_condition")
        if val is None:
            continue
        if isinstance(val, (float, int)) and not isinstance(val, bool):
            val = str(val)
        val = _text(val, 100)
        if not _term(quote, val):
            raise Reject("condition_not_in_quote")
        result[key] = _norm(val).casefold()
    return result


def _scope(item, allowed_units, allowed_variants, variant_to_unit=None):
    unit = item.get("release_unit_id")
    variant = item.get("variant_id")
    if not isinstance(unit, str) or unit not in allowed_units:
        raise Reject("unknown_release_unit")
    if variant is not None and (
        not isinstance(variant, str) or allowed_variants is None or variant not in allowed_variants
        or variant_to_unit is not None and variant_to_unit.get(variant) != unit
    ):
        raise Reject("unknown_or_wrong_variant")
    return unit, variant


def _metric_name(value):
    name = re.sub(r"[^a-z0-9]+", "_", _norm(_text(value, 80)).casefold()).strip("_")
    return {
        "total_parameters": "total_params", "active_parameters": "active_params",
        "context_tokens": "context_length", "context_size": "context_length",
        "train_tokens": "training_tokens", "pass_1": "pass_at_1",
        "training_data_ratio": "data_mixture",
    }.get(name, name)


# A score and a condition found independently in the same sentence do not
# establish that they belong to each other. Match a conservative, explicit
# subject/result/benchmark clause and attach an effort only to its own value.
_EFFORT = r"very high|xhigh|max(?:imum)?|high|medium|low|min(?:imum)?"


def _score_clauses(text, names):
    aliases = set()
    for name in names:
        words = _norm(name).split()
        if not words:
            continue
        aliases.add(" ".join(words))
        if ":" in name:
            prefix = _norm(name.split(":", 1)[0])
            if len(prefix.split()) >= 2:
                aliases.add(prefix)
        if len(words) >= 3 and any(c.isdigit() for c in words[-1]):
            aliases.add(" ".join(words[-2:]))
    if not aliases:
        return []
    names_re = "|".join(re.escape(n) for n in sorted(aliases, key=lambda n: (-len(n), n)))
    pat = (
        rf"(?<![\w-])(?:{names_re})\s+(?:scores?|scored|achiev(?:e|es|ed)|reach(?:es|ed)|obtain(?:s|ed))"
        r"\s+(?:a\s+score\s+of\s+)?"
        rf"(?P<score>{NUMBER})\s*%\s+(?:(?P<metric>Pass@1)\s+)?on\s+"
        r"(?P<bench>\w(?:[\w.-]*\w)?(?:[ \t]+(?:v(?:ersion)?[ \t]*)?[0-9]+(?:\.[0-9]+)*)?)"
        rf"(?:\s+at\s+(?P<effort>{_EFFORT})(?:\s+(?:reasoning\s+)?effort)?)?"
        r"(?=\s*(?:[,;!?]|\.(?:\s|$)|$))"
    )
    return [(_decimal(m["score"]), m["bench"], m["effort"], m.group(),
             "pass_at_1" if m["metric"] else "score") for m in re.finditer(pat, _norm(text), re.I)]


def _effort_alias(value):
    text = _norm(value).casefold()
    m = re.fullmatch(rf"({_EFFORT})(?: (?:reasoning )?effort)?", text)
    if not m:
        return None
    return {"maximum": "max", "minimum": "min"}.get(m[1], m[1])


def _check_score_roles(metric, value, dim, conditions, quote, context, names):
    if metric not in {"score", "accuracy", "pass_at_1"} or dim != "percent" or not names:
        return
    clauses = _score_clauses(context, names)
    if not clauses:
        if len(_values(context, "score", "percent", metric)) > 1:
            raise Reject("score_role_unbound")
        return
    efforts = {e for k in ("configuration", "protocol") if (e := _effort_alias(conditions.get(k, "")))}
    for amount, benchmark, effort, span, bound_metric in clauses:
        if (bound_metric in {metric, "score"} and amount == _decimal(value) and benchmark.casefold() == (conditions.get("benchmark") or conditions.get("task"))
                and efforts == ({_effort_alias(effort)} if effort else set())
                and _norm(span).casefold() in _norm(quote).casefold()):
            return
    raise Reject("score_role_unbound")


def _table_result(item, quote, section, names):
    if (not names or RELATED.search(" / ".join(section["section_path"]))
            or _metric_name(item.get("metric")) not in {"score", "accuracy", "pass_at_1"}):
        return None
    rows = [row for row in table_measurements(section["text"], names) if _norm(quote) == _norm(row[-1])]
    if not rows:
        return None
    unit, scale = _dimension(_text(item.get("unit"), 80))
    number = _decimal(item.get("value")) * scale
    conditions = _conditions(item, quote)
    for amount, benchmark, metric, _ in rows:
        if (unit == "percent" and number == amount
                and _metric_name(item["metric"]) == metric
                and conditions == {"benchmark": benchmark.casefold()}):
            return metric, float(amount), unit, conditions
    raise Reject("table_cell_role_unbound")


def _training_values(quote):
    text = _norm(quote)
    scale = r"thousand|million|billion|trillion|[kmbt]"
    pat = rf"(?<![\w.+-])(?P<num>{NUMBER})\s*(?P<scale>{scale})?\s+(?:training\s+)?tokens?\b"
    exact = set()
    for m in re.finditer(pat, text, re.I):
        before = text[max(0, m.start()-110):m.start()]
        after = text[m.end():m.end()+48]
        if re.search(r"(?:more than|over|at least|less than|under|at most|approximately|about|~|[<>≤≥])\s*$", before, re.I):
            continue
        explicit = bool(re.search(r"training\s+tokens?$", m[0], re.I)
                        or re.match(r"\s+of (?:pre[- ]?)?training\b", after, re.I))
        if not explicit and re.search(
            r"(?:context (?:window|length)|sequence length)[^.;,]{0,90}$", before, re.I
        ):
            continue
        exact.add(_decimal(m["num"]) * MULT[(m["scale"] or "").casefold()])
    return exact


def _experiment(item, quote, section, context, *, check_training_roles=False):
    metric = _metric_name(item.get("metric"))
    if metric not in METRICS:
        raise Reject("unsupported_metric")
    metric, kind, cue = METRICS[metric]
    dim, scale = _dimension(_text(item.get("unit"), 80))
    if dim not in UNIT_DIMENSIONS[kind]:
        raise Reject("metric_unit_mismatch")
    value = _decimal(item.get("value")) * scale
    if value < 0 or dim in {"tokens", "parameters"} and (value <= 0 or value != value.to_integral_value()):
        raise Reject("numeric_bounds")
    if dim == "percent" and value > 100:
        raise Reject("numeric_bounds")
    if cue and not re.search(cue, quote, flags=re.I):
        raise Reject("metric_not_supported_by_quote")
    amounts = (_training_values(quote) & _training_values(context)
               if check_training_roles and metric == "training_tokens"
               else _values(quote, kind, dim, metric))
    if value not in amounts:
        raise Reject("numeric_value_or_unit_not_in_quote")
    # A sentence with both values is not unambiguous unless the corresponding
    # active/total cue accompanies the exact value in the same clause.
    if metric in {"active_params", "total_params"}:
        clauses = re.split(r"[;\n]|,\s+(?!\d)|\s+(?:and|with|of which)\s+", quote, flags=re.I)
        if not any(re.search(cue, c, re.I) and value in _values(c, kind, dim, metric) for c in clauses):
            raise Reject("numeric_role_ambiguous")
    if RELATED.search(" / ".join(section["section_path"])) or CUES["baseline"].search(context):
        raise Reject("measurement_not_subject_result")
    conditions = _conditions(item, quote)
    if metric in {"score", "accuracy", "pass_at_1"} and "benchmark" not in conditions and "task" not in conditions:
        raise Reject("measurement_missing_benchmark")
    return metric, (int(value) if value == value.to_integral_value() else float(value)), dim, conditions


# Opt-in new admission rules; the original gate remains byte-identical in
# legacy replay so that an old correction request's cache identity can be rebuilt.
_GENERIC_SCOPES = {
    "total_params": {"total parameters", "total parameter count"},
    "active_params": {"active parameters", "activated parameters", "activated per forward pass"},
    "context_length": {"context window", "maximum context length"},
}
_SCALE_TOKEN = r"thousand|million|billion|trillion|[kmbt]"
_SOURCE_AMOUNT = rf"(?<![\w.+<>-])(?P<num>{NUMBER})\s*(?:-\s*)?(?P<scale>{_SCALE_TOKEN})?"


def _scaled_match(match):
    return _decimal(match["num"]) * MULT[(match["scale"] or "").lower()]


def _anchored_value(item, dim):
    unit = _norm(_text(item.get("unit"), 80)).casefold()
    m = re.fullmatch(rf"({_SCALE_TOKEN})(?:[ -]+(?:parameters?|params?|tokens?))?", unit)
    value = item.get("value")
    if m:
        if ("token" in unit) != (dim == "tokens") and ("token" in unit or "param" in unit):
            raise Reject("metric_unit_mismatch")
        n = _decimal(value) * MULT[m[1]]
    else:
        canonical, scale = _dimension(unit)
        if canonical != dim:
            raise Reject("metric_unit_mismatch")
        m = re.fullmatch(rf"({NUMBER})\s*({_SCALE_TOKEN})", str(value).strip(), re.I)
        n = _decimal(m[1]) * MULT[m[2].lower()] if m else _decimal(value) * scale
    if n <= 0 or n != n.to_integral_value():
        raise Reject("numeric_bounds")
    return n


def _anchor_amounts(metric, quote):
    quote = _norm(quote)
    if metric == "total_params":
        explicit = [
            rf"{_SOURCE_AMOUNT}\s+total\s+(?:parameters?|params?)\b",
            rf"full\s+model (?:has|contains|comprises)\s+{_SOURCE_AMOUNT}\s+(?:learnable |trainable )?parameters?\b",
            rf"(?:total\s+(?:number of\s+)?(?:parameters?|params?)|(?:full\s+)?model (?:has|contains|comprises))"
            rf"\s*(?:is|of|:)?\s*{_SOURCE_AMOUNT}(?:\s+(?:parameters?|params?)\b|$)",
        ]
    elif metric == "active_params":
        explicit = [
            rf"{_SOURCE_AMOUNT}\s+(?:active|activated)\s+(?:parameters?|params?)\b",
            rf"(?:active|activated)\s+(?:parameters?|params?)\s*(?:is|of|:)?\s*{_SOURCE_AMOUNT}\b",
        ]
        # The active count must immediately follow the paired total. Do not
        # borrow an active number from another clause or another model.
        total_amount = _SOURCE_AMOUNT.replace("(?P<num>", "(?:").replace("(?P<scale>", "(?:")
        explicit.append(
            rf"{total_amount}\s+total\s+(?:parameters?|params?)\s*[,;]\s*"
            rf"(?:of which|and|just|only)\s+(?:only\s+)?{_SOURCE_AMOUNT}\s+"
            rf"(?:are\s+)?activated\s+per\s+(?:forward pass|token)\b"
        )
    else:
        explicit = [
            rf"(?:context (?:window|length)|sequence length)\s*(?:(?:of|is|:|by default|up to)\s*)*"
            rf"{_SOURCE_AMOUNT}\s+tokens?\b",
            rf"{_SOURCE_AMOUNT}\s+(?:tokens?\s+)?context (?:window|length)\b",
            rf"context (?:window|length)\s+(?:expand\w*|extend\w*|from)\s*"
            rf"(?:from\s+)?{NUMBER}\s*(?:{_SCALE_TOKEN})?\s*(?:tokens?)?\s+to\s+"
            rf"{_SOURCE_AMOUNT}\s+tokens?\b",
        ]
    return {_scaled_match(m) for pattern in explicit for m in re.finditer(pattern, quote, re.I)}


def _anchored_experiment(item, quote, section, context):
    metric = _metric_name(item.get("metric"))
    metric = "context_length" if metric == "context_window" else metric
    if metric not in _GENERIC_SCOPES:
        return _experiment(item, quote, section, context, check_training_roles=True)
    try:
        return _experiment(item, quote, section, context)
    except Reject as old:
        if str(old) not in {
            "unsupported_unit", "invalid_numeric_value", "unknown_condition", "numeric_value_or_unit_not_in_quote",
            "numeric_role_ambiguous",
        }:
            raise
    if RELATED.search(" / ".join(section["section_path"])) or CUES["baseline"].search(context):
        raise Reject("measurement_not_subject_result")
    if re.search(r"(?<!\w)(?:hypothetical|estimate|estimated|estimate of|rather than|not stated)(?!\w)", context, re.I):
        raise Reject("measurement_not_subject_result")
    dim = "tokens" if metric == "context_length" else "parameters"
    value = _anchored_value(item, dim)
    if value not in _anchor_amounts(metric, quote):
        raise Reject("numeric_anchor_missing_or_ambiguous")
    conditions = item.get("conditions", {})
    if not isinstance(conditions, dict):
        raise Reject("invalid_conditions")
    conditions = dict(conditions)
    scope = conditions.pop("scope", None)
    # Only discard a redundant restatement of the metric, never a true scope
    # such as 'encoder only', a model name, a stage, or a hardware qualifier.
    normalized_scope = _norm(_text(scope, 100)).casefold() if scope is not None else None
    subset = {}
    if metric == "total_params" and _term(quote, "learnable parameters") and normalized_scope is None:
        raise Reject("unverified_numeric_scope")
    if metric == "total_params" and normalized_scope == "full model learnable parameters":
        # Total learnable parameters are not necessarily every stored weight.
        if not re.search(r"\bfull\s+model\b", quote, re.I) or not _term(quote, "learnable parameters"):
            raise Reject("unverified_numeric_scope")
        subset["parameter_scope"] = "learnable parameters"
    elif normalized_scope is not None and normalized_scope not in _GENERIC_SCOPES[metric]:
        raise Reject("unverified_numeric_scope")
    return metric, int(value), dim, {**_conditions({"conditions": conditions}, quote), **subset}


def _reject(doc_id, collection, index, code, item_id=None):
    result = {"doc_id": doc_id, "collection": collection, "index": index, "code": code}
    if item_id:
        result["item_id"] = item_id
    return result


def validate_response(document, payload, concepts, allowed_release_units, *, allowed_variant_ids=None,
                      variant_to_unit=None, numeric_anchors=False, subject_names=None):
    """Return admissible rows and redacted reject receipts. Call on cached data too."""
    result = {key: [] for key in (*FIELDS, "evidence", "rejected")}
    doc_id = document["doc_id"]
    sections = {}
    for row in document["sections"]:
        if row["section_id"] in sections:
            raise ValueError("duplicate parsed section ID")
        sections[row["section_id"]] = row
    quote_indices = {}
    result["quote_checked"] = 0
    result["quote_pass"] = 0
    taxonomy = {row["concept_id"]: row for row in concepts}
    terms = {row["concept_id"]: [row["canonical_name"], *row.get("aliases", [])] for row in concepts}
    known_names = {_norm(x).casefold() for names in terms.values() for x in names}
    evidence, emitted = {}, {}
    if not isinstance(payload, dict):
        result["rejected"].append(_reject(doc_id, "response", None, "invalid_payload"))
        return result
    if set(payload) - set(FIELDS):
        result["rejected"].append(_reject(doc_id, "response", None, "unknown_response_fields"))
        return result
    for field in FIELDS:
        proposals = payload.get(field, [])
        if not isinstance(proposals, list) or len(proposals) > 256:
            result["rejected"].append(_reject(doc_id, field, None, "invalid_collection"))
            continue
        for index, item in enumerate(proposals):
            try:
                if not isinstance(item, dict):
                    raise Reject("invalid_item")
                if set(item) - (BASE_ITEM_FIELDS | ITEM_FIELDS[field]):
                    raise Reject("unknown_item_fields")
                unit, variant = _scope(item, allowed_release_units, allowed_variant_ids, variant_to_unit)
                sid = item.get("section_id")
                if not isinstance(sid, str) or sid not in sections:
                    raise Reject("unknown_section")
                section = sections[sid]
                if "section_path" in item and item["section_path"] != section["section_path"]:
                    raise Reject("incorrect_section_path")
                if sid not in quote_indices:
                    quote_indices[sid] = _quote_index(section["text"])
                result["quote_checked"] += 1
                quote, context = _find_quote(item.get("verbatim_quote"), section["text"], quote_indices[sid])
                result["quote_pass"] += 1
                ev_id = _id("ev", doc_id, document["source_sha256"], sid, quote)
                ev = {
                    "evidence_id": ev_id, "doc_id": doc_id, "section_path": section["section_path"],
                    "page_or_anchor": section.get("page") or section.get("anchor") or sid,
                    "verbatim_quote": quote, "extraction_method": "llm_then_exact_quote",
                    "source_type": "explicit_disclosure", "verified_in_source": True, "human_reviewed": False,
                    "source_url": document.get("source_url"), "source_sha256": document["source_sha256"],
                    "doc_text_hash": document["doc_text_hash"], "parser_version": document["parser_version"],
                    "section_id": sid,
                }
                common = {"release_unit_id": unit, "variant_id": variant, "evidence_ids": [ev_id], "doc_id": doc_id}
                if field == "facts":
                    code = item.get("concept_id")
                    if not isinstance(code, str) or code not in taxonomy:
                        raise Reject("unknown_concept")
                    if not any(_term(quote, alias) for alias in terms[code]):
                        raise Reject("concept_not_in_quote")
                    stance = item.get("stance")
                    if not isinstance(stance, str):
                        raise Reject("invalid_stance")
                    _stance(stance, section, context, terms[code], (subject_names or {}).get(unit, ()))
                    rid = _id("fact", unit, variant, code, stance, ev_id)
                    data = {**common, "record_type": "adoption_fact", "fact_id": rid, "concept_id": code,
                            "stance": stance}
                elif field == "experiments":
                    check = _anchored_experiment if numeric_anchors else _experiment
                    names = (subject_names or {}).get(unit, ())
                    table = _table_result(item, quote, section, names)
                    metric, value, dim, conditions = table or check(item, quote, section, context)
                    if names and not table:
                        _check_score_roles(metric, value, dim, conditions, quote, context, names)
                    rid = _id("exp", unit, variant, metric, value, dim, conditions, ev_id)
                    data = {**common, "record_type": "experiment", "experiment_id": rid,
                            "metric": metric, "value": value, "unit": dim, "conditions": conditions}
                else:
                    name = _text(item.get("canonical_name"), 120)
                    if _norm(name).casefold() in known_names:
                        raise Reject("concept_already_in_taxonomy")
                    if not _term(quote, name):
                        raise Reject("candidate_not_in_quote")
                    # Reason is an LLM proposal, not an adopted definition.
                    reason = _text(item.get("reason"), 300)
                    rid = _id("candidate", unit, variant, _norm(name).casefold(), ev_id)
                    data = {**common, "candidate_id": rid, "canonical_name": name, "reason": reason,
                            "review_status": "unreviewed"}
                if rid not in emitted:
                    evidence[ev_id] = ev
                    emitted[rid] = data
                    result[field].append(data)
            except Reject as exc:
                result["rejected"].append(_reject(doc_id, field, index, str(exc)))
    result["evidence"] = [evidence[key] for key in sorted(evidence)]
    return result


def reconcile_conflicts(facts, experiments):
    """Apply invariants across cached documents; quarantine every ambiguous member."""
    blocked_facts, blocked_experiments = {}, {}
    fact_groups, exp_groups, parameter_groups = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in facts:
        fact_groups[(row["release_unit_id"], row.get("variant_id"), row["concept_id"])].append(row)
    for group in fact_groups.values():
        stances = {row["stance"] for row in group}
        # A secondary mention can coexist with a production mention; an explicit
        # omission/rejection cannot be resolved at this phase's scope precision.
        if "adopted_production" in stances and stances & {"ablated_rejected", "not_disclosed"}:
            blocked_facts.update({row["fact_id"]: "mutually_exclusive_stance" for row in group})
    for row in experiments:
        conditions = dict(row["conditions"])
        if row["metric"] in {"score", "accuracy", "pass_at_1"}:
            effort = {_effort_alias(conditions.get(key, "")) for key in ("protocol", "configuration")} - {None}
            if len(effort) == 1:
                for key in ("protocol", "configuration"):
                    if _effort_alias(conditions.get(key, "")):
                        conditions.pop(key)
                conditions["_canonical_effort"] = effort.pop()
        condition_key = json.dumps(conditions, sort_keys=True, separators=(",", ":"))
        scope = (row["release_unit_id"], row.get("variant_id"), condition_key)
        exp_groups[(*scope, row["metric"])].append(row)
        if row["metric"] in {"active_params", "total_params"}:
            parameter_groups[scope].append(row)
    for group in exp_groups.values():
        if len({(row["unit"], row["value"]) for row in group}) > 1:
            blocked_experiments.update({row["experiment_id"]: "mutually_exclusive_metric" for row in group})
    for group in parameter_groups.values():
        active = [r["value"] for r in group if r["metric"] == "active_params"]
        total = [r["value"] for r in group if r["metric"] == "total_params"]
        if active and total and max(active) > min(total):
            blocked_experiments.update({row["experiment_id"]: "active_params_exceed_total" for row in group})
    rejected = [
        _reject(row["doc_id"], collection, None, blocked[row[id_key]], row[id_key])
        for source, collection, id_key, blocked in (
            (facts, "facts", "fact_id", blocked_facts),
            (experiments, "experiments", "experiment_id", blocked_experiments),
        ) for row in source if row[id_key] in blocked
    ]
    accepted_facts = [r for r in facts if r["fact_id"] not in blocked_facts]
    accepted_experiments = [r for r in experiments if r["experiment_id"] not in blocked_experiments]
    return accepted_facts, accepted_experiments, rejected
