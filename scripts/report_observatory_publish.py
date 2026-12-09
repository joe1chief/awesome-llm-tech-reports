"""Publish fully validated Observatory snapshots without blocking the catalog on a scan failure."""
from __future__ import annotations

import argparse
import hashlib
from html import escape
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from pypdf import __version__ as parser_version

from report_design import colophon
from report_catalog import CATALOG, ROOT, put

VIEW = ROOT / "docs/observatory"
HTML_FILES = ("index.html", "landscape.html", "corpus.html", "topics.html")
DATA_FILES = ("matrix.json", "archive-cooccurrence.json", "corpus.json", "topics.json")
STAGES = (("matrix", "report_observatory_matrix.py"), ("archive", "report_observatory_archive.py"),
          ("corpus", "report_observatory_corpus.py"), ("topics", "report_observatory_topics.py"))
TIMEOUT_SECONDS = 120
COPY_FILES = HTML_FILES + DATA_FILES
MISSING = f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Observatory snapshot unavailable</title>
<link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css">
<body class="almanac-reading"><h1>No verified Observatory snapshot available</h1>
<p>The report catalog can still be updated independently.</p>
<p><a href="status.html">Details and snapshot status</a> · <a href="../">Technical reports catalog</a></p><footer>{colophon()}</footer></body></html>
"""


class SnapshotError(ValueError):
    def __init__(self, stage):
        self.stage = stage
        super().__init__(f"Observatory snapshot failed during {stage}")


def snapshot_hash(directory, *, allow_pre_topics=False):
    legacy = allow_pre_topics and not any((directory / name).exists() for name in ("topics.html", "topics.json"))
    for name in (HTML_FILES[:-1] if legacy else HTML_FILES):
        if not (directory / name).is_file() or "<!doctype html>" not in (directory / name).read_text(encoding="utf-8"):
            raise SnapshotError("verify_bundle")
    try:
        matrix = json.loads((directory / DATA_FILES[0]).read_text(encoding="utf-8"))
        graph = json.loads((directory / DATA_FILES[1]).read_text(encoding="utf-8"))
        left, right = matrix["audit"]["catalog_sha256"], graph["catalog_sha256"]
        corpus = json.loads((directory / DATA_FILES[2]).read_text(encoding="utf-8"))
        topic_hash = left if legacy else json.loads((directory / DATA_FILES[3]).read_text(encoding="utf-8"))["catalog_sha256"]
        if left != right or left != corpus["catalog_sha256"] or left != topic_hash or not re.fullmatch(r"[a-f0-9]{64}", left):
            raise SnapshotError("verify_bundle")
    except (OSError, UnicodeError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise SnapshotError("verify_bundle") from exc
    return left


def status_page(status):
    state = status["state"]
    if state == "current":
        title = "Verified Observatory snapshot"
        note = "Archive outputs match this catalog version. Evidence Atlas and research signals show their own snapshot dates."
    elif state == "stale":
        title = "Showing the last verified snapshot"
        note = "The Observatory refresh failed. The report catalog can continue to update separately."
    else:
        title = "No verified Observatory snapshot"
        note = "The Observatory refresh failed before a usable snapshot was available."
    details = (" · " + str(status["failure_stage"])) if status["failure_stage"] else ""
    labels = {"current": "var(--bg-plate)", "stale": "var(--bg-subtle)", "unavailable": "var(--bg-subtle)"}
    current = status["catalog_sha256_current"][:12]
    shown = (status["published_catalog_sha256"] or "none")[:12]
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Observatory snapshot status</title><link rel="stylesheet" href="../css/almanac-fonts.css" media="print" onload="this.media='all'"><link rel="stylesheet" href="../css/almanac.css">
<style>body{{margin:0;background:{labels[state]};color:var(--ink-primary);font:14px/1.25 var(--font-sans);padding:9px 12px;}}
p{{margin:.22em 0 0;}} a{{color:var(--accent-cobalt)}}</style>
<strong id="state">{title}</strong><p id="note">{note}</p>
<p>Catalog: <code id="catalog">{current}</code> · Shown: <code>{shown}</code>{escape(details)}
 · <a href="status.json" target="_top">JSON</a></p>
<script>
if (/^https?:$/.test(location.protocol)) {{
  fetch("../data/catalog-version.json", {{cache:"no-cache"}}).then(r => r.ok ? r.json() : null).then(data => {{
    const hash = data?.catalog_sha256;
    const shown = {json.dumps(status["published_catalog_sha256"])};
    if (!/^[a-f0-9]{{64}}$/.test(hash ?? "")) return;
    document.getElementById("catalog").textContent = hash.slice(0,12);
    if (shown && hash !== shown) {{
      document.body.style.background = "var(--bg-subtle)";
      document.getElementById("state").textContent = "Showing a previous verified snapshot";
      document.getElementById("note").textContent = "The catalog is newer than the archived Observatory outputs. Evidence Atlas dates are shown separately.";
    }}
  }}).catch(() => {{}});
}}
</script></html>"""


