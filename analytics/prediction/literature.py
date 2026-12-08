"""Bounded, credential-free literature metadata screening, not a novelty verdict."""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

_VERSION = "phase3-literature-1"
_ATOM = "{http://www.w3.org/2005/Atom}"
_LIMIT = 12
_INTERVALS = {"arxiv": 3.1, "openalex": 1.0}
_HOSTS = {"arxiv": "export.arxiv.org", "openalex": "api.openalex.org"}
_LAST: dict[str, float] = {}
_LOCKS = {name: threading.Lock() for name in _HOSTS}
_ARXIV_ID = re.compile(r"(?:\d{4}\.\d{4,5}|[a-z][a-z.\-]*/\d{7})(?:v\d+)?")
_OPENALEX_ID = re.compile(r"https://openalex\.org/W\d+")
_DOI = re.compile(r"(?:https?://(?:dx\.)?doi\.org/)?(10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+)", re.I)
_STOP = set("a an and are as at by can does for from how in is of on or the to using what when which with".split())


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _date(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Expected YYYY-MM-DD")
    return date.fromisoformat(value).isoformat()


def _clean(value: object) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def _doi(value: object) -> str:
    match = _DOI.fullmatch(_clean(value))
    return match.group(1).lower() if match else ""


def _tokens(value: str) -> set[str]:
    return {x for x in re.findall(r"[^\W_]+", value.casefold()) if x not in _STOP and len(x) > 1}


def _request(source: str, url: str) -> bytes:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != _HOSTS[source]:
        raise ValueError("Unexpected literature endpoint")
    with _LOCKS[source]:
        time.sleep(max(0.0, _LAST.get(source, 0.0) + _INTERVALS[source] - time.monotonic()))
        _LAST[source] = time.monotonic()
        with build_opener(_NoRedirect).open(
            Request(url, headers={"User-Agent": "Awesome-LLM-Tech-Reports literature screening/1"}),
            timeout=8,
        ) as response:
            body = response.read(512 * 1024 + 1)
    if len(body) > 512 * 1024:
        raise ValueError("Literature response exceeds limit")
    return body


def _parse_arxiv(body: bytes, as_of: str) -> list[dict]:
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)", body, flags=re.I):
        raise ValueError("No XML document type or entity declarations permitted")
    root = ET.fromstring(body)
    if root.tag != _ATOM + "feed":
        raise ValueError("Expected an Atom feed")
    papers = []
    for entry in root.findall(_ATOM + "entry"):
        ident = urlsplit(_clean(entry.findtext(_ATOM + "id")))
        arxiv_id = ident.path.removeprefix("/abs/")
        if not _ARXIV_ID.fullmatch(arxiv_id) or ident.hostname not in {"arxiv.org", "export.arxiv.org"}:
            raise ValueError("Malformed arXiv entry")
        published = _date(entry.findtext(_ATOM + "published", "")[:10])
        updated = _date(entry.findtext(_ATOM + "updated", "")[:10])
        title = _clean(entry.findtext(_ATOM + "title"))
        if not title or updated < published:
            raise ValueError("Incomplete arXiv entry")
        if published <= as_of and updated <= as_of:
            papers.append({
                "id": re.sub(r"v\d+$", "", arxiv_id),
                "title": title,
                "url": f"https://arxiv.org/abs/{arxiv_id}",
                "published_date": published,
                "source": "arxiv",
                "doi": _doi(entry.findtext("{http://arxiv.org/schemas/atom}doi")),
            })
    return papers


def _parse_openalex(body: bytes, as_of: str) -> list[dict]:
    payload = json.loads(body)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("Malformed OpenAlex response")
    papers = []
    for entry in payload["results"]:
        if not isinstance(entry, dict):
            raise ValueError("Malformed OpenAlex entry")
        ident, title = _clean(entry.get("id")), _clean(entry.get("title"))
        if not _OPENALEX_ID.fullmatch(ident) or not title:
            raise ValueError("Incomplete OpenAlex entry")
        # Exclude undated works rather than guessing their position in history.
        if not entry.get("publication_date"):
            continue
        published = _date(entry["publication_date"])
        doi = _doi(entry.get("doi"))
        if published <= as_of:
            papers.append({
                "id": ident.rsplit("/", 1)[-1],
                "title": title,
                "url": "https://doi.org/" + doi if doi else ident,
                "published_date": published,
                "source": "openalex",
                "doi": doi,
            })
    return papers


def _source_urls(facets: list[str], as_of: str) -> dict[str, str]:
    query = " AND ".join(f'all:"{facet}"' for facet in facets)
    upper = as_of.replace("-", "") + "2359"
    return {
        "arxiv": "https://export.arxiv.org/api/query?" + urlencode({
            "search_query": f"({query}) AND submittedDate:[199101010000 TO {upper}]",
            "max_results": _LIMIT, "sortBy": "relevance",
        }),
        "openalex": "https://api.openalex.org/works?" + urlencode({
            "search": " ".join(facets), "filter": "to_publication_date:" + as_of,
            "per-page": _LIMIT, "select": "id,title,doi,publication_date",
        }),
    }


