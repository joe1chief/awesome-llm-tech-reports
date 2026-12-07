from __future__ import annotations

import hashlib
import json
import re
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urljoin, urlsplit

from report_identity import document_priority
from report_sources import (
    ARXIV,
    COMMON_HOSTS,
    HUB_FILES,
    REPORT_WORDS,
    TECHNICAL_WORDS,
    Page,
    arxiv_key,
    digest,
    document_links,
    fetch,
    request_target,
    source_error,
)

NON_DOCUMENT_MEDIA = re.compile(r"\.(?:mp4|webm|mov|m4v|mp3|wav|ogg|m4a|png|jpe?g|gif|webp|svg|ico|avif)$", re.I)
MAX_PDF = 99 * 1024 * 1024
SIZE_VARIANT = re.compile(r"[- ]\d+(?:\.\d+)?[BM](?=[- ]|$)", re.I)
INCIDENT_DOCUMENT = re.compile(r"\bincident\b", re.I)
CARD_KIND = re.compile(r"\b(system|model)[-_ ]+card\b", re.I)
PAPER_CITATION = re.compile(r"\b(?:paper|report)\s+(?:of|for|on)\s+|(?:技术报告|论文)\s*[：:]", re.I)
DIRECT_REPORT_LINK = re.compile(r"^\s*(?:read|see|view)\s+(?:the |our )?(?:technical report|system card)\s*:", re.I)
STRUCTURAL_EXCERPT = re.compile(r"^(?:---|\||!\[|[0-9]+\.\s|[+-]\s|\x60\x60\x60)")
ACCESS_CHALLENGE = re.compile(
    r"verif(?:y|ies|ying) you are (?:not a bot|human)|checking your browser|access denied|just a moment", re.I
)


def words(value):
    return re.findall(r"[a-z]+|\d+(?:\.\d+)?", value.casefold())


def matches_model(model, title):
    offered = words(title)
    return all(
        part and any(offered[i : i + len(part)] == part for i in range(len(offered)))
        for part in map(words, model.split(" / "))
    )


def normalize_model(name, vendor, aliases, settings):
    key = tuple(words(name))
    for canonical, alternatives in aliases.get(vendor, {}).items():
        if any(key == tuple(words(variant)) for variant in [canonical, *alternatives]):
            return canonical
    if settings.get("group_sizes"):
        name = SIZE_VARIANT.sub("", name)
        name = re.sub(r"[- ](?:Base|Instruct|Chat)(?:[- ]\d{4})?$", "", name, flags=re.I)
    return name.strip(" -_.")


def clean(value, limit=560):
    return " ".join(re.sub(r"<[^>]{0,300}>", " ", value or "").split())[:limit]


def report_from_arxiv(entry, model, org, priority, affiliated, *, direct=False):
    identity = arxiv_key(entry["url"])
    title = entry["title"]
    if not identity or (not direct and not matches_model(model, title)):
        return None
    affiliations = entry.get("affiliations", "").casefold()
    brand = org.casefold().split(" (")[0]
    report_title = REPORT_WORDS.search(title)
    if not direct and not report_title and words(title)[: len(words(model))] != words(model):
        return None
    if affiliated and not (report_title and len(brand) > 2 and brand in affiliations):
        return None
    identifier, version = identity
    return {
        "id": "arxiv:" + identifier,
        "revision": str(version),
        "rank": priority,
        "kind": f"{card_kind[1].lower()} card" if (card_kind := CARD_KIND.search(title)) else "technical report",
        "url": f"https://arxiv.org/abs/{identifier}v{version}",
        "pdf": f"https://arxiv.org/pdf/{identifier}v{version}",
        "published_on": entry.get("date", ""),
        "highlights": clean(entry.get("summary")),
    }


def technical_excerpt(body):
    body = re.sub(r"\A\s*---[^\n]*\n.*?\n---[^\n]*(?:\n|$)", "", body, count=1, flags=re.S)
    body = re.sub(r"(?ms)^(\x60{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", body)
    for paragraph in re.split(r"\n\s*\n", body):
        paragraph = re.sub(r"(?m)^#{1,6}[ \t]+[^\n]*\n?", "", paragraph)
        if STRUCTURAL_EXCERPT.match(paragraph.lstrip()):
            continue
        sample = clean(paragraph)
        if len(sample) >= 100 and TECHNICAL_WORDS.search(sample):
            return sample
    return ""


def document_subject(model, text):
    # Bare GPT family names must not bind to a single sibling or ChatGPT variant.
    name, offered = words(model), words(text)
    if len(name) == 2 and name[0] == "gpt":
        variants = {
            "astra", "sol", "terra", "luna", "chatgpt", "codex", "mini", "nano", "pro",
            "flash", "thinking", "instant", "cyber",
        }
        return any(
            offered[i:i + 2] == name and next(iter(offered[i + 2:i + 3]), "") not in variants
            for i in range(len(offered))
        )
    return matches_model(model, text)