def publish_snapshot(out, current_hash, build_outputs, *, strict):
    """Both generators write into staging; never publish a partial result."""
    failure = None
    with TemporaryDirectory(prefix="observatory-build-") as temp:
        staging = Path(temp)
        try:
            build_outputs(staging)
            if snapshot_hash(staging) != current_hash:
                raise SnapshotError("verify_bundle")
        except (SnapshotError, OSError, UnicodeError) as exc:
            failure = exc.stage if isinstance(exc, SnapshotError) else "verify_bundle"
            if strict:
                raise SnapshotError(failure) from exc
        if not failure:
            state, shown = "current", current_hash
            for name in COPY_FILES:
                put(out / name, (staging / name).read_text(encoding="utf-8"))
        else:
            try:
                shown = snapshot_hash(out, allow_pre_topics=True)
            except (SnapshotError, OSError, UnicodeError):
                shown = None
            state = "stale" if shown else "unavailable"
            if not shown:
                for name in HTML_FILES:
                    put(out / name, MISSING)
                for name in DATA_FILES:
                    (out / name).unlink(missing_ok=True)
    status = {"version": 1, "state": state, "catalog_sha256_current": current_hash,
              "published_catalog_sha256": shown, "failure_stage": failure}
    if state == "current":
        status["pdf_parser"] = f"pypdf {parser_version}"
    elif shown and (prior_status := out / "status.json").is_file():
        try:
            previous = json.loads(prior_status.read_text(encoding="utf-8"))
            if previous.get("published_catalog_sha256") == shown and previous.get("pdf_parser"):
                status["pdf_parser"] = previous["pdf_parser"]
        except (OSError, UnicodeError, ValueError, AttributeError):
            pass
    put(out / "status.json", json.dumps(status, sort_keys=True, indent=2) + "\n")
    put(out / "status.html", status_page(status))
    return status


def generate(staging):
    for stage, filename in STAGES:
        try:
            subprocess.run([sys.executable, str(ROOT / "scripts" / filename), "build", "--output-dir", str(staging)],
                           check=True, timeout=TIMEOUT_SECONDS, cwd=ROOT)
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError) as exc:
            raise SnapshotError(stage) from exc


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("strict", "isolate"))
    p.add_argument("--output-dir", type=Path, default=VIEW)
    args = p.parse_args()
    current_hash = hashlib.sha256((ROOT / CATALOG).read_bytes()).hexdigest()
    s = publish_snapshot(args.output_dir, current_hash, generate, strict=args.mode == "strict")
    if s["state"] == "current":
        print("Observatory: verified snapshot ready")
    else:
        print(f"::warning::Observatory is {s['state']} after {s['failure_stage']}; continuing catalog publication")


if __name__ == "__main__":
    main()
