from __future__ import annotations

import re
from collections import defaultdict
from copy import deepcopy
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError

from report_identity import document_priority
from report_resolution import matches_model, publisher_commit, publisher_pdf, report_from_arxiv, words
from report_retry import after_days, retry_delay
from report_sources import REPORT_WORDS, Arxiv, SourceValidationError, body_text, source_error
from report_store import Store

LATE_SOURCE = "late-reports"
VARIANT = re.compile(
    r"[-_ ](?:[ae]?\d+(?:\.\d+)?[bmt]|base|instruct|chat|flash|mini|pro|max|tiny|preview|live|"
    r"lite|thinking|distill|quant|bf16|fp8|nvfp4|stage\d+)(?=[-_ ]|$)", re.I,
)
CONFIG_TABLE = re.compile(r"\b(?:variants|model configurations|model sizes|model family|model architecture)\b", re.I)
COMPARISON = re.compile(r"\b(?:benchmarks?|comparisons?|evaluation|performance|results|baselines?)\b", re.I)


def paper_family(model: str) -> str:
    name = VARIANT.split(model.split(" / ")[0], 1)[0]
    return re.sub(r"[^A-Za-z0-9. -]+", " ", name).strip()


class PaperEvidence(HTMLParser):
    def __init__(self, html: str):
        super().__init__()
        self.models: set[tuple[str, ...]] = set()
        self.authors: set[tuple[str, ...]] = set()
        self.affiliations: list[str] = []
        self.byline_depth = 0
        self.figure = False
        self.caption = ""
        self.field = ""
        self.value = ""
        self.cells: list[tuple[str, ...]] = []
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        classes = (dict(attrs).get("class") or "").split()
        if tag == "div" and (self.byline_depth or "ltx_authors" in classes):
            self.byline_depth += 1
        if self.byline_depth and not self.field and {"ltx_personname", "ltx_role_affiliation"}.intersection(classes):
            self.field = "author" if "ltx_personname" in classes else "affiliation"
            self.end_tag, self.value = tag, ""
        if tag == "figure":
            self.figure = True
        if tag in {"caption", "figcaption", "td", "th"}:
            self.field, self.end_tag, self.value = tag, tag, ""

    def handle_data(self, data):
        if self.field:
            self.value += data

    def handle_endtag(self, tag):
        if tag == "div" and self.byline_depth:
            self.byline_depth -= 1
        if self.field and tag == self.end_tag:
            if self.field == "author":
                self.authors.add(tuple(words(self.value)))
            elif self.field == "affiliation":
                self.affiliations.append(self.value)
            elif tag in {"caption", "figcaption"}:
                self.caption += " " + self.value
            else:
                self.cells.append(tuple(words(self.value)))
            self.field = ""
        if tag == "figure" or (tag == "table" and not self.figure):
            if CONFIG_TABLE.search(self.caption) and not COMPARISON.search(self.caption):
                self.models.update(self.cells)
            self.caption, self.cells, self.figure = "", [], False


def paper_evidence(url: str) -> PaperEvidence:
    try:
        html = body_text(url.replace("/abs/", "/html/"), {"arxiv.org"})
    except HTTPError as error:
        if error.code == 404:
            return PaperEvidence("")
        raise
    return PaperEvidence(html)


