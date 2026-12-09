"""Turn publisher Markdown/PDF snippets into plain, source-faithful prose."""

import html
import re

LINK = re.compile(r"!?\[([^\]\n]+)\]\(\s*(?:[^()\n]|\([^()\n]*\))*\)")
PARTIAL_MARKUP = re.compile(r"\[[^\]\n]+\]\([^\n]*$|\*{2,3}[^\n*]+$")
ALERT = re.compile(r"^\s*>\s*\[!(?:TIP|NOTE|IMPORTANT|WARNING|CAUTION)\]", re.I)
LEADERS = re.compile(r"\.(?:\s*\.){4,}")
CONTENTS = re.compile(r"\b(?:table\s+of\s+)?contents\b", re.I)
SECTION = re.compile(r"^\s*(?:#{1,6}\s*)?(?:\d+(?:\.\d+)*\.?\s+)?(?:introduction|contents|table of contents)\b", re.I)
ABSTRACT = re.compile(r"^\s*(?:#{1,6}\s*)?abstract\b[:.\s]*", re.I | re.M)
AUTHOR = re.compile(r"equal contribution|corresponding authors?|\b[\w.+-]+@[\w.-]+\.[a-z]{2,}", re.I)
FLAT_ABSTRACT = re.compile(r"\bAbstract\s*[:.—–-]?\s+(?=[A-Z])")
RELEASE_PROMO = re.compile(
    r"^Since the release of [\w.-]+, the community has embraced .+ with remarkable creativity\. "
    r"Built for efficient inference, .+ has already found its way into a wide range of new use cases ",
    re.I,
)
STRUCTURE = re.compile(r"^(?:---|\||!\[|\d+[.)]\s|[+-]\s)")


def source_text(value):
    text = (value or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\A\s*---[^\n]*\n.*?\n---[^\n]*(?:\n|$)", "", text, count=1, flags=re.S)
    text = re.sub(r"(?ms)^(`{3,}|~{3,})[^\n]*\n.*?^\1[ \t]*$", "", text)
    return re.sub(r"<!--.*?(?:-->|$)", "", text, flags=re.S).replace("-->", "")


def plain_prose(text, limit=560):
    text = re.sub(r"(?m)^\s*(?:>\s*)+", "", text)
    text = LINK.sub(r"\1", text)
    text = re.sub(r"`+([^`\n]+)`+", r"\1", text)
    text = re.sub(r"(\*{1,3})(?=\S)(.+?)(?<=\S)\1", r"\2", text)
    text = re.sub(r"(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)", r"\2", text)
    if partial := PARTIAL_MARKUP.search(text):
        # Old stored excerpts can end inside a link or emphasis token.
        prefix = text[:partial.start()]
        sentences = list(re.finditer(r"[.!?](?=\s+[A-Z]|$)", prefix))
        label = re.match(r"\[([^\]]+)\]", partial.group())
        if sentences:
            text = prefix[:sentences[-1].end()]
        else:
            text = prefix + (label.group(1) if label else partial.group().strip("*"))
    text = re.sub(r"<[^>]{0,300}>", " ", text)
    text = " ".join(html.unescape(text).split())
    if len(text) <= limit:
        return text
    fragment = text[: limit + 1].rsplit(" ", 1)[0]
    return fragment if 0 < len(fragment) <= limit else text[:limit]


def abstract_prose(text):
    match = ABSTRACT.search(text)
    flat = False
    if not match:
        match = FLAT_ABSTRACT.search(text)
        if not match or not AUTHOR.search(text[:match.start()]):
            return ""
        flat = True
    lines = []
    for line in text[match.end():].splitlines():
        if SECTION.match(line) and (LEADERS.search(line) or not re.search(r"[.!?]\s+[A-Z]", line)):
            break
        if LEADERS.search(line) and re.search(r"\d+\s*$", line):
            break
        lines.append(line)
    prose = plain_prose(" ".join(lines))
    if flat and prose and not prose.endswith((".", "!", "?")):
        tail = list(re.finditer(r"[.!?](?=\s+[A-Z]|$)", prose))
        if tail:
            prose = prose[:tail[-1].end()]
    return prose


def editorial_excerpt(value, *, qualifies=None):
    """Select prose without requesting source documents or fabricating summaries."""
    text = source_text(value)
    if (abstract := abstract_prose(text)) and (qualifies is None or qualifies(abstract)):
        return abstract
    for block in re.split(r"\n[ \t]*\n", text):
        block = re.sub(r"(?m)^#{1,6}[ \t]+[^\n]*\n?", "", block).strip()
        if not block or ALERT.match(block) or STRUCTURE.match(block):
            continue
        if LEADERS.search(block) or (CONTENTS.search(block[:190]) and re.search(r"\b\d+\s+[A-Z]", block)):
            continue
        if LINK.search(block) and not LINK.sub("", block).strip(" \t\n·•|,;–—/-"):
            continue
        if AUTHOR.search(block) and not re.search(r"[.!?]\s+(?:This|The model|We)\b", block):
            continue
        if (prose := plain_prose(block)) and not RELEASE_PROMO.match(prose) and (
            qualifies is None or qualifies(prose)
        ):
            return prose
    return ""