def report_titles(fields):
    return [
        field for field in fields
        if REPORT_WORDS.search(field)
        and words(field) not in (["system", "card"], ["model", "card"], ["technical", "report"])
    ]


def pdf_evidence(payload):
    try:
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
    except ImportError:
        return [], ""

    try:
        document = PdfReader(BytesIO(payload))
        title = (document.metadata or {}).get("/Title") or ""
        first = (document.pages[0].extract_text() or "") if document.pages else ""
        text = "\n\n".join([first, *(
            document.pages[index].extract_text() or "" for index in range(1, min(len(document.pages), 3))
        )])
    except (PyPdfError, ValueError, OSError, KeyError):
        return [], ""
    # Do not use arbitrary body mentions as subject evidence.
    cover = [clean(line, 160) for line in first.splitlines() if line.strip()][:3]
    cover_titles = [clean(title, 200), " ".join(cover[:2]), *cover]
    abstract = re.search(
        r"\babstract\s+(.{100,1200}?)(?:\n\s*1[.\s]+introduction|\n\s*introduction|$)", text, re.I | re.S
    )
    return cover_titles, clean(abstract[1]) if abstract else technical_excerpt(text)


def vendor_document(url, title, model, hosts, *, explicit=False, provided=None, pdf_only=False):
    if urlsplit(url).hostname not in hosts:
        return None
    path = unquote(urlsplit(url).path)
    subject_fields = [title, path.rsplit("/", 1)[-1]]
    if any(INCIDENT_DOCUMENT.search(field) for field in subject_fields):
        return None
    body = provided
    if body is None:
        if path.lower().endswith(".pdf") and not explicit:
            return None
        payload, _ = fetch(url, hosts, MAX_PDF if explicit else 2_000_000)
        if payload.startswith(b"%PDF-"):
            if b"%%EOF" not in payload[-4096:]:
                raise ValueError("Source returned an incomplete PDF")
            cover, highlights = pdf_evidence(payload)
            if any(INCIDENT_DOCUMENT.search(field) for field in cover):
                return None
            # A readable, document-type-bearing cover takes precedence over a referring link.
            evidence = report_titles(cover) or (cover if pdf_only else [*subject_fields, *cover])
            if not any(document_subject(model, field) for field in evidence):
                return None
            card = CARD_KIND.search(" ".join([*cover, title, path]))
            return {
                "id": url,
                "revision": hashlib.sha256(payload).hexdigest(),
                "rank": 0,
                "kind": f"{card[1].lower()} card" if card else "technical report",
                "url": url,
                "pdf": url,
                "highlights": highlights,
            }
        if pdf_only or path.lower().endswith(".pdf"):
            raise ValueError("Official report did not return a PDF")
        body = payload.decode("utf-8", errors="replace")
    page = Page(body)
    if ACCESS_CHALLENGE.search(" ".join((page.title, page.heading, page.summary))):
        raise ValueError("Source returned an access challenge")
    summary = clean(page.summary)
    headings = [page.heading, page.title]
    if any(INCIDENT_DOCUMENT.search(field) for field in headings):
        return None
    if not any(document_subject(model, field) for field in (report_titles(headings) or [*headings, subject_fields[1]])):
        return None
    excerpt = technical_excerpt("\n\n".join(page.paragraphs))
    if not explicit and not (TECHNICAL_WORDS.search(summary) or excerpt):
        return None
    highlights = summary if TECHNICAL_WORDS.search(summary) else excerpt
    card = CARD_KIND.search(f"{page.heading} {page.title} {title} {path}")
    return {
        "id": url,
        "revision": digest(clean(page.heading or page.title) + "\n" + highlights),
        "rank": 0 if explicit else 2,
        "kind": f"{card[1].lower()} card" if card else "official technical page",
        "url": url,
        "published_on": page.date,
        "highlights": highlights,
    }


def report_links(links, model, hosts, hub_url=""):
    result = []
    for link, label in links:
        path = unquote(urlsplit(link).path)
        host = urlsplit(link).hostname
        if not link.startswith("https://") or host not in hosts or arxiv_key(link) or NON_DOCUMENT_MEDIA.search(path):
            continue
        label_and_path = f"{label} {path}"
        if INCIDENT_DOCUMENT.search(label_and_path):
            continue
        pdf = path.lower().endswith(".pdf")
        named = matches_model(model, label_and_path)
        explicit = bool(REPORT_WORDS.search(label_and_path)) or (
            pdf and (named or label.strip().casefold() in {"paper", "report", "read the paper"})
        )
        if host == "huggingface.co" and (not hub_url or not link.startswith(hub_url + "/") or not pdf):
            continue
        if explicit or named:
            result.append((link, label, explicit, named))
    return [(link, label, explicit) for link, label, explicit, _ in sorted(
        result, key=lambda item: (not item[2], not item[3])
    )]


