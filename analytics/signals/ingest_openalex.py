"""Enrich cached arXiv observations with OpenAlex visits; never backdate metadata."""

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, unquote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from analytics.extraction.taxonomy import normalize_label
from analytics.normalization.institutions import (
    FLAGSHIP, PATH as INSTITUTION_PATH, github_index, indexes, load_institutions, matches_affiliation, provider_id,
)

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache/signal_layer"
BASE = "https://api.openalex.org"
ARXIV = re.compile(r"^(?:[0-9]{4}\.[0-9]{4,5}|[a-z.\-]+/[0-9]{7})(?:v[1-9][0-9]*)?$", re.I)
DOI = re.compile(r"^10\.[0-9]{4,9}/[^\s,|]+$", re.I)
WORK = re.compile(r"^(?:https://openalex\.org/)?W[0-9]+$")
CODE = re.compile(r"https://(?:www\.)?(?:github\.com|huggingface\.co)/[\w./%-]+", re.I)
SELECT = "id,doi,display_name,publication_date,counts_by_year,authorships,primary_location,locations,referenced_works_count"
DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
BATCH = 40


class ProviderError(RuntimeError):
    """Diagnostics deliberately contain no request URL, provider body or credentials."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _doi(value):
    if not isinstance(value, str):
        return ""
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I)
    value = unquote(value).casefold()
    return value if DOI.fullmatch(value) else ""


def _aid(value):
    if not isinstance(value, str):
        return ""
    if value.casefold().startswith("10.48550/arxiv."):
        value = value[len("10.48550/arxiv."):]
    if "://" in value:
        u = urlsplit(value)
        if u.hostname not in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            return ""
        if not re.match(r"^/(abs|pdf|html)/", u.path):
            return ""
        value = u.path.split("/", 2)[2].removesuffix(".pdf")
    value = value.casefold()
    return re.sub(r"v[1-9][0-9]*$", "", value) if ARXIV.fullmatch(value) else ""


def _title(value):
    if not isinstance(value, str):
        return ""
    return " ".join(re.findall(r"\w+", normalize_label(value)))


def _locations(work):
    locations = [work.get("primary_location")]
    if isinstance(work.get("locations"), list):
        locations += work["locations"]
    return [loc for loc in locations if isinstance(loc, dict)]


def _work_arxiv(work):
    ids = {_aid(_doi(work.get("doi")))}
    for loc in _locations(work):
        ids.update(_aid(loc.get(field)) for field in ("landing_page_url", "pdf_url"))
    return ids - {""}


def match_work(paper, rows, *, title_unique):
    """Reject conflicting IDs and ambiguous title matches rather than picking rank 1."""
    by_id = {r["id"]: r for r in rows if isinstance(r, dict) and WORK.fullmatch(str(r.get("id", "")))}
    aid, doi, title = _aid(paper.get("arxiv_id")), _doi(paper.get("doi")), _title(paper.get("title"))
    ranked = {name: [] for name in ("arxiv_id", "doi", "title_exact_unique")}
    saw_identity_conflict = False
    for row in by_id.values():
        row_ids = _work_arxiv(row)
        row_doi = _doi(row.get("doi"))
        if row_ids and row_ids != {aid}:
            if aid in row_ids or (doi and row_doi == doi) or (title and title == _title(row.get("display_name"))):
                saw_identity_conflict = True
            continue
        if aid and row_ids == {aid}:
            ranked["arxiv_id"].append(row)
        if doi and row_doi == doi:
            ranked["doi"].append(row)
        if (title_unique and len(title) >= 20 and len(title.split()) >= 4
                and title == _title(row.get("display_name"))
                and (not doi or not row_doi or row_doi == doi)):
            ranked["title_exact_unique"].append(row)
    arxiv, doi_rows = ranked["arxiv_id"], ranked["doi"]
    if arxiv and doi_rows:
        both = {r["id"] for r in arxiv} & {r["id"] for r in doi_rows}
        if len(both) == 1:
            return by_id[both.pop()], "arxiv_id"
        return None, "conflicting_identity"
    for kind, candidates in ranked.items():
        if candidates:
            if len(candidates) != 1 or (kind == "title_exact_unique" and saw_identity_conflict):
                return None, "ambiguous_" + kind
            return candidates[0], kind
    return None, "conflicting_identity" if saw_identity_conflict else "unmatched"


def _budget_number(val):
    if isinstance(val, bool):
        raise ValueError
    number = Decimal(str(val))
    if not number.is_finite() or number < 0:
        raise ValueError
    return number


class Client:
    def __init__(self, *, api_key=None, mailto=None, max_requests=120, transport=None,
                 pause=time.sleep, monotonic=time.monotonic):
        self.key = (api_key or "").strip()
        self.mailto = (mailto or "").strip()  # Compatibility only; obsolete polite pool is not submitted.
        self.maximum = max_requests
        self.requests = 0
        self.pause, self.monotonic = pause, monotonic
        self.transport = transport or build_opener(NoRedirect()).open
        self.last = None
        self.budget = None

    def _request(self, route, params):
        if route not in {"works", "rate-limit", "institutions"}:
            raise ValueError("Unknown OpenAlex route")
        query = {**params, **({"api_key": self.key} if self.key else {})}
        req = Request(f"{BASE}/{route}?{urlencode(query)}", headers={
            "User-Agent": "llm-tech-reports-observatory/1.0", "Accept": "application/json",
        })
        for attempt in range(3):
            if self.requests >= self.maximum:
                raise ProviderError("request_limit")
            if self.last is not None:
                delay = 1.0 - (self.monotonic() - self.last)
                if delay > 0:
                    self.pause(delay)
            self.requests += 1
            self.last = self.monotonic()
            try:
                with self.transport(req, timeout=25) as response:
                    body = response.read(8_000_001)
                    if len(body) > 8_000_000:
                        raise ProviderError("response_too_large")
                    parsed = json.loads(body)
                    if not isinstance(parsed, dict):
                        raise ProviderError("unexpected_response_shape")
                    return parsed
            except HTTPError as exc:
                if exc.code not in {429, 500, 502, 503, 504}:
                    raise ProviderError(f"http_{exc.code}") from None
                reason = ""
                if exc.code == 429:
                    try:
                        reason = json.loads(exc.read(4096)).get("reason")
                    except (ValueError, AttributeError, OSError):
                        pass
                    if reason == "daily_budget":
                        raise ProviderError("daily_budget") from None
                try:
                    retry = int(exc.headers.get("Retry-After", "0"))
                except (ValueError, AttributeError):
                    retry = 0
                if retry > 45 or attempt == 2:
                    raise ProviderError(f"http_{exc.code}") from None
                self.pause(max(2 ** (attempt + 1), retry))
            except (URLError, TimeoutError, ValueError, OSError):
                if attempt == 2:
                    raise ProviderError("openalex_transport_or_json") from None
                self.pause(2 ** (attempt + 1))
        raise ProviderError("unexpected_retry_state")

    def _budget(self):
        if self.budget is not None:
            return
        if not self.key:
            self.budget = {"remaining": Decimal("0.04"), "list": Decimal("0.0001"), "search": Decimal("0.001")}
            return
        snapshot = self._request("rate-limit", {})
        try:
            data = snapshot["rate_limit"]
            prepaid = _budget_number(data["prepaid_balance_usd"])
            used = _budget_number(data["daily_used_usd"])
            remaining = _budget_number(data["daily_remaining_usd"])
            costs = data["endpoint_costs_usd"]
            if prepaid:
                raise ProviderError("prepaid_key_not_allowed")
            self.budget = {"remaining": min(Decimal("0.10"), remaining, max(Decimal("0"), Decimal("1") - used)),
                           "list": _budget_number(costs["list"]), "search": _budget_number(costs["search"])}
        except (ValueError, TypeError, KeyError, InvalidOperation):
            raise ProviderError("unverified_free_budget") from None

    def institutions(self, name):
        return self._collection("institutions", {"search": name},
                                select="id,display_name", kind="search", max_pages=1)

    def works(self, query, *, max_pages):
        kind = "search" if "search" in query or "display_name.search" in str(query.get("filter", "")) else "list"
        return self._collection("works", query, select=SELECT, kind=kind, max_pages=max_pages)

    def _collection(self, route, query, *, select, kind, max_pages):
        self._budget()
        cursor = "*"
        rows = []
        for _ in range(max_pages):
            # Reserve for all retry attempts, even if the response was never received.
            cost = self.budget[kind] * 3
            if self.budget["remaining"] < cost:
                raise ProviderError("free_budget_guard")
            self.budget["remaining"] -= cost
            params = {**query, "select": select, "per_page": 100, "cursor": cursor}
            payload = self._request(route, params)
            found = payload.get("results")
            meta = payload.get("meta")
            if not isinstance(found, list) or not isinstance(meta, dict):
                raise ProviderError("unexpected_works_response")
            rows.extend(found)
            next_cursor = meta.get("next_cursor")
            count = meta.get("count")
            if not found or not next_cursor or (type(count) is int and len(rows) >= count):
                return rows, True
            if not self.key:
                return rows, False
            if not isinstance(next_cursor, str) or next_cursor == cursor or len(next_cursor) > 4096:
                raise ProviderError("invalid_cursor")
            cursor = next_cursor
        return rows, False


@dataclass(frozen=True)
class InstitutionIndex:
    by_provider: dict
    by_alias: dict
    by_slug: dict
    by_github: dict
    registry_sha256: str | None = None


def hydrate_institutions(rows, client, cache, *, max_lookups=None, registry_sha256=None):
    """Cache by exact search name so partial batches resume without duplicate requests."""
    history = json.loads(cache.read_bytes()) if cache.is_file() else {}
    if not isinstance(history, dict):
        raise ValueError("Invalid institution hydration cache")
    proposals, counts = {}, Counter()
    pinned = indexes(rows)[0]
    for row in rows:
        if row.openalex_ids or not row.openalex_display_names:
            continue
        for name in row.openalex_display_names:
            key = sha256(_canonical(["v2-name", row.institution_id, normalize_label(name)]).encode()).hexdigest()
            if key not in history:
                if max_lookups is not None and counts["lookups"] >= max_lookups:
                    counts["deferred"] += 1
                    continue
                counts["lookups"] += 1
                try:
                    found, done = client.institutions(name)
                except ProviderError as error:
                    counts[str(error)] += 1
                    counts["deferred"] += 1
                    if str(error) in {"request_limit", "free_budget_guard", "daily_budget", "http_401", "http_403"}:
                        max_lookups = counts["lookups"]
                    continue
                if not done:
                    counts["deferred"] += 1
                    continue
                exact = {pid for item in found if isinstance(item, dict) and isinstance(item.get("display_name"), str)
                         and normalize_label(item["display_name"]) == normalize_label(name)
                         and (pid := provider_id(item.get("id")))}
                history[key] = next(iter(exact)) if len(exact) == 1 else None
            else:
                counts["cache_hits"] += 1
            pid = history[key]
            if pid is not None and provider_id(pid) != pid:
                raise ValueError("Invalid cached OpenAlex institution ID")
            if pid is None:
                counts["unresolved_or_conflicting"] += 1
                continue
            proposals.setdefault(pid, set()).add(row.institution_id)
    hydrated = {}
    for pid, slugs in sorted(proposals.items()):
        if len(slugs) != 1 or pid in pinned:
            counts["unresolved_or_conflicting"] += 1
            continue
        hydrated.setdefault(next(iter(slugs)), []).append(pid)
    counts["resolved"] = len(hydrated)
    counts["resolved_provider_ids"] = sum(len(v) for v in hydrated.values())
    # Atomic write; no provider body or key is stored.
    cache.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=cache.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            out.write(_canonical(history) + "\n")
            out.flush()
            os.fsync(out.fileno())
            temporary.replace(cache)
        finally:
            temporary.unlink(missing_ok=True)
    by_provider, by_name, by_slug, _ = indexes(rows, hydrated)
    return InstitutionIndex(by_provider, by_name, by_slug, github_index(rows), registry_sha256), dict(counts)


def _institutions(work, frontier):
    result = {}
    current = isinstance(frontier, InstitutionIndex)
    for author in work.get("authorships") or []:
        if not isinstance(author, dict):
            continue
        for item in author.get("institutions") or []:
            if not isinstance(item, dict):
                continue
            iid = provider_id(item.get("id"))
            name = item.get("display_name") or ""
            name = name if isinstance(name, str) else ""
            if current:
                org = frontier.by_provider.get(iid) or frontier.by_alias.get(normalize_label(name))
                label = org.label if org and org.tier == FLAGSHIP else None
                institution_id = org.institution_id if org else iid
            else:
                ids, aliases = frontier
                label = ids.get(iid) or aliases.get(normalize_label(name))
                institution_id = iid
            if institution_id is None:
                continue
            result[iid or institution_id] = {
                "id": iid, "institution_id": institution_id, "display_name": name,
                "type": item.get("type"), "frontier": bool(label), "frontier_label": label,
            }
        if current:
            for text in author.get("raw_affiliation_strings") or []:
                for org in matches_affiliation(text, frontier.by_slug.values()):
                    if not any(r["institution_id"] == org.institution_id for r in result.values()):
                        result[org.institution_id] = {
                            "id": None, "institution_id": org.institution_id, "display_name": org.label,
                            "type": None, "frontier": org.tier == FLAGSHIP,
                            "frontier_label": org.label if org.tier == FLAGSHIP else None,
                        }
    explicit = {r["institution_id"] for key, r in result.items() if key.startswith("I")}
    return [result[k] for k in sorted(result) if k.startswith("I") or k not in explicit]


def _counts(work, observed_at):
    vals = work.get("counts_by_year")
    if not isinstance(vals, list):
        return None
    rows = {}
    for row in vals:
        if not isinstance(row, dict):
            return None
        year, value = row.get("year"), row.get("cited_by_count")
        if (type(year) is not int or type(value) is not int or value < 0 or
                not 1500 <= year <= int(observed_at[:4]) or year in rows):
            return None
        rows[year] = value
    return [{"year": y, "cited_by_count": rows[y]} for y in sorted(rows)]


def enrich(paper, work, strategy, frontier, *, observed_at):
    source = work.get("primary_location") or {}
    locations, links = _locations(work), set()
    for field in (paper.get("abstract"), paper.get("title")):
        if isinstance(field, str):
            links.update(m.rstrip(".,") for m in CODE.findall(field))
    for loc in locations:
        for field in ("landing_page_url", "pdf_url"):
            url = loc.get(field)
            if isinstance(url, str) and CODE.fullmatch(url):
                links.add(url)
    referenced = work.get("referenced_works_count")
    institutions = _institutions(work, frontier)
    owners = frontier.by_github if isinstance(frontier, InstitutionIndex) else {}
    repo_institutions = {slug for link in links if (url := urlsplit(link)).hostname in {"github.com", "www.github.com"}
                         for slug in owners.get(url.path.split("/")[1].casefold(), ())}
    return {
        "arxiv_id": _aid(paper.get("arxiv_id")), "arxiv_version": paper.get("version"),
        "openalex_id": work["id"].split("/")[-1], "match_strategy": strategy,
        "doi": _doi(work.get("doi")) or None, "observed_at": observed_at,
        "counts_by_year": _counts(work, observed_at), "institutions": institutions,
        "institution_ids": sorted({row["institution_id"] for row in institutions}),
        "code_repository_institution_ids": sorted(repo_institutions),
        **({"institution_registry_sha256": frontier.registry_sha256}
           if isinstance(frontier, InstitutionIndex) and frontier.registry_sha256 else {}),
        "primary_location": {k: source.get(k) for k in ("landing_page_url", "pdf_url", "is_oa", "version")},
        "referenced_works_count": referenced if type(referenced) is int and referenced >= 0 else None,
        "code_links": sorted(links), "code_link_scope": "paper_abstract_or_openalex_location",
    }


def read_jsonl(path):
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        return [json.loads(line) for line in stream if line.strip()]


def write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temporary = Path(out.name)
        try:
            for item in rows:
                out.write(_canonical(item) + "\n")
            out.flush()
            os.fsync(out.fileno())
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def ingest(papers, prior, frontier, client, *, since, until, max_pages=2,
           refresh_after_days=28, now=_now, institution_ids=()):
    selected_ids = sorted(set(institution_ids))
    if any(provider_id(code) != code for code in selected_ids) or len(selected_ids) > 100:
        raise ValueError("Expected up to 100 canonical OpenAlex institution IDs")
    cohort = "institutions.id:" + "|".join(selected_ids) if selected_ids else ""

    def queries(params):
        if not cohort:
            return params
        return {**params, "filter": ",".join(filter(None, (params.get("filter"), cohort)))}

    observed_at = now()
    stale = date.fromisoformat(observed_at[:10]) - timedelta(days=refresh_after_days)
    latest = {}
    for item in prior:
        aid = item.get("arxiv_id")
        if aid not in latest or item["observed_at"] > latest[aid]["observed_at"]:
            latest[aid] = item
    eligible = {}
    for item in sorted(papers, key=lambda x: str(x.get("updated_at") or "")):
        day, aid = item.get("published_v1_date"), _aid(item.get("arxiv_id"))
        if aid and isinstance(day, str) and DATE.fullmatch(day) and str(since) <= day <= str(until):
            eligible[aid] = item
    titles = Counter(_title(p.get("title")) for p in eligible.values())
    pending = [p for aid, p in sorted(eligible.items()) if aid not in latest or
               latest[aid]["observed_at"][:10] <= str(stale) or
               latest[aid].get("arxiv_version") != p.get("version")
               or (isinstance(frontier, InstitutionIndex) and frontier.registry_sha256 is not None
                   and latest[aid].get("institution_registry_sha256") != frontier.registry_sha256)]
    result, counters = list(prior), Counter()
    stop = None
    unresolved = []
    try:
        for offset in range(0, len(pending), BATCH):
            group = pending[offset:offset + BATCH]
            ids = sorted({x for p in group for x in {_doi(p.get("doi")), "10.48550/arxiv." + _aid(p["arxiv_id"])} if x})
            fetched, complete = client.works(queries({"filter": "doi:" + "|".join("https://doi.org/" + d for d in ids)}), max_pages=max_pages)
            if not complete:
                counters["truncated_queries"] += 1
            for paper in group:
                work, strategy = match_work(paper, fetched, title_unique=False)
                if work and complete:
                    result.append(enrich(paper, work, strategy, frontier, observed_at=now()))
                    counters[strategy] += 1
                elif strategy == "unmatched":
                    unresolved.append(paper)
                else:
                    counters[strategy if strategy != "arxiv_id" and strategy != "doi" else "truncated"] += 1
        for paper in unresolved:
            title = _title(paper.get("title"))
            if titles[title] != 1 or len(title) < 20 or len(title.split()) < 4 or len(title) > 350:
                counters["unmatched"] += 1
                continue
            found, complete = client.works(queries({"search": '"' + title + '"'}), max_pages=max_pages)
            if not complete:
                counters["truncated_queries"] += 1
                continue
            work, strategy = match_work(paper, found, title_unique=True)
            counters[strategy] += 1
            if work:
                result.append(enrich(paper, work, strategy, frontier, observed_at=now()))
    except ProviderError as exc:
        stop = str(exc)
    dedupe = {(r["arxiv_id"], r["observed_at"], r["openalex_id"]): r for r in result}
    return [dedupe[k] for k in sorted(dedupe)], {
        "eligible": len(eligible), "pending": len(pending), "observations": len(dedupe),
        "counts": dict(counters), "requests": client.requests,
        "stopped": stop, "complete": not stop and not counters["truncated_queries"],
    }


def _in_cache(path):
    if not path.resolve().is_relative_to(CACHE.resolve()):
        raise ValueError("Enrichment output must stay inside .cache/signal_layer")
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=CACHE / "arxiv.jsonl")
    parser.add_argument("--output", type=Path, default=CACHE / "openalex.jsonl")
    parser.add_argument("--institutions", type=Path, default=ROOT / INSTITUTION_PATH)
    parser.add_argument("--institution", action="append", default=[],
                        help="optional canonical institution slug; writes a separate cohort cache")
    parser.add_argument("--since", type=date.fromisoformat, default=date.min)
    parser.add_argument("--until", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    parser.add_argument("--max-institution-lookups", type=int, default=12)
    parser.add_argument("--max-requests", type=int, default=120)
    parser.add_argument("--max-pages", type=int, default=2)
    parser.add_argument("--refresh-after-days", type=int, default=28)
    args = parser.parse_args(argv)
    if not args.since <= args.until or not 1 <= args.max_requests <= 2000 or not 1 <= args.max_pages <= 10:
        parser.error("invalid date window or request/page bound")
    if not 0 <= args.max_institution_lookups <= 150:
        parser.error("invalid institution hydration limit")
    if not 0 <= args.refresh_after_days <= 365:
        parser.error("invalid refresh interval")
    _in_cache(args.output)
    if not args.input.is_file():
        parser.error("first collect arXiv observations")
    cli = Client(api_key=os.environ.get("OPENALEX_API_KEY"), mailto=os.environ.get("OPENALEX_MAILTO"),
                 max_requests=args.max_requests)
    if args.institution and args.output.resolve() == (CACHE / "openalex.jsonl").resolve():
        parser.error("--institution requires a separate --output within .cache/signal_layer")
    cache = _in_cache(CACHE / "institution_id_cache.json")
    # Leave request capacity for exact DOI matches, even with bounded retries.
    allowance = min(args.max_institution_lookups, max(0, (args.max_requests - 2) // 4))
    registry_hash = sha256(args.institutions.read_bytes()).hexdigest()
    frontier, hydration = hydrate_institutions(load_institutions(args.institutions), cli, cache, max_lookups=allowance,
                                               registry_sha256=registry_hash)
    ids = {slug: [code for code, org in frontier.by_provider.items() if org.institution_id == slug]
           for slug in args.institution}
    if any(not values for values in ids.values()):
        parser.error("institution filter requires a pinned or resolved OpenAlex ID")
    cohort = sorted({code for values in ids.values() for code in values})
    prior = read_jsonl(args.output)
    if any(row.get("institution_scope", []) != cohort for row in prior):
        parser.error("output already contains observations from a different institution scope")
    output, summary = ingest(read_jsonl(args.input), prior, frontier, cli,
                             since=args.since, until=args.until, max_pages=args.max_pages,
                             refresh_after_days=args.refresh_after_days, institution_ids=cohort)
    summary["institution_hydration"] = hydration
    write_jsonl(args.output, ({**row, "institution_scope": cohort} for row in output) if cohort else output)
    print(_canonical(summary), file=sys.stdout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
