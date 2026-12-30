"""Rate-limited arXiv Atom collector. Raw metadata and resume pages stay in the cold cache."""

from argparse import ArgumentParser
from calendar import monthrange
from collections import Counter, deque
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import fcntl
from hashlib import sha256
import json
import re
from pathlib import Path
import tempfile
import time
from typing import NamedTuple
import unicodedata
from uuid import uuid4
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

from analytics.extraction.taxonomy import load_taxonomy

ROOT = Path(__file__).resolve().parents[2]
TAXONOMY = Path("data/taxonomy/seed_taxonomy.yaml")
CACHE = Path(".cache/signal_layer")
API = "https://export.arxiv.org/api/query"
CATEGORIES = ("cs.CL", "cs.LG", "cs.AI", "cs.DC", "cs.PF", "cs.AR")
PAGE_SIZE = 180
SPLIT_AT = 950
MAX_BODY = 12_000_000
MIN_INTERVAL = 3.0
MAX_PAUSE = 120
NS = {"a": "http://www.w3.org/2005/Atom", "o": "http://a9.com/-/spec/opensearch/1.1/",
      "arxiv": "http://arxiv.org/schemas/atom"}
PAPER_ID = re.compile(r"(?P<id>\d{4}\.\d{4,5}|[a-zA-Z][a-zA-Z.\-]*/\d{7})v(?P<version>[1-9]\d*)")
DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+", re.I)
DOMAINS = ("data", "algorithm", "infrastructure", "evaluation")


class ArxivError(RuntimeError):
    """Unusable API data; do not silently interpret it as an empty corpus."""