def official_document_links(body, url, model):
    page = Page(body)
    links = {}
    for href, label in page.links:
        if not href or href.startswith("#"):
            continue
        target = urlsplit(urljoin(url, href))._replace(fragment="").geturl()
        if target != urlsplit(url)._replace(fragment="").geturl():
            links[target] = links.get(target) or label
    links = list(links.items())
    title = f"{page.heading} {page.title}"
    card = CARD_KIND.search(title)
    if not card or not matches_model(model, title):
        return links
    source = urlsplit(url)
    path = unquote(source.path).rstrip("/")
    parent, _, stem = path.rpartition("/")
    card_label = f"{card[1]} card"
    for index, (link, label) in enumerate(links):
        target = urlsplit(link)
        directory, _, filename = unquote(target.path).rpartition("/")
        if (
            source.netloc == target.netloc
            and target.scheme == "https"
            and directory in {parent, path}
            and filename.lower().endswith(".pdf")
            and words(filename[:-4]) == words(stem)
            and words(label) in (["view", "pdf"], ["download", "pdf"], ["pdf"])
        ):
            links[index] = (link, card_label)
    return links


def cited_papers(model, card, official_body):
    citations = {}
    name = " ".join(words(model))
    for rank, body in enumerate((card, official_body)):
        for line in re.split(r"\n|</(?:p|li)>", body or "", flags=re.I):
            matches = list(dict.fromkeys(identifier for identifier, _ in ARXIV.findall(line)))
            if not matches:
                continue
            text = " ".join(words(clean(line, 800)))
            lead = clean(line, 240).lstrip("> -*📄")
            direct = len(matches) == 1 and name and (
                bool(re.search(rf"(?<!\w){re.escape(name)} (?:technical report|system card|paper)\b", text))
                or any(
                    " ".join(words(clean(line[match.end():], 120))).startswith(name + " ")
                    for match in PAPER_CITATION.finditer(line)
                )
                or (rank == 0 and DIRECT_REPORT_LINK.search(lead))
            )
            for identifier in matches:
                evidence = (not direct, rank)
                citations[identifier] = min(citations.get(identifier, evidence), evidence)
    return dict(sorted(citations.items(), key=lambda item: item[1])[:12])


def linked_report(candidates, release, hosts, errors, *, hub_url="", rank=0, provided=None):
    best = None
    for link, label, explicit in candidates:
        target = link
        suffix = ""
        if hub_url and urlsplit(link).hostname == "huggingface.co":
            suffix = urlsplit(link).path[len(urlsplit(hub_url).path) + 1 :]
            suffix = re.sub(r"^(?:blob|raw|resolve)/[^/]+/", "", suffix)
            if ".." in unquote(suffix).split("/"):
                continue
            target = f"{hub_url}/resolve/{release['hub_revision']}/{suffix}"
        try:
            report = vendor_document(
                target, label, release["model"], hosts, explicit=explicit, provided=(provided or {}).get(target)
            )
        except (URLError, OSError, ValueError) as error:
            errors.append(f"Linked document {request_target(target)}: {source_error(error)}")
            continue
        if not report:
            continue
        report["rank"] = rank
        if suffix:
            report["id"] = f"{hub_url}/{suffix}"
            report["url"] = f"{hub_url}/blob/{release['hub_revision']}/{suffix}"
        if not best or document_priority(report) < document_priority(best):
            best = report
        if report["kind"] == "technical report":
            break
    return best


