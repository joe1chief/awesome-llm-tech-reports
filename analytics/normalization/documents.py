"""Offline disclosure triage. Never invent an acquisition time or a content hash."""

from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from analytics.schemas import DisclosureTier as T, Document


ARCHIVE_PATH = re.compile(r"(?:20\d{2}/[a-z0-9_]+|pdf)/[A-Za-z0-9_.()-]+\.pdf")
ARXIV_PATH = re.compile(r"/(?:abs|html|pdf)/(\d{4}\.\d{4,5}(?:v[1-9]\d*)?)(?:\.pdf)?/?")
ORDER = {tier: i for i, tier in enumerate(T)}


def arxiv_id(url):
    if not url:
        return None
    location = urlsplit(url)
    match = ARXIV_PATH.fullmatch(location.path)
    return match.group(1) if location.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"} and match else None


def archive_digest(root, relpath):
    if not ARCHIVE_PATH.fullmatch(relpath):
        raise ValueError(f"Invalid archive path: {relpath}")
    path = (root / relpath).resolve(strict=True)
    if not path.is_relative_to(root.resolve()):
        raise ValueError("Archive escapes checkout")
    with path.open("rb") as file:
        if file.read(5) != b"%PDF-":
            raise ValueError(f"Archived file is not a PDF: {relpath}")
        file.seek(0)
        return hashlib.file_digest(file, "sha256").hexdigest()


def disclosed(report, screened_kind):
    if not report:
        return T.STUB_OR_EMPTY, "no catalog report"
    source = report["kind"]
    path = unquote(urlsplit(report["url"]).path).casefold()
    excerpt = (report.get("highlights") or "").strip()
    kind = screened_kind or source
    if screened_kind in {"technical report", "system card", "model card", "publisher snapshot"}:
        screened = {
            "technical report": T.FULL_REPORT,
            "system card": T.SYSTEM_CARD_OR_BLOG,
            "model card": T.MODEL_CARD,
            "publisher snapshot": T.SYSTEM_CARD_OR_BLOG,
        }
        return screened[screened_kind], f"existing corpus screening of exact archived bytes: {screened_kind}"
    if not excerpt or not re.search(r"\w{2}", excerpt):
        return T.STUB_OR_EMPTY, "catalog URL only; actual source depth unverified"
    if kind == "model card" or re.search(r"model[-_ ]?cards?", path):
        return T.MODEL_CARD, "catalog kind or explicit model-card URL"
    if kind in {"system card", "official technical page"} or re.search(r"system[-_ ]?cards?", path):
        return T.SYSTEM_CARD_OR_BLOG, "catalog system card or technical page with excerpt"
    if kind == "technical report" or arxiv_id(report["url"]) or re.search(r"technical[-_ ]?report", path):
        return T.FULL_REPORT, "catalog report kind or explicit report URL with excerpt; completeness not audited"
    if kind == "archive" and urlsplit(report["url"]).hostname == "huggingface.co":
        return T.MODEL_CARD, "Hub archive pointer with excerpt; archived form does not establish a full report"
    if kind == "archive" and re.search(r"/(?:blog|research|news|technical|papers?)(?:/|$)", path):
        return T.SYSTEM_CARD_OR_BLOG, "publisher archive URL with technical excerpt; publication type inferred"
    return T.STUB_OR_EMPTY, "archive type unresolved; do not infer depth solely from PDF storage"


def build_documents(root: Path, rows, overrides):
    corpus_path = root / "data/observatory/corpus.json"
    screened = {}
    if corpus_path.is_file():
        corpus = json.loads(corpus_path.read_text(encoding="utf-8"))
        for doc in corpus["documents"]:
            key = (doc["catalog_id"], doc["archive_path"], doc["sha256"], doc["source_url"])
            screened[key] = doc["kind"]
    archives, groups, refs = {}, defaultdict(list), {}
    for row in rows:
        rid, report = row["id"], row["report"]
        report = report or {}
        url, archive, revision = (report.get(k) for k in ("url", "file", "revision"))
        if archive and archive not in archives:
            archives[archive] = archive_digest(root, archive)
        digest = archives.get(archive)
        vetted = screened.get((rid, archive, digest, url))
        tier, reason = disclosed(report, vetted)
        manual = overrides.documents.get(rid)
        if manual:
            if url != manual.expected_url:
                raise ValueError(f"Stale disclosure override for {rid}")
            tier, reason = manual.disclosure_tier, f"override: {manual.reason}"
        a_id = arxiv_id(url) or arxiv_id(report.get("pdf"))
        # No fuzzy URL/article deduplication: version, archive digest, fragment, and non-arXiv URL matter.
        # Preserve separate missing-document placeholders so they cannot be used as shared evidence.
        identity = (url, report.get("id"), revision, digest) if url else ("missing", rid)
        key_bytes = json.dumps(identity, ensure_ascii=False, separators=(",", ":")).encode()
        doc_id = "doc:" + hashlib.sha256(key_bytes).hexdigest()[:24]
        refs[rid] = doc_id
        groups[doc_id].append((bool(manual), rid, Document(
            doc_id=doc_id, disclosure_tier=tier, tier_basis=reason, url=url, arxiv_id=a_id,
            published_date=report.get("published_on"), fetched_date=report.get("fetched_on"),
            content_sha256=digest, archive_path=archive, source_document_id=report.get("id"),
            source_kind=report.get("kind"), source_revision=str(revision) if revision is not None else None,
        )))
    result = []
    for doc_id, entries in sorted(groups.items()):
        if len({d.disclosure_tier for manual, _, d in entries if manual}) > 1:
            raise ValueError(f"Conflicting tiers for the same source version: {doc_id}")
        chosen = min(entries, key=lambda x: (
            not x[0], ORDER[x[2].disclosure_tier], x[2].published_date is None, x[1]
        ))[2]
        result.append(chosen)
    return result, refs