class RequestLimit(ArxivError):
    """The selected run's network request budget was used."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _now():
    return datetime.now(timezone.utc)


def _utc(value):
    z = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if z.tzinfo is None:
        raise ValueError("A UTC offset is required")
    return z.astimezone(timezone.utc)


def _stamp(value):
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        pending = Path(handle.name)
        try:
            handle.write(data)
            handle.flush()
            pending.replace(path)
        finally:
            pending.unlink(missing_ok=True)


def _term(value):
    term = " ".join(re.findall(r"[\w]+", unicodedata.normalize("NFKC", value).replace("_", " ")))
    if not term or len(term) > 120:
        raise ValueError("Unusable taxonomy phrase")
    return term


def query_batches(taxonomy, *, max_terms=10):
    """One canonical search term per concept plus specific long aliases, no short tokens."""
    if not 1 <= max_terms <= 20:
        raise ValueError("Invalid phrase count per query")
    batches = {domain: [] for domain in DOMAINS}
    seen = {domain: set() for domain in DOMAINS}
    for concept in sorted(taxonomy["concepts"], key=lambda row: row["concept_id"]):
        domain = concept["domains"][0]
        canonical = _term(concept["canonical_name"])
        aliases = [_term(alias) for alias in concept["aliases"]]
        terms = [canonical, *(alias for alias in aliases if len(alias) > 8 and " " in alias)][:3]
        for phrase in terms:
            clause = f'(ti:"{phrase}" OR abs:"{phrase}")'
            if clause.casefold() not in seen[domain]:
                seen[domain].add(clause.casefold())
                batches[domain].append(clause)
    return [(domain, " OR ".join(clauses[i:i + max_terms]))
            for domain, clauses in batches.items() for i in range(0, len(clauses), max_terms)]


def search_expression(phrases, since, until):
    classes = " OR ".join(f"cat:{value}" for value in CATEGORIES)
    return (f"({classes}) AND ({phrases}) AND "
            f"submittedDate:[{since:%Y%m%d}0000 TO {until:%Y%m%d}2359]")


def _identity(value):
    parts = urlsplit(value)
    if (parts.scheme not in {"https", "http"} or parts.netloc not in {"arxiv.org", "www.arxiv.org",
            "export.arxiv.org"} or not parts.path.startswith("/abs/") or parts.query or parts.fragment):
        raise ValueError("Invalid arXiv feed identifier")
    match = PAPER_ID.fullmatch(parts.path[5:])
    if match is None:
        raise ValueError("Versioned arXiv identifier is required")
    return match["id"], int(match["version"])


def _plain(node, limit):
    value = " ".join("".join(node.itertext()).split()) if node is not None else ""
    if not value or len(value) > limit:
        raise ValueError("Missing or oversized descriptive metadata")
    return value


def parse_feed(raw, retrieved_at, since, until):
    if len(raw) > MAX_BODY or re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", raw, re.I):
        raise ArxivError("Unexpected arXiv XML payload")
    try:
        feed = ElementTree.fromstring(raw)
        if feed.tag != "{" + NS["a"] + "}feed":
            raise ValueError("Not an Atom feed")
        total = int(feed.findtext("o:totalResults", namespaces=NS))
        start = int(feed.findtext("o:startIndex", namespaces=NS))
        if total < 0 or start < 0:
            raise ValueError("Invalid OpenSearch pagination")
    except (ElementTree.ParseError, ValueError, TypeError) as exc:
        raise ArxivError("Invalid arXiv Atom response") from exc
    entries = feed.findall("a:entry", NS)
    rows = []
    for entry in entries:
        raw_id = entry.findtext("a:id", default="", namespaces=NS)
        if "/api/errors" in raw_id or entry.findtext("a:title", namespaces=NS) == "Error":
            raise ArxivError("arXiv returned an Atom error")
        try:
            aid, version = _identity(raw_id)
            published = _utc(entry.findtext("a:published", default="", namespaces=NS))
            updated = _utc(entry.findtext("a:updated", default="", namespaces=NS))
            if not since <= published.date() <= until or not published <= updated <= retrieved_at:
                continue
            cats = sorted({cat.attrib.get("term", "") for cat in entry.findall("a:category", NS)
                           if re.fullmatch(r"[A-Za-z][A-Za-z.-]{1,30}", cat.attrib.get("term", ""))})
            if not set(cats).intersection(CATEGORIES):
                continue
            title = _plain(entry.find("a:title", NS), 1000)
            abstract = _plain(entry.find("a:summary", NS), 14_000)
            doi = entry.findtext("arxiv:doi", default="", namespaces=NS).strip().lower()
            doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi)
            rows.append({
                "arxiv_id": aid, "title": title, "abstract": abstract,
                "published_v1_date": published.date().isoformat(), "updated_at": _stamp(updated),
                "observed_at": _stamp(retrieved_at), "version": version,
                "url": f"https://arxiv.org/abs/{aid}v{version}", "doi": doi if DOI.fullmatch(doi) else None,
                "categories": cats,
            })
        except (ValueError, OverflowError):
            continue
    return {"total": total, "start": start, "received": len(entries), "rows": rows}


def _fetch(expression, offset, page_size):
    params = urlencode({"search_query": expression, "start": offset, "max_results": page_size,
                        "sortBy": "submittedDate", "sortOrder": "descending"})
    request = Request(f"{API}?{params}", headers={
        "Accept": "application/atom+xml", "User-Agent": "EvidenceAtlas/1.0 (github.com/joe1chief/awesome-llm-tech-reports)"
    })
    with build_opener(_NoRedirect()).open(request, timeout=40) as response:
        return response.read(MAX_BODY + 1)


def _retry_delay(value: str, now: float, fallback: float) -> float:
    if not value:
        return fallback
    try:
        if value.isascii() and value.isdigit():
            return int(value)
        stamp = parsedate_to_datetime(value)
        if stamp.tzinfo is not None and stamp.timestamp() > now:
            return stamp.timestamp() - now
    except (ValueError, TypeError, OverflowError):
        pass
    return fallback


class Requester:
    def __init__(self, maximum, rate_file, *, fetch=_fetch, sleep=time.sleep, wall=time.time,
                 interval=MIN_INTERVAL, deadline=None):
        self.maximum = maximum
        self.rate_file = rate_file
        self.cooldown = rate_file.with_suffix(".retry")
        self.interval = max(MIN_INTERVAL, interval)
        self.deadline = deadline
        self.fetch, self.sleep, self.wall = fetch, sleep, wall
        self.attempts = 0
        self.limited = 0
        self.retry_at = 0.0

    def _wait(self) -> None:
        now = self.wall()
        delay = 0.0
        try:
            if self.rate_file.is_file():
                elapsed = now - float(self.rate_file.read_text(encoding="utf-8"))
                if not -60 <= elapsed < float("inf"):
                    raise ValueError
                delay = max(0, self.interval - elapsed)
            if self.cooldown.is_file():
                self.retry_at = float(self.cooldown.read_text(encoding="utf-8"))
                if not 0 <= self.retry_at < float("inf"):
                    raise ValueError
                delay = max(delay, self.retry_at - now)
        except ValueError:
            raise ArxivError("Invalid or future arXiv rate-limit receipt") from None
        if delay > MAX_PAUSE:
            raise ArxivError("arXiv retry deferred by server")
        if self.deadline is not None and now + delay >= self.deadline:
            raise RequestLimit("Collection time budget reached")
        if delay:
            self.sleep(delay)

    def page(self, expression, offset, size):
        for retry in range(4):
            if self.attempts >= self.maximum:
                raise RequestLimit("Request cap reached")
            self._wait()
            _write(self.rate_file, str(self.wall()))
            self.attempts += 1
            pause = MIN_INTERVAL * (2 ** retry)
            try:
                return self.fetch(expression, offset, size)
            except HTTPError as exc:
                code = exc.code
                retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                exc.close()
                if code not in {408, 429, 500, 502, 503, 504}:
                    raise ArxivError(f"arXiv HTTP {code}") from None
                if code == 429:
                    self.limited += 1
                fallback = min(MAX_PAUSE, 30 * 2**retry) if code == 429 else pause
                pause = max(pause, _retry_delay(retry_after, self.wall(), fallback))
                self.retry_at = self.wall() + pause
                _write(self.cooldown, str(self.retry_at))
                if pause > MAX_PAUSE or retry == 3 or self.attempts >= self.maximum:
                    raise ArxivError(f"arXiv HTTP {code}") from None
            except (URLError, TimeoutError, OSError):
                if retry == 3:
                    raise ArxivError("arXiv transport retry limit reached") from None
                if self.attempts < self.maximum:
                    self.sleep(pause)
        raise AssertionError("Unreachable retry state")


def _cold_path(root, path):
    resolved = path.resolve()
    cold = (root / CACHE).resolve()
    if not cold.is_relative_to(root.resolve()) or not resolved.is_relative_to(cold):
        raise ValueError("Raw arXiv output must be beneath .cache/signal_layer/")
    if resolved.suffix != ".jsonl":
        raise ValueError("ArXiv output must have a .jsonl suffix")
    return resolved


def _merge_record(index, row):
    previous = index.get(row["arxiv_id"])
    if previous and previous["published_v1_date"] != row["published_v1_date"]:
        raise ArxivError("Conflicting arXiv first-version dates")
    # Retain the earliest confirmed observation only for identical metadata.
    prior_key = (previous["version"], previous["updated_at"]) if previous else None
    next_key = (row["version"], row["updated_at"])
    if prior_key is not None and prior_key > next_key:
        return
    if prior_key == next_key and previous["observed_at"] <= row["observed_at"]:
        if all(previous[key] == value for key, value in row.items() if key != "observed_at"):
            return
        if previous["observed_at"] == row["observed_at"]:
            raise ArxivError("Conflicting arXiv page metadata at identical observation times")
    index[row["arxiv_id"]] = row


def _page_record(data, query, offset, page_size):
    if (data["schema_version"] != 1 or data["query"] != query or data["start"] != offset
            or not 0 <= data["received"] <= page_size or data["received"] < len(data["rows"])
            or data["total"] < 0 or (not data["received"] and data["total"] > offset)
            or (data["received"] and data["total"] < offset + data["received"])):
        raise ArxivError("ArXiv page receipt or pagination mismatch")
    return data


def _query_token(query, offset, page_size):
    return sha256(_canonical([2, query, offset, page_size]).encode()).hexdigest()


def _next_pages(domain, phrases, lo, hi, offset, data):
    if data["total"] > SPLIT_AT and lo < hi and offset == 0:
        half = lo + (hi - lo) // 2
        return [(domain, phrases, half + timedelta(days=1), hi, 0),
                (domain, phrases, lo, half, 0)]
    if offset + data["received"] < data["total"]:
        if offset + data["received"] >= 30_000:
            raise ArxivError("Single-day query exceeds the arXiv pagination cap")
        return [(domain, phrases, lo, hi, offset + data["received"])]
    return []


def _prior_receipt(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _checkpoint(output: Path, key: str | None) -> Path:
    if key is None:
        return output.with_suffix(".receipt.json")
    if key not in {"14d", "36m", "history"}:
        raise ValueError("Unexpected arXiv resume key")
    return output.with_suffix(f".{key}.receipt.json")


def _resume_receipt(output: Path, key: str | None) -> dict:
    return _prior_receipt(_checkpoint(output, key)) or _prior_receipt(_checkpoint(output, None))


def _scope(root, since, until, page_size, resume_key):
    return {"since": since.isoformat(), "until": until.isoformat(),
            "taxonomy_sha256": sha256((root / TAXONOMY).read_bytes()).hexdigest(),
            "page_size": page_size, "resume_key": resume_key}


def resumed_window(root, output, since, until, page_size, resume_key):
    """Resume the exact incomplete window of the same workflow scope, not today's offsets."""
    prior = _resume_receipt(output, resume_key)
    if not resume_key or prior.get("schema_version") != 2 or prior.get("status") != "partial":
        return since, until
    try:
        lo, hi = date.fromisoformat(prior["since"]), date.fromisoformat(prior["until"])
    except (KeyError, TypeError, ValueError):
        return since, until
    if (lo <= hi <= until and (hi - lo).days <= 1100 and
            all(prior.get(k) == v for k, v in _scope(root, lo, hi, page_size, resume_key).items())):
        return lo, hi
    return since, until