def publisher_pdf(release, settings):
    """Follow reviewed publisher mappings, never search arbitrary GitHub repositories."""
    source = settings.get("publisher_documents", {}).get(release["model"])
    if not source:
        return None
    subject = source.get("subject", release["model"])
    if repo := source.get("github_repo"):
        path = source["path"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+", repo) or not re.fullmatch(
            r"(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+[.]pdf", path
        ):
            raise ValueError("Invalid publisher repository or PDF path")
        api = f"https://api.github.com/repos/{repo}/commits/HEAD"
        commit = json.loads(fetch(api, {"api.github.com"}, 1_000_000)[0]).get("sha", "")
        if not re.fullmatch(r"[a-f0-9]{40}", commit):
            raise ValueError("Publisher repository did not resolve to a full commit SHA")
        base = f"https://raw.githubusercontent.com/{repo}/{commit}/"
        hosts = {"raw.githubusercontent.com"}
        readme = fetch(base + "README.md", hosts, 1_000_000)[0].decode("utf-8", errors="replace")
        url = base + path
        linked = False
        for candidate, _ in document_links(readme, base):
            parsed = urlsplit(candidate)
            if parsed.scheme != "https" or parsed.username or parsed.password or parsed.netloc != parsed.hostname:
                continue
            if parsed.netloc == "raw.githubusercontent.com" and parsed.path == urlsplit(url).path:
                linked = True
            if parsed.netloc == "github.com" and re.fullmatch(
                rf"/{re.escape(repo)}/(?:blob|raw)/[^/]+/{re.escape(path)}", unquote(parsed.path), re.I
            ):
                linked = True
        if not linked:
            raise ValueError("Publisher README no longer links the approved PDF path")
        report = vendor_document(url, "", subject, hosts, explicit=True, pdf_only=True)
        if report:
            # Stable identity across upstream README/branch revisions.
            report["id"] = f"https://github.com/{repo}/document/{path}"
            current = release.get("report") or {}
            if current.get("id") == report["id"] and current.get("revision") == report["revision"]:
                report["url"] = current["url"]
                report["pdf"] = current.get("pdf", current["url"])
    else:
        url = source["pdf_url"]
        hosts = set(settings["hosts"])
        report = vendor_document(url, "", subject, hosts, explicit=True, pdf_only=True)
    if not report or report["kind"] != source.get("kind", "technical report"):
        raise ValueError("Publisher PDF does not verify the configured subject or document type")
    previous = release.get("report") or {}
    if report["revision"] == previous.get("revision") and previous.get("published_on"):
        report["published_on"] = previous["published_on"]
    return report


def arxiv_error(error, stage):
    status = f"HTTP {error.code}" if isinstance(error, HTTPError) else type(error).__name__
    return f"arXiv {stage}: {status}"


def resolve_report(release, card, settings, arxiv, official_body=None):
    url = release["release_url"]
    model, org = release["model"], release["org"]
    hosts = COMMON_HOSTS | set(settings["hosts"])
    hub_url = release.get("hub_url") or (url if urlsplit(url).hostname == "huggingface.co" else "")
    if not release.get("hub_revision"):
        hub_url = ""
    official_url = release.get("official_url", url)
    hub_links = document_links(card or "", hub_url + "/") if hub_url else []
    official_links = official_document_links(official_body or "", official_url, model)
    candidates = report_links(hub_links, model, hosts, hub_url)
    errors = []
    try:
        if report := publisher_pdf(release, settings):
            return report, errors
    except (URLError, OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        reason = str(error) if type(error) is ValueError else source_error(error)
        errors.append(f"Publisher PDF: {reason}")
    best = linked_report([item for item in candidates if item[2]][:4], release, hosts | HUB_FILES, errors, hub_url=hub_url)
    if best and best["kind"] == "technical report":
        best["highlights"] = best["highlights"] or technical_excerpt(card or "")
        return best, errors

    citations = cited_papers(model, card, official_body)
    if citations:
        try:
            entries = {
                identity[0]: entry
                for entry in arxiv.query(id_list=",".join(citations), max_results=len(citations))
                if (identity := arxiv_key(entry["url"]))
            }
            for identifier, (implicit, rank) in citations.items():
                if identifier in entries:
                    report = report_from_arxiv(entries[identifier], model, org, rank, affiliated=False, direct=not implicit)
                    if report:
                        return report, errors
        except (URLError, OSError, ValueError) as error:
            errors.append(arxiv_error(error, "citations"))

    try:
        for entry in arxiv.query(search_query=f'ti:"{model}"', max_results=6):
            if report := report_from_arxiv(entry, model, org, 1, affiliated=True):
                return report, errors
    except (URLError, OSError, ValueError) as error:
        errors.append(arxiv_error(error, "title search"))

    fallback = report_links(official_links, model, hosts)
    fallback.extend(item for item in candidates if not item[2])
    linked = linked_report(
        list(dict.fromkeys(fallback))[:6], release, hosts | HUB_FILES, errors, rank=2,
        provided={official_url: official_body},
    )
    choices = [report for report in (best, linked) if report]
    if official_body:
        page = Page(official_body)
        try:
            if report := vendor_document(official_url, page.heading or page.title, model, hosts, provided=official_body):
                choices.append(report)
        except ValueError as error:
            errors.append(str(error))

    if card and hub_url and (excerpt := technical_excerpt(card)):
        revision = release["hub_revision"]
        choices.append({
            "id": hub_url + "/README.md",
            "revision": revision,
            "rank": 3,
            "kind": "model card",
            "url": f"{hub_url}/blob/{revision}/README.md",
            "highlights": excerpt,
        })
    return min(choices, key=lambda report: (document_priority(report), report["rank"]), default=None), errors