def check_papers(
    family: str, rows: list[dict], config: dict, arxiv: Arxiv, state: dict, until: str, summary: dict,
) -> list[dict]:
    brand = config["org"].split(" (")[0].split(" / ")[0]
    authors = {tuple(words(name)) for name in [brand, *config.get("arxiv_authors", [])]}
    entries = arxiv.query(
        search_query=f'ti:"{family}" AND (all:"{brand}" OR ti:"technical report" OR ti:"tech report" OR ti:"white paper")',
        max_results=6,
        sortBy="lastUpdatedDate", sortOrder="descending",
    )
    updated = {}
    seen = state.setdefault("seen", {})
    for entry in entries[:6]:
        if entry["title"].strip().casefold() == "error":
            raise SourceValidationError("arXiv returned an error entry")
        published = entry.get("date")
        event = entry.get("lastmod") or published
        if not published or not published <= event <= until or not REPORT_WORDS.search(entry["title"]):
            continue
        subject = words(REPORT_WORDS.sub("", entry["title"]))
        shared = subject == words(family)
        report = report_from_arxiv(entry, family, brand, 1, affiliated=False, direct=True)
        if not report or report["kind"] != "technical report":
            continue
        url = report["url"]
        candidates = [
            row for row in rows if row["released_on"] <= event and row["key"] not in updated
            and row["key"] not in seen.get(url, []) and (shared or words(row["model"]) == subject)
        ]
        if not candidates:
            continue
        summary["events"] += 1
        affiliations = entry.get("affiliations", "").strip()
        affiliated = len(brand) > 2 and matches_model(brand, affiliations)
        models = set()
        if not affiliations or (affiliated and any(words(row["model"]) != subject for row in candidates)):
            evidence = paper_evidence(url)
            if not affiliations:
                affiliated = bool(authors & evidence.authors) or any(
                    matches_model(brand, affiliation) for affiliation in evidence.affiliations
                )
            models = evidence.models
        for row in candidates:
            key = row["key"]
            name = words(row["model"])
            if affiliated and (name == subject or tuple(name) in models):
                updated[key] = {**row, "report": report, "report_checked_on": until}
            else:
                summary["review"].append({
                    "key": key, "url": url, "missing": "variant table" if affiliated else "affiliation",
                })
            seen.setdefault(url, []).append(key)
    return list(updated.values())


def check_repository(repo: str, rows: list[dict], config: dict, state: dict, until: str, summary: dict) -> list[dict]:
    commit = publisher_commit(repo)
    keys = sorted(row["key"] for row in rows)
    if state.get("commit") == commit and state.get("keys") == keys:
        return []
    summary["events"] += 1
    changed = []
    for row in rows:
        current = row.get("report") or {}
        path = config["publisher_documents"][row["model"]]["path"]
        if current.get("revision") and current.get("url") == f"https://raw.githubusercontent.com/{repo}/{commit}/{path}":
            continue
        report = publisher_pdf(row, config, commit=commit)
        if document_priority(report) > document_priority(current):
            continue
        if (report["id"], report["revision"]) != (current.get("id"), current.get("revision")):
            changed.append({**row, "report": report, "report_checked_on": until})
    state.update(commit=commit, keys=keys)
    return changed


def scan_late_reports(
    store: Store, rows: dict, eligible: list[dict], settings: dict, arxiv: Arxiv, until: str, limit: int,
) -> dict | None:
    groups = defaultdict(list)
    for row in eligible:
        vendor = row["key"].split("/", 1)[0]
        current = row.get("report") or {}
        if current.get("file") or current.get("kind") == "archive":
            continue
        mapping = settings[vendor].get("publisher_documents", {}).get(row["model"], {})
        if repo := mapping.get("github_repo"):
            groups[vendor, "github", repo].append(row)
        elif current.get("kind") in {None, "official technical page", "model card", "system card"}:
            family = paper_family(row["model"])
            if family and words(family):
                groups[vendor, "arxiv", family].append(row)
    if not groups or not limit:
        return None
    state = store.source(LATE_SOURCE)
    due = sorted(
        (when, all(row.get("report") for row in members), key) for key, members in groups.items()
        if (when := state.get("/".join(key), {}).get("next_check", "")) <= until
    )
    summary = {
        "source": LATE_SOURCE, "groups": len(groups), "due": len(due), "checked": 0, "events": 0,
        "targets": [], "updated": [], "review": [], "report_lookup_errors": 0, "warnings": [],
    }
    for _, _, key in due[:limit]:
        vendor, kind, target = key
        name = "/".join(key)
        prior = deepcopy(state.get(name, {}))
        summary["checked"] += 1
        summary["targets"].append(name)
        try:
            if kind == "github":
                changes = check_repository(target, groups[key], settings[vendor], prior, until, summary)
            else:
                changes = check_papers(target, groups[key], settings[vendor], arxiv, prior, until, summary)
        except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            attempts = prior.get("attempts", 0) + 1
            message = source_error(error)
            state[name] = {
                **state.get(name, {}), "attempts": attempts,
                "next_check": after_days(until, retry_delay(attempts)), "error": message,
            }
            summary["report_lookup_errors"] += 1
            summary["warnings"].append(f"{name}: {message}")
            changes = []
        else:
            prior.pop("attempts", None)
            prior.pop("error", None)
            state[name] = {**prior, "next_check": after_days(until, 7)}
        store.save(changes, LATE_SOURCE, state)
        for row in changes:
            rows[row["key"]] = row
            summary["updated"].append(row["key"])
    return summary