def _complete_cached_root(memo, task, page_size, epoch):
    """A closed root is reusable only when every one of its pages belongs to its recorded collection."""
    todo = deque([task])
    pages = {}
    totals = {}
    try:
        while todo:
            domain, phrases, lo, hi, offset = todo.popleft()
            query = search_expression(phrases, lo, hi)
            token = _query_token(query, offset, page_size)
            data = _page_record(json.loads((memo / f"{token}.json").read_text(encoding="utf-8")),
                                query, offset, page_size)
            if data.get("collection_id") != epoch or totals.setdefault(query, data["total"]) != data["total"]:
                return {}
            pages[token] = data
            todo.extend(_next_pages(domain, phrases, lo, hi, offset, data))
    except (OSError, ValueError, KeyError, TypeError, ArxivError):
        return {}
    return pages


class HistoryTarget(NamedTuple):
    since: date
    until: date
    oldest: date
    papers: int

    @classmethod
    def published(cls, root: Path) -> "HistoryTarget":
        coverage = json.loads((root / "data/signals/crossing_watchlist.json").read_bytes())["coverage"]
        oldest = date.fromisoformat(coverage["oldest_v1"])
        since = min(oldest, date.fromisoformat(coverage["since"]))
        until = date.fromisoformat(coverage["until"])
        if not since <= oldest <= until or type(coverage["arxiv_papers"]) is not int or coverage["arxiv_papers"] < 1:
            raise ValueError("Invalid published arXiv coverage")
        return cls(since, until, oldest, coverage["arxiv_papers"])

    def coverage(self, index: dict) -> dict:
        dates = [row["published_v1_date"] for row in index.values()]
        oldest = min(dates, default=None)
        cutoff = self.until.isoformat()
        count = sum(d <= cutoff for d in dates)
        return {"required_papers": self.papers, "required_oldest": self.oldest.isoformat(),
                "historical_papers": count, "oldest_v1": oldest,
                "ready": count >= self.papers and oldest is not None and oldest <= self.oldest.isoformat()}


