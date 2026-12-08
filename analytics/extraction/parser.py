"""Bounded, content-addressed parsing for public report sources (no API credentials)."""

from __future__ import annotations

from contextlib import redirect_stdout
import hashlib
import http.client
from html.parser import HTMLParser
from importlib.metadata import PackageNotFoundError, version
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, getproxies


def _package_version(name):
    try:
        return version(name)
    except PackageNotFoundError:
        return "unavailable"


PARSER_VERSION = f"phase2-parser-1:pypdf={_package_version('pypdf')}:pymupdf={_package_version('PyMuPDF')}"
MAX_BYTES = 40 * 1024 * 1024
MAX_TEXT = 8 * 1024 * 1024
MAX_PAGES = 400
PARSE_TIMEOUT = 60
FETCH_TIMEOUT = 18
URL_CACHE_TTL = 24 * 3600
DOC_ID = re.compile(r"[\w:.@-]{1,130}", re.ASCII)
SHA256 = re.compile(r"[a-f0-9]{64}")
ARXIV_ID = re.compile(r"\d{4}\.\d{4,5}(?:v[1-9]\d*)?")
ARCHIVE = re.compile(r"(?:20\d{2}/[a-z0-9_]+|pdf)/[A-Za-z0-9_.()-]+\.pdf")


class ParserError(ValueError):
    """The source could not be safely retrieved or parsed."""


def _digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _put_json(path: Path, value) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        tmp = Path(temp.name)
        try:
            temp.write(_json_bytes(value) + b"\n")
            temp.close()
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def _read_json(path):
    try:
        if path.stat().st_size <= MAX_TEXT * 4:
            return json.loads(path.read_bytes())
    except (OSError, ValueError):
        pass
    return None


def _url_parts(url):
    try:
        p = urlsplit(url)
        port = p.port
    except (TypeError, ValueError) as exc:
        raise ParserError("invalid URL") from exc
    host = p.hostname or ""
    if (p.scheme != "https" or not host or "." not in host
            or p.username is not None or p.password is not None or port not in (None, 443)
            or not re.fullmatch(r"[a-zA-Z0-9.-]+", host) or any(c.isspace() for c in url)
            or host.rstrip(".").endswith((".local", ".internal", ".localhost"))):
        raise ParserError("only public HTTPS URLs on port 443 are permitted")
    return p


def _addresses(host):
    """Pin the exact globally routable address used for TLS, including redirects."""
    addresses = list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)))
    if not addresses:
        raise ParserError("unresolved source host")
    for item in addresses:
        address = ipaddress.ip_address(item)
        if getattr(address, "ipv4_mapped", None) is not None:
            address = address.ipv4_mapped
        if not address.is_global or address.is_multicast or address.is_reserved:
            raise ParserError("source host resolves to a non-public address")
    return addresses