def _source(root: Path, source: str, url: str, as_of: str, network: bool) -> tuple[dict, list[dict]]:
    parser = _parse_arxiv if source == "arxiv" else _parse_openalex
    key = hashlib.sha256(f"{_VERSION}\0{url}".encode()).hexdigest()
    path = root / ".cache" / "literature" / (key + ".json")
    receipt = {"endpoint": url, "status": "not_checked"}
    try:
        cached = json.loads(path.read_text(encoding="utf-8"))
        body = bytes.fromhex(cached["body_hex"])
        if hashlib.sha256(body).hexdigest() == cached["response_sha256"]:
            papers = parser(body, as_of)
            receipt.update(
                status="searched", queried_at=cached["queried_at"],
                response_sha256=cached["response_sha256"], returned_count=len(papers),
            )
            return receipt, papers
    except (OSError, KeyError, ValueError, TypeError, ET.ParseError):
        pass
    if not network:
        return receipt, []
    for attempt in range(2):
        try:
            body = _request(source, url)
            papers = parser(body, as_of)
            break
        except HTTPError as exc:
            receipt.update(status="unavailable", error=f"HTTP {exc.code}")
            # Only one bounded retry for transient server failures, not quotas/auth.
            if attempt or not 500 <= exc.code < 600:
                return receipt, []
        except (URLError, TimeoutError, OSError):
            receipt.update(status="unavailable", error="transport_failure")
            if attempt:
                return receipt, []
        except (ET.ParseError, ValueError, TypeError):
            receipt.update(status="unavailable", error="invalid_response")
            return receipt, []
    recorded = {
        "queried_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "response_sha256": hashlib.sha256(body).hexdigest(),
    }
    receipt.pop("error", None)
    receipt.update(status="searched", returned_count=len(papers), **recorded)
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
        tmp = Path(handle.name)
        try:
            json.dump(dict(recorded, body_hex=body.hex()), handle)
            handle.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)
    return receipt, papers


def _rank(papers: list[dict], facets: list[str]) -> list[dict]:
    by_key: dict[str, dict] = {}
    identity: dict[str, str] = {}
    for paper in sorted(papers, key=lambda entry: (entry["source"], entry["url"])):
        aliases = ["title:" + " ".join(re.findall(r"[^\W_]+", paper["title"].casefold()))]
        if paper["doi"]:
            aliases.append("doi:" + paper["doi"])
        matching = sorted({identity[alias] for alias in aliases if alias in identity})
        key = matching[0] if matching else paper["url"]
        if key not in by_key:
            by_key[key] = dict(paper, sources=[], links=[])
        canonical = by_key[key]
        canonical["sources"] = sorted(set(canonical["sources"] + [paper["source"]]))
        canonical["links"] = sorted(set(canonical["links"] + [paper["url"]]))
        for other_key in matching[1:]:
            duplicate = by_key.pop(other_key)
            canonical["sources"] = sorted(set(canonical["sources"] + duplicate["sources"]))
            canonical["links"] = sorted(set(canonical["links"] + duplicate["links"]))
            for alias, owner in identity.items():
                if owner == other_key:
                    identity[alias] = key
        for alias in aliases:
            identity[alias] = key
    for paper in by_key.values():
        title = _tokens(paper["title"])
        paper["matched_facets"] = [facet for facet in facets if _tokens(facet) <= title]
    return sorted(by_key.values(), key=lambda p: (-len(p["matched_facets"]), p["title"].casefold(), p["url"]))


def check_literature(root: Path, query: str, *, as_of: str, network: bool = False) -> dict:
    """Search focused facets (separated by ' | '); return receipts and related metadata.

    A direct title match is only a screening result. An empty/partial search is
    not evidence of novelty. Historical provider index state is not recoverable,
    so this publication-date cutoff is unsuitable for claiming hindsight-free
    backtesting on its own.
    """
    as_of = _date(as_of)
    query = _clean(query)
    facets = list(dict.fromkeys(_clean(facet) for facet in query.split("|")))
    if not 1 <= len(facets) <= 4 or len(query) > 240 or not all(
        _tokens(x) and re.fullmatch(r"[\w .+/&-]+", x) for x in facets
    ):
        raise ValueError("Use one to four short literature facets separated by ' | '")
    receipts, results = {}, []
    for name, url in _source_urls(facets, as_of).items():
        receipt, papers = _source(root, name, url, as_of, network)
        receipts[name] = receipt
        results.extend(papers)
    papers = _rank(results, facets)
    searched = sum(r["status"] == "searched" for r in receipts.values())
    # Two independent, multiword title facets are necessary for direct overlap.
    sufficiently_specific = len(facets) >= 2 and len(set.union(*map(_tokens, facets))) >= 4
    matched = len(papers[0]["matched_facets"]) if papers else 0
    novelty = "unverified"
    if searched == len(receipts) and sufficiently_specific and matched == len(facets):
        novelty = "already_studied"
    elif searched == len(receipts) and sufficiently_specific and matched:
        novelty = "incremental_opportunity"
    return {
        "query": query,
        "as_of": as_of,
        "status": "searched" if searched == len(receipts) else "partial" if searched else "unavailable",
        "novelty_status": novelty,
        "source_states": receipts,
        "papers": papers,
        "provenance": {
            "version": _VERSION, "max_per_source": _LIMIT, "facets": facets,
            "method": "lexical title screen; no full-text novelty determination",
            "limitations": "Only bounded results; metadata can change after the publication cutoff. No-hit is not proof of novelty.",
        },
    }
