"""Read only unambiguous benchmark cells in Markdown or aligned PDF text."""
from decimal import Decimal
import re
import unicodedata


LABEL = re.compile(r"(?:benchmarks?(?: \(metric\))?|dataset(?:s)?)", re.I)
HEADER = re.compile(r"benchmarks? \(metric\)", re.I)
NUMBER = re.compile(r"(?:\d{1,3})(?:\.\d+)?\s*%?")
SCORE_LABEL = re.compile(r"(?P<bench>.+?)\s*\((?P<metric>pass@1|acc\.?|accuracy|resolved|em|exact match)\)", re.I)


def model_key(text):
    return re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text).casefold())


def _measurement(label, cells, column, quote):
    match = SCORE_LABEL.fullmatch(label.strip())
    if not match:
        return None
    values = [v.strip() for v in cells if v.strip() not in {"-", "—", "–"}]
    cell = cells[column].strip()
    if not NUMBER.fullmatch(cell) or not all(NUMBER.fullmatch(v) for v in values):
        return None
    nums = [Decimal(v.rstrip("%").strip()) for v in values]
    if not all(0 <= n <= 100 for n in nums):
        return None
    # Explicit '%' or a rate-type row on an evident 0–100 scale.
    # Do not guess scales for ratings, counts, untyped rows, or 0–1 fractions.
    if not cell.endswith("%") and (
        any(v.endswith("%") for v in values) or sum(n > 1 and "." in v for n, v in zip(nums, values)) < 2
    ):
        return None
    metric = "pass_at_1" if match["metric"].casefold() == "pass@1" else "score"
    return Decimal(cell.rstrip("%").strip()), match["bench"], metric, quote


def _column(models, names):
    names = {model_key(name) for name in names}
    matches = [i for i, model in enumerate(models) if model_key(model) in names]
    return matches[0] if len(matches) == 1 else None


def _markdown(lines, names):
    def cells(line):
        line = line.strip()
        return [v.strip() for v in line[1:-1].split("|")] if line.startswith("|") and line.endswith("|") else []

    for i in range(len(lines) - 2):
        headings, divider = cells(lines[i]), cells(lines[i + 1])
        if not headings or not LABEL.fullmatch(headings[0]) or len(headings) != len(divider):
            continue
        if not all(re.fullmatch(r":?-{3,}:?", s) for s in divider):
            continue
        idx = _column(headings[1:], names)
        if idx is None:
            continue
        for line in lines[i + 2:]:
            row = cells(line)
            if not row or len(row) != len(headings):
                break
            if item := _measurement(row[0], row[1:], idx, line.strip()):
                yield item


def _aligned(lines, names):
    for i in range(1, len(lines) - 3):
        # Support the common wrapped publisher PDF layout where "Benchmark
        # (Metric)" is its own line between two horizontally aligned headers.
        if not HEADER.fullmatch(lines[i].strip()):
            continue
        first = list(re.finditer(r"\S+", lines[i - 1]))
        last = list(re.finditer(r"\S+", lines[i + 1]))
        if not 2 <= len(first) == len(last) <= 12:
            continue
        if any(abs((a.start() + a.end()) - (b.start() + b.end())) > 12 for a, b in zip(first, last)):
            continue
        idx = _column([f"{a[0]} {b[0]}" for a, b in zip(first, last)], names)
        if idx is None:
            continue
        rows = []
        positions = None
        for line in lines[i + 2:]:
            if re.search(r"\b(?:table|figure)\s+\d+\s*[|:.]", line, re.I):
                break
            tokens = list(re.finditer(r"\S(?:.*?\S)?(?=\s{2,}|$)", line.rstrip()))
            if len(tokens) != len(first) + 1 or not SCORE_LABEL.fullmatch(tokens[0][0]):
                continue
            first_value = tokens[1].start()
            current = [s.start() - first_value for s in tokens[1:]]
            item = _measurement(tokens[0][0], [s[0] for s in tokens[1:]], idx, line.strip())
            if item:
                if positions is None:
                    positions = current
                if all(abs(a-b) <= 2 for a,b in zip(positions, current)):
                    rows.append(item)
        if len(rows) >= 2:
            yield from rows


def table_measurements(raw, names):
    lines = raw.splitlines()
    return [*_markdown(lines, names), *_aligned(lines, names)]
