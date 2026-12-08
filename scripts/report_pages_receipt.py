"""Stamp the catalog's Pages artifact, not the tracked catalog or README."""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sys

START = "<!-- PAGES-RECEIPT:START -->"
END = "<!-- PAGES-RECEIPT:END -->"


def stamp(html, repository, run_id, when):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not re.fullmatch(r"[0-9]+", run_id):
        raise ValueError("Invalid GitHub Actions run reference")
    if when.utcoffset() is None:
        raise ValueError("A timezone-aware receipt time is required")
    if html.count(START) != 1 or html.count(END) != 1 or html.index(START) > html.index(END):
        raise ValueError("Expected exactly one Pages receipt placeholder")
    utc = when.astimezone(timezone.utc)
    seen = f'<time datetime="{utc.isoformat(timespec="seconds")}">{utc:%Y-%m-%d %H:%M UTC}</time>'
    link = f'<a href="https://github.com/{repository}/actions/runs/{run_id}">Deployment run</a>'
    return html[:html.index(START)] + START + f"Snapshot packaged {seen} · {link}" + END + html[html.index(END) + len(END):]


if __name__ == "__main__":
    html_path = Path(sys.argv[1])
    html = html_path.read_text(encoding="utf-8")
    html_path.write_text(
        stamp(html, os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_RUN_ID"], datetime.now(timezone.utc)),
        encoding="utf-8",
    )