def _history_queries(batches: list, since: date, until: date) -> list:
    spans = []
    while since <= until:
        end = min(since + timedelta(days=182), until)
        spans.append((since, end))
        since = end + timedelta(days=1)
    return [(domain, phrase, *spans[(i + shift) % len(spans)], 0)
            for shift in range(len(spans)) for i, (domain, phrase) in enumerate(batches)]


def _restore_table(output: Path, index: dict) -> int:
    table = output.with_suffix(".parquet")
    if not table.is_file():
        return 0
    import polars as pl

    count = len(index)
    for key, stamp, payload in pl.read_parquet(table, columns=["source_id", "observed_at", "payload_json"]).iter_rows():
        row = json.loads(payload)
        if row["arxiv_id"] != key or row["observed_at"] != stamp:
            raise ArxivError("Inconsistent arXiv backup record")
        _merge_record(index, row)
    return len(index) - count


def collect(root, output, since, until, *, max_requests, page_size=PAGE_SIZE, fetch=_fetch,
            clock=_now, sleep=time.sleep, wall=time.time, resume_key=None, history: HistoryTarget | None = None):
    """Reuse closed query roots; restart incomplete roots to avoid mixing mutable pagination."""
    if since > until or until > clock().date() or (not history and (until - since).days > 1100):
        raise ValueError("Expected a past UTC date window of up to 36 months")
    if not 1 <= page_size <= 500 or not (0 if history else 1) <= max_requests <= 1000:
        raise ValueError("Invalid arXiv request or page limits")
    if (resume_key == "history") != bool(history) or (history and (since, until) != (history.since, history.until)):
        raise ValueError("Expected the published window for history recovery")
    root = Path(root).resolve()
    output = _cold_path(root, Path(output))
    cold = root / CACHE
    cold.mkdir(parents=True, exist_ok=True)
    batches = query_batches(load_taxonomy(root / TAXONOMY))
    scope = _scope(root, since, until, page_size, resume_key)
    queries = (_history_queries(batches, since, until) if history else
               [(d, q, since, until, 0) for d, q in batches])
    tasks = deque((i, *q) for i, q in enumerate(queries))
    memo = cold / "arxiv-pages"
    memo.mkdir(exist_ok=True)
    if not memo.resolve().is_relative_to(cold.resolve()):
        raise ValueError("ArXiv page cache escapes .cache/signal_layer")
    index = {}
    counters = Counter()
    error = None
    rq = Requester(max_requests, cold / "arxiv-last-request.txt", fetch=fetch, sleep=sleep, wall=wall,
                   interval=6 if resume_key else MIN_INTERVAL, deadline=wall() + 600 if resume_key else None)
    epoch = uuid4().hex
    pending = Counter(i for i, *_ in tasks)
    finished = {}
    cached = {}
    totals = {}
    with (cold / "arxiv-single-connection.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ArxivError("Another arXiv collector is already running") from None
        checkpoint = _checkpoint(output, resume_key)
        latest = _checkpoint(output, None)
        previous = _prior_receipt(latest)
        if previous.get("schema_version") == 2 and previous.get("resume_key") in ("14d", "36m"):
            legacy = _checkpoint(output, previous["resume_key"])
            if not legacy.exists():
                _write(legacy, _canonical(previous) + "\n")
        prior = _resume_receipt(output, resume_key)
        prior_roots = prior.get("completed_root_batches")
        if (isinstance(prior_roots, dict) and prior.get("schema_version") == 2 and
                all(prior.get(k) == v for k, v in scope.items())):
            for i, *task in tasks:
                claimed_epoch = prior_roots.get(str(i))
                if isinstance(claimed_epoch, str) and re.fullmatch(r"[0-9a-f]{32}", claimed_epoch):
                    pages = _complete_cached_root(memo, task, page_size, claimed_epoch)
                    if pages:
                        cached[i] = pages
        # Settle all validated closed roots before any failing network request.
        # Otherwise a new partial receipt can forget a previously completed later root.
        tasks = deque(sorted(tasks, key=lambda task: task[0] not in cached))
        if output.is_file():
            for line in output.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    _merge_record(index, json.loads(line))
        restored = _restore_table(output, index) if history and not history.coverage(index)["ready"] else 0
        stop = None
        while tasks:
            if history and tasks[0][0] not in cached and history.coverage(index)["ready"]:
                stop = "coverage_restored"
                break
            i, domain, phrases, lo, hi, offset = tasks.popleft()
            query = search_expression(phrases, lo, hi)
            token = _query_token(query, offset, page_size)
            receipt = memo / f"{token}.json"
            try:
                if i in cached:
                    data = cached[i][token]
                    counters["cache_hits"] += 1
                else:
                    raw = rq.page(query, offset, page_size)
                    now = clock()
                    data = {"schema_version": 1, "query": query, "retrieved_at": _stamp(now),
                            "collection_id": epoch, **parse_feed(raw, now, lo, hi)}
                    _page_record(data, query, offset, page_size)
                    if totals.setdefault(query, data["total"]) != data["total"]:
                        raise ArxivError("arXiv result count changed during pagination; restart this query")
                    _write(receipt, _canonical(data) + "\n")
                counters["received"] += data["received"]
                counters["rejected"] += data["received"] - len(data["rows"])
                for row in data["rows"]:
                    _merge_record(index, row)
                next_pages = _next_pages(domain, phrases, lo, hi, offset, data)
                pending[i] += len(next_pages) - 1
                if i in cached or resume_key in ("history", "36m"):
                    tasks.extendleft((i, *page) for page in reversed(next_pages))
                else:
                    tasks.extend((i, *page) for page in next_pages)
                if len(next_pages) == 2:
                    counters["split"] += 1
                if not next_pages:
                    counters["completed_leaves"] += 1
                if pending[i] == 0:
                    finished[str(i)] = data["collection_id"]
                    if resume_key and i not in cached:
                        _write(checkpoint, _canonical({"schema_version": 2, **scope, "status": "partial",
                                                       "completed_root_batches": finished}) + "\n")
            except RequestLimit as exc:
                tasks.appendleft((i, domain, phrases, lo, hi, offset))
                stop = str(exc)
                break
            except ArxivError as exc:
                tasks.appendleft((i, domain, phrases, lo, hi, offset))
                error = str(exc)
                break
        _write(output, "".join(_canonical(index[key]) + "\n" for key in sorted(index)))
        run = {
            "schema_version": 2, "status": "partial" if tasks else "complete", "error": error,
            **scope, "observed_at": _stamp(clock()),
            "requests": rq.attempts, "phrase_batches": len(queries),
            "completed_queries": len(finished), "pending_queries": len(queries) - len(finished),
            "rate_limited": rq.limited, "stop": stop,
            "retry_at": rq.retry_at if rq.retry_at > wall() else None,
            "completed_root_batches": finished, "pending_tasks": len(tasks),
            "completed_leaf_queries": counters["completed_leaves"],
            "split_queries": counters["split"], "results_received": counters["received"],
            "results_rejected": counters["rejected"], "cached_pages_reused": counters["cache_hits"],
            "papers_in_window": sum(since.isoformat() <= row["published_v1_date"] <= until.isoformat()
                                     for row in index.values()),
            "total_cached_papers": len(index), "categories": list(CATEGORIES),
        }
        if history:
            run["history"] = {**history.coverage(index), "restored_from_table": restored}
        _write(checkpoint, _canonical(run) + "\n")
        if not history and checkpoint != latest:
            _write(latest, _canonical(run) + "\n")
        return run


def _months_before(day, months):
    n = day.year * 12 + day.month - 1 - months
    year, month = n // 12, n % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=date.fromisoformat)
    parser.add_argument("--until", type=date.fromisoformat, default=_now().date())
    parser.add_argument("--catalog-root", type=Path, default=ROOT)
    parser.add_argument("--max-requests", type=int, default=96)
    parser.add_argument("--page-size", type=int, default=PAGE_SIZE)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--resume-key", choices=("14d", "36m"))
    parser.add_argument("--recover-history", action="store_true")
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    root = args.catalog_root.resolve()
    output = args.output or CACHE / "arxiv.jsonl"
    if not output.is_absolute():
        output = root / output
    try:
        history = None
        if args.recover_history:
            if args.resume_key or args.require_complete or args.since or args.output:
                parser.error("History recovery uses the published window and the shared arXiv cache")
            history = HistoryTarget.published(root)
            since, until = history.since, history.until
            args.resume_key = "history"
        else:
            start = args.until - timedelta(days=13) if args.resume_key == "14d" else _months_before(args.until, 36)
            since, until = resumed_window(root, _cold_path(root, output),
                                          args.since or start, args.until,
                                          args.page_size, args.resume_key)
        run = collect(root, output, since, until, max_requests=args.max_requests,
                      page_size=args.page_size, resume_key=args.resume_key, history=history)
    except (ValueError, ArxivError) as exc:
        parser.exit(2, str(exc) + "\n")
    print(_canonical(run))
    if (run["error"] or (args.require_complete and run["status"] != "complete")
            or (history and not run["history"]["ready"] and run["status"] == "complete")):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