class _PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self, host, address, timeout):
        super().__init__(host, port=443, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except Exception:
            raw.close()
            raise


_ARXIV_HOSTS = {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
_ARXIV_FILE = re.compile(r"/(?:html|pdf)/(\d{4}\.\d{4,5}(?:v[1-9]\d*)?)(?:\.pdf)?/?")


def _arxiv_reference(url):
    p = _url_parts(url)
    match = _ARXIV_FILE.fullmatch(p.path)
    return match[1] if match and not p.query and p.hostname in _ARXIV_HOSTS else None


class _ArxivRedirect(HTTPRedirectHandler):
    """The environment proxy may resolve addresses; restrict its use to one arXiv paper."""

    max_redirections = 4
    max_repeats = 1

    def __init__(self, arxiv_id):
        self.arxiv_id = arxiv_id

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _arxiv_reference(newurl) != self.arxiv_id:
            raise ParserError("arXiv redirect left pinned paper")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _retrieve_arxiv_proxy(url, arxiv_id, proxy):
    opener = build_opener(ProxyHandler({"https": proxy}), _ArxivRedirect(arxiv_id))
    request = Request(url, headers={
        "Accept": "text/html, application/pdf;q=0.9",
        "Accept-Encoding": "identity",
        "User-Agent": "AwesomeLLMTechReports/phase2 (public report reader)",
    })
    try:
        with opener.open(request, timeout=7) as response:
            if response.status != 200 or _arxiv_reference(response.geturl()) != arxiv_id:
                raise ParserError("unexpected arXiv response")
            if response.headers.get("Content-Encoding", "identity").casefold() != "identity":
                raise ParserError("unexpected compressed response")
            length = response.headers.get("Content-Length")
            if length and (not length.isdecimal() or int(length) > MAX_BYTES):
                raise ParserError("source exceeds size limit")
            content = response.read(MAX_BYTES + 1)
            if not content or len(content) > MAX_BYTES:
                raise ParserError("empty or oversized source")
            return response.geturl(), response.headers.get("Content-Type", ""), content
    except HTTPError as error:
        raise ParserError(f"source HTTP {error.code}") from None
    except URLError as error:
        # The proxy URL may embed credentials; never interpolate an exception URL.
        raise ParserError(f"arXiv proxy retrieval: {type(error.reason).__name__}") from None


def _retrieve(url):
    arxiv_id = _arxiv_reference(url)
    proxy = getproxies().get("https")
    if arxiv_id and proxy:
        return _retrieve_arxiv_proxy(url, arxiv_id, proxy)
    for redirect in range(5):
        p = _url_parts(url)
        path = p.path or "/"
        if p.query:
            path += "?" + p.query
        addresses = _addresses(p.hostname)
        # Prefer IPv4 where present to avoid unavailable IPv6 on hosted runners.
        address = next((a for a in addresses if ":" not in a), addresses[0])
        connection = _PinnedHTTPS(p.hostname, address, timeout=5)
        try:
            connection.request("GET", path, headers={
                "Accept": "text/html, application/pdf;q=0.9, text/plain;q=0.7",
                "Accept-Encoding": "identity",
                "User-Agent": "AwesomeLLMTechReports/phase2 (public report reader)",
            })
            result = connection.getresponse()
            if result.status in (301, 302, 303, 307, 308):
                location = result.getheader("Location")
                if not location or redirect == 4:
                    raise ParserError("missing or excessive redirects")
                url = urljoin(url, location)
                continue
            if result.status != 200:
                raise ParserError(f"source HTTP {result.status}")
            if result.getheader("Content-Encoding", "identity").casefold() != "identity":
                raise ParserError("unexpected compressed response")
            length = result.getheader("Content-Length")
            if length and (not length.isdecimal() or int(length) > MAX_BYTES):
                raise ParserError("source exceeds size limit")
            content = result.read(MAX_BYTES + 1)
            if not content or len(content) > MAX_BYTES:
                raise ParserError("empty or oversized source")
            return url, result.getheader("Content-Type", ""), content
        finally:
            connection.close()
    raise ParserError("redirect limit exceeded")


def _run_worker(mode, *, value=None, content=None, timeout):
    args = [sys.executable, str(Path(__file__).resolve()), mode]
    if value is not None:
        args.append(value)
    try:
        allowed = {"PATH", "TMPDIR", "TEMP", "TMP", "LANG", "LC_ALL", "SSL_CERT_FILE", "SSL_CERT_DIR",
                   "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
        environment = {k: v for k, v in os.environ.items() if k.upper() in allowed}
        result = subprocess.run(args, input=content, capture_output=True, timeout=timeout, check=False,
                                env=environment)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ParserError(f"{mode} timed out or did not start") from exc
    if result.returncode:
        error = result.stderr.decode(errors="replace").strip()
        # Workers report short failure labels only; never echo document bodies.
        raise ParserError(error[:150] or f"{mode} worker failed")
    return result.stdout


def _fetch(url, attempts=2):
    _url_parts(url)
    for attempt in range(attempts):
        try:
            response = _run_worker("fetch", value=url, timeout=FETCH_TIMEOUT)
            header, sep, data = response.partition(b"\n")
            if not sep or len(data) > MAX_BYTES:
                raise ParserError("invalid retrieval response")
            info = json.loads(header)
            return info["url"], info["content_type"], data
        except ParserError as exc:
            # Permanent status errors should fall through to the next source.
            if attempt + 1 == attempts or not any(word in str(exc) for word in (
                "timed out", "TimeoutError", "ConnectionError", "ConnectionResetError", "HTTP 429", "HTTP 5"
            )):
                raise
            time.sleep(0.3)
    raise ParserError("retrieval failed")


def _collapse(value):
    return " ".join(value.split())


def _markup_cell(text):
    return _collapse(text).replace("|", r"\|")


def _markdown(rows):
    rows = [list(r) for r in rows if r]
    if not rows:
        return ""
    width = max(map(len, rows))
    if width < 2:
        return ""
    normalized = [[_markup_cell(str(c or "")) for c in row] + [""] * (width - len(row)) for row in rows]
    with_sep = [normalized[0], ["---"] * width, *normalized[1:]]
    return "\n".join("| " + " | ".join(row) + " |" for row in with_sep)


class _Article(HTMLParser):
    """Extract document text with structural heading paths, never active markup."""

    _block = {"p", "li", "pre", "blockquote", "dd", "dt", "figcaption"}
    _void = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
    _skip = {"script", "style", "noscript", "nav", "footer", "template", "svg", "select", "form", "iframe"}

    def __init__(self, restrict_main):
        super().__init__(convert_charrefs=True)
        self.restrict_main = restrict_main
        self.stack = []
        self.headings = []
        self.blocks = []
        self.pending = []
        self.table = None
        self.row = None
        self.cell = None
        self.anchor = None

    def _visible(self):
        return not any(skip for _, _, skip in self.stack) and (
            not self.restrict_main or any(tag in ("main", "article") for tag, _, _ in self.stack)
        )

    def _path(self):
        return [heading for _, heading in self.headings] or ["Document"]

    def _add(self, text, anchor=None):
        if text.strip():
            self.blocks.append({"section_path": self._path(), "page": None, "anchor": anchor, "text": text})

    def _flush(self):
        value = _collapse("".join(self.pending))
        self.pending.clear()
        self._add(value, self.anchor)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        visible = self._visible()
        marker = attributes.get("id")
        skip = tag in self._skip or "hidden" in attributes or attributes.get("aria-hidden") == "true"
        if visible and not skip:
            if tag in self._block or re.fullmatch(r"h[1-6]", tag) or tag in {"section", "table"}:
                self._flush()
            if tag == "table" and self.table is None:
                self.table = []
            elif tag == "tr" and self.table is not None:
                self.row = []
            elif tag in ("td", "th") and self.row is not None:
                self.cell = []
            elif tag == "br":
                (self.cell if self.cell is not None else self.pending).append("\n")
        if tag not in self._void:
            self.stack.append((tag, marker, skip))
        if visible and marker and not skip:
            self.anchor = marker

    def handle_data(self, data):
        if self._visible():
            if self.cell is not None:
                self.cell.append(data)
            elif self.table is None:
                self.pending.append(data)

    def handle_endtag(self, tag):
        pos = next((i for i in range(len(self.stack) - 1, -1, -1) if self.stack[i][0] == tag), None)
        if pos is None:
            return
        if self._visible():
            if re.fullmatch(r"h[1-6]", tag):
                heading = _collapse("".join(self.pending))
                self.pending.clear()
                if heading:
                    level = int(tag[-1])
                    self.headings = [(i, h) for i, h in self.headings if i < level]
                    self.headings.append((level, heading))
                    self._add(heading, self.anchor)
            elif tag in ("td", "th") and self.cell is not None:
                self.row.append(_collapse("".join(self.cell)))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                if self.row:
                    self.table.append(self.row)
                self.row = None
            elif tag == "table" and self.table is not None:
                self._add(_markdown(self.table), self.anchor)
                self.table = self.row = self.cell = None
            elif tag in self._block or tag in {"main", "article", "section", "body"}:
                self._flush()
        del self.stack[pos:]
        active_anchor = next((marker for _, marker, skip in reversed(self.stack) if marker and not skip), None)
        # Preserve the nearest preceding heading anchor until a new one is seen.
        self.anchor = active_anchor or self.anchor


def _html(data):
    try:
        raw = data.decode("utf-8-sig")
    except UnicodeError:
        raw = data.decode("utf-8", errors="replace")
    parser = _Article(restrict_main=bool(re.search(r"<(?:main|article)(?:\s|>)", raw, re.I)))
    parser.feed(raw)
    parser.close()
    parser._flush()
    return parser.blocks


_HEAD = re.compile(
    r"^(?:(?P<num>\d{1,2}(?:\.\d{1,2})*)\.?\s+(?P<title>[A-Z][^.!?]{2,95})|"
    r"(?P<semantic>abstract|introduction|methodology|methods|related work|prior work|limitations|"
    r"experimental setup|evaluation|results|conclusion|conclusions|references|bibliography|appendix(?: [A-Z])?))$",
    re.I,
)


def _pdf_blocks(pages):
    blocks, path, chars = [], [], 0
    for page_num, text, tables in pages:
        chars += len(text) + sum(map(len, tables))
        if chars > MAX_TEXT:
            raise ParserError("PDF text exceeds limit")
        buffer = []
        def flush():
            text = "\n".join(buffer).strip()
            if text:
                blocks.append({"section_path": [heading for _, heading in path] or ["Document"],
                               "page": page_num, "anchor": None, "text": text})
            buffer.clear()

        for line in text.splitlines():
            clean = _collapse(line)
            match = _HEAD.fullmatch(clean)
            if match and (not match["num"] or len(clean.split()) <= 14):
                flush()
                level = 1 + match["num"].count(".") if match["num"] else 1
                path = [(i, heading) for i, heading in path if i < level]
                path.append((level, clean))
            buffer.append(line.rstrip())
        flush()
        for table in tables:
            if table:
                blocks.append({"section_path": ([heading for _, heading in path] or ["Document"]) + ["Table"],
                               "page": page_num, "anchor": None, "text": table})
    return blocks


def _pdf_fitz(data):
    import pymupdf
    # Some optional native library builds log diagnostics; stdout is the worker protocol.
    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    with pymupdf.open(stream=data, filetype="pdf") as document:
        if document.needs_pass or not 0 < len(document) <= MAX_PAGES:
            raise ParserError("encrypted or oversized PDF")
        for page in document:
            text = page.get_text(sort=True)
            tables = []
            if text.strip() and hasattr(page, "find_tables"):
                try:
                    for table in page.find_tables().tables:
                        tables.append(_markdown(table.extract()))
                except (RuntimeError, ValueError, AttributeError):
                    pass
            yield page.number + 1, text, tables


def _pdf_pypdf(data):
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data), strict=False)
    if reader.is_encrypted or not 0 < len(reader.pages) <= MAX_PAGES:
        raise ParserError("encrypted or oversized PDF")
    for number, page in enumerate(reader.pages, 1):
        try:
            text = page.extract_text(extraction_mode="layout")
        except (ValueError, KeyError, TypeError, NotImplementedError):
            text = page.extract_text()
        yield number, text, []


def _parse_worker(data, *, prefer_native=True):
    if data[:5] == b"%PDF-":
        warnings = []
        try:
            if not prefer_native:
                return "pypdf", _pdf_blocks(_pdf_pypdf(data)), ["PDF fallback: native parser timeout"]
            blocks = _pdf_blocks(_pdf_fitz(data))
            if not blocks:
                raise ParserError("native parser returned no text")
            return "pymupdf", blocks, warnings
        except (ImportError, ParserError, RuntimeError, ValueError, TypeError) as exc:
            warnings.append(f"PDF fallback: {type(exc).__name__}")
        return "pypdf", _pdf_blocks(_pdf_pypdf(data)), warnings
    if not re.search(rb"<(?:!doctype|html|head|body|main|article|section|h[1-6]|p)(?:\s|>)", data[:65536], re.I):
        raise ParserError("response is neither PDF nor HTML")
    return "html", _html(data), []


def _parse(data):
    if not data or len(data) > MAX_BYTES:
        raise ParserError("empty or oversized source")
    try:
        output = _run_worker("parse", content=data, timeout=PARSE_TIMEOUT)
    except ParserError as exc:
        if not data.startswith(b"%PDF-") or "timed out" not in str(exc) or _package_version("PyMuPDF") == "unavailable":
            raise
        output = _run_worker("parse", value="pypdf", content=data, timeout=PARSE_TIMEOUT)
    if len(output) > MAX_TEXT:
        raise ParserError("parsed text exceeds limit")
    engine, sections, warnings = json.loads(output)
    if sum(len(section["text"]) for section in sections) < 80:
        raise ParserError("source contains insufficient extractable text (OCR is not enabled)")
    for index, section in enumerate(sections, 1):
        section["section_id"] = f"s{index:05d}"
    return engine, sections, warnings


def _verified_pdf(root, relpath, expected):
    if not isinstance(relpath, str) or not ARCHIVE.fullmatch(relpath) or not SHA256.fullmatch(expected or ""):
        raise ParserError("local PDF has no valid archive path/digest")
    path = (root / relpath).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ParserError("archive path escapes repository")
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ParserError("local PDF exceeds size limit")
        with path.open("rb") as stream:
            content = stream.read(MAX_BYTES + 1)
    except OSError as exc:
        raise ParserError("local PDF unavailable") from exc
    if len(content) > MAX_BYTES or not content.startswith(b"%PDF-") or _digest(content) != expected:
        raise ParserError("local PDF signature or SHA-256 mismatch")
    return content


def _sources(document):
    arxiv_id = document.get("arxiv_id")
    if not arxiv_id and document.get("url"):
        p = urlsplit(document["url"])
        if p.hostname in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}:
            match = re.fullmatch(r"/(?:abs|html|pdf)/(\d{4}\.\d{4,5}(?:v[1-9]\d*)?)(?:\.pdf)?/?", p.path)
            arxiv_id = match[1] if match else None
    if isinstance(arxiv_id, str) and ARXIV_ID.fullmatch(arxiv_id):
        yield "arxiv_html", f"https://arxiv.org/html/{arxiv_id}"
    if document.get("archive_path"):
        yield "archived_pdf", document["archive_path"]
    if isinstance(arxiv_id, str) and ARXIV_ID.fullmatch(arxiv_id):
        yield "arxiv_pdf", f"https://arxiv.org/pdf/{arxiv_id}"
    if document.get("pdf_url"):
        yield "publisher_pdf", document["pdf_url"]
    if document.get("url"):
        yield "publisher", document["url"]


def _cached(path, doc_id, source, sha):
    data = _read_json(path)
    if not isinstance(data, dict):
        return None
    try:
        if (data["doc_id"] == doc_id and data["parser_version"] == PARSER_VERSION
                and data["requested_source"] == source and data["source_sha256"] == sha
                and isinstance(data["sections"], list) and data["sections"]
                and data["doc_text_hash"] == _digest(_json_bytes(data["sections"]))):
            return {**data, "cache_hit": True}
    except (KeyError, TypeError, ValueError):
        pass
    return None


def parse_document(root: Path, document: dict, *, offline: bool = False) -> dict:
    """Prefer arXiv HTML; validate archived bytes before use. Store parsed metadata/text only.

    HTTP entries revalidate after a bounded freshness window (by refetching). An
    offline run may reuse an already cached remote parse and labels that reuse.
    """
    root = Path(root)
    doc_id = document.get("doc_id")
    if not isinstance(doc_id, str) or not DOC_ID.fullmatch(doc_id) or doc_id in {".", ".."}:
        raise ParserError("invalid document identity")
    cache = root / ".cache" / "parsed_docs"
    cache.mkdir(parents=True, exist_ok=True)
    if not cache.resolve().is_relative_to(root.resolve()):
        raise ParserError("parse cache escapes repository")
    failures = []
    for kind, source in _sources(document):
        try:
            if kind == "archived_pdf":
                blob = _verified_pdf(root, source, document.get("content_sha256"))
                source_url = document.get("url")
            else:
                _url_parts(source)
                index = cache / f"url_{_digest(_json_bytes([doc_id, source]))}.json"
                mapping = _read_json(index)
                if isinstance(mapping, dict):
                    sha = mapping.get("sha256")
                    stamp = mapping.get("cached_at")
                    if (isinstance(sha, str) and SHA256.fullmatch(sha) and isinstance(stamp, (int, float))
                            and (offline or 0 <= time.time() - stamp < URL_CACHE_TTL)):
                        entry = _cached(cache / f"{doc_id}_{sha}.json", doc_id, source, sha)
                        if entry is not None:
                            return {**entry, "offline_cache": offline}
                if offline:
                    continue
                source_url, _, blob = _fetch(source)
                if kind.endswith("_pdf") and not blob.startswith(b"%PDF-"):
                    raise ParserError("PDF endpoint did not return PDF bytes")
                if kind == "arxiv_html" and (
                    blob.startswith(b"%PDF-") or not re.search(rb"ltx_document|ltx_article", blob[:65536], re.I)
                ):
                    raise ParserError("arXiv HTML response is not an article")
            sha = _digest(blob)
            pathname = cache / f"{doc_id}_{sha}.json"
            entry = _cached(pathname, doc_id, source, sha)
            if entry is None:
                engine, sections, warnings = _parse(blob)
                entry = {
                    "doc_id": doc_id, "source_url": source_url, "source_kind": kind,
                    "source_sha256": sha, "doc_text_hash": _digest(_json_bytes(sections)),
                    "parser_version": PARSER_VERSION, "parser_engine": engine, "sections": sections,
                    "requested_source": source, "byte_length": len(blob),
                    "warnings": [*failures, *warnings], "cache_hit": False,
                }
                _put_json(pathname, entry)
            if kind != "archived_pdf" and not offline:
                _put_json(index, {"sha256": sha, "cached_at": time.time()})
            return entry
        except (ParserError, OSError, ValueError) as exc:
            failures.append(f"{kind}: {str(exc)[:150]}")
    raise ParserError("; ".join(failures) or "no usable cached/archived source")


def _worker():
    try:
        if sys.argv[1] == "fetch":
            url, content_type, data = _retrieve(sys.argv[2])
            sys.stdout.buffer.write(_json_bytes({"url": url, "content_type": content_type}) + b"\n" + data)
        else:
            data = sys.stdin.buffer.read(MAX_BYTES + 1)
            with redirect_stdout(sys.stderr):
                output = _json_bytes(_parse_worker(data, prefer_native=sys.argv[2:] != ["pypdf"]))
            if len(output) > MAX_TEXT:
                raise ParserError("parsed text exceeds limit")
            sys.stdout.buffer.write(output)
    except Exception as error:
        if isinstance(error, ParserError):
            detail = str(error)
        else:
            detail = type(error).__name__
        print(detail[:150], file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    _worker()
