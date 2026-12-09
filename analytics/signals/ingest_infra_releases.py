"""Collect public GitHub release-note observations, without promoting mentions to implementations."""

import argparse
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from analytics.extraction.taxonomy import load_taxonomy, normalize_label
from analytics.signals.ingest_openalex import (
    CACHE, ROOT, NoRedirect, ProviderError, _in_cache, _now, read_jsonl, write_jsonl,
)

DEFAULTS = (
    "vllm-project/vllm", "sgl-project/sglang", "ai-dynamo/dynamo", "llm-d/llm-d",
    "NVIDIA/Megatron-LM", "NVIDIA/TensorRT-LLM",
)
SUPPORT = re.compile(
    r"^\s*(?:[-+#>]+\s*|feat(?:\([\w.-]+\))?:\s*)*(?:add(?:s|ed)?\s+(?:native\s+|initial\s+)?support\s+for|"
    r"introduc(?:e|es|ed)\s+support\s+for|enable(?:s|d)?\s+support\s+for|"
    r"now\s+supports?|implement(?:s|ed)?|support(?:s|ed)?)\s+(?:(?:the|a|an)\s+)?$"
)
NEGATIVE_OR_INCOMPLETE = re.compile(
    r"\b(?:not|no|never|disable\w*|remov\w*|revert\w*|deprecat\w*|workaround|"
    r"experimental|preview|partial|propos\w*|future|plan\w*|"
    r"drop\w*|fix\w*|refactor\w*|test\w*|documentation|docs|benchmark\w*)\b"
)
CLAUSE = re.compile(r"[.;!?](?:\s|$)")


def _patterns(concepts):
    patterns = []
    for row in concepts:
        for term in dict.fromkeys([row["canonical_name"], *row["aliases"]]):
            norm = normalize_label(term)
            # Deliberately keep ambiguous abbreviated release notes out of this label source.
            if len(re.sub(r"[^\w]", "", norm)) > 4:
                patterns.append((row["concept_id"], re.compile(r"(?<!\w)" + re.escape(norm) + r"(?!\w)")))
    return patterns


def signals(title, body, taxonomy):
    """Literal term and affirmative verb in one bounded same-subject clause."""
    source = [title, *body.splitlines()]
    patterns = _patterns(taxonomy)
    selected = {}
    for line in source:
        if not 3 < len(line.strip()) <= 480:
            continue
        normal = normalize_label(line.strip())
        normal = re.sub(r"[*`]", "", normal)
        for cid, pat in patterns:
            for clause in CLAUSE.split(normal):
                hit = pat.search(clause)
                if not hit:
                    continue
                affirmative = (
                    not NEGATIVE_OR_INCOMPLETE.search(normal)
                    and not re.search(r"https?://", clause[:hit.start()])
                    and SUPPORT.search(clause[:hit.start()])
                )
                kind = "release_note_support" if affirmative else "mention"
                existing = selected.get(cid)
                if existing and (existing["kind"] == kind or existing["kind"] == "release_note_support"):
                    continue
                selected[cid] = {
                    "concept_id": cid, "kind": kind, "quote": line.strip(),
                    "evidence_scope": "release_note_assertion_not_independent_runtime_validation",
                }
    return [selected[k] for k in sorted(selected)]


class Github:
    def __init__(self, token=None, transport=None, *, max_requests=25, pause=time.sleep):
        self.token = token
        self.transport = transport or build_opener(NoRedirect()).open
        self.max_requests = max_requests
        self.requests = 0
        self.pause = pause

    def page(self, repo, number):
        if self.requests >= self.max_requests:
            raise ProviderError("request_limit")
        if repo not in DEFAULTS:
            raise ValueError("Unexpected release source")
        url = f"https://api.github.com/repos/{repo}/releases?" + urlencode({"per_page": 100, "page": number})
        headers = {
            "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "llm-tech-reports-observatory/1.0",
        }
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        if self.requests:
            self.pause(1.0)
        self.requests += 1
        try:
            with self.transport(Request(url, headers=headers), timeout=20) as response:
                data = response.read(16_000_001)
                if len(data) > 16_000_000:
                    raise ProviderError("response_too_large")
                parsed = json.loads(data)
                if not isinstance(parsed, list):
                    raise ProviderError("unexpected_releases_response")
                return parsed
        except HTTPError as exc:
            raise ProviderError(f"http_{exc.code}") from None
        except (OSError, URLError, ValueError):
            raise ProviderError("github_transport_or_json") from None


def collect(client, prior, taxonomy, *, since, until, per_repo=3, repos=DEFAULTS, now=_now):
    rows = list(prior)
    known = {(r["repo"], r["release_id"], r["source_sha256"]) for r in prior}
    status = {}
    for repo in repos:
        outcome = "page_limit"
        for i in range(1, per_repo + 1):
            try:
                page = client.page(repo, i)
            except ProviderError as exc:
                outcome = str(exc)
                break
            for rel in page:
                if (not isinstance(rel, dict) or rel.get("draft") is not False
                        or rel.get("prerelease") is not False):
                    continue
                stamp = rel.get("published_at")
                if not isinstance(stamp, str):
                    continue
                try:
                    day = datetime.fromisoformat(stamp.replace("Z", "+00:00")).date()
                except ValueError:
                    continue
                tag, rid = rel.get("tag_name"), rel.get("id")
                if not since <= day <= until or not isinstance(tag, str) or type(rid) is not int:
                    continue
                url = rel.get("html_url")
                if not isinstance(url, str) or not url.lower().startswith(f"https://github.com/{repo}/releases/tag/".lower()):
                    continue
                title, body = rel.get("name") or "", rel.get("body") or ""
                if not isinstance(title, str) or not isinstance(body, str):
                    continue
                serialized = json.dumps([tag, stamp, title, body], ensure_ascii=False, separators=(",", ":"))
                digest = sha256(serialized.encode()).hexdigest()
                key = (repo, rid, digest)
                if key in known:
                    continue
                known.add(key)
                picked = signals(title, body, taxonomy)
                rows.append({
                    "repo": repo, "framework": repo, "tag": tag, "release_id": rid, "url": url,
                    "published_at": stamp, "observed_at": now(), "source_sha256": digest, "title": title,
                    "body": body, "signals": picked,
                })
            # GitHub sorts by release creation time; do not truncate early by published date.
            if len(page) < 100:
                outcome = "exhausted"
                break
        status[repo] = outcome
    return sorted(rows, key=lambda r: (r["repo"], r["release_id"], r["observed_at"])), {
        "requests": client.requests, "outcomes": status, "observations": len(rows),
        "new_observations": len(rows) - len(prior), "complete": all(s == "exhausted" for s in status.values()),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", type=date.fromisoformat, required=True)
    parser.add_argument("--until", type=date.fromisoformat, default=datetime.now(timezone.utc).date())
    parser.add_argument("--output", type=Path, default=CACHE / "infra_releases.jsonl")
    parser.add_argument("--max-pages", type=int, default=3)
    parser.add_argument("--max-requests", type=int, default=25)
    parser.add_argument("--taxonomy", type=Path, default=ROOT / "data/taxonomy/seed_taxonomy.yaml")
    args = parser.parse_args(argv)
    if args.since > args.until or not 1 <= args.max_pages <= 24 or not 1 <= args.max_requests <= 100:
        parser.error("invalid date or request bounds")
    _in_cache(args.output)
    result, receipt = collect(Github(os.environ.get("GITHUB_TOKEN"), max_requests=args.max_requests),
                              read_jsonl(args.output), load_taxonomy(args.taxonomy)["concepts"],
                              since=args.since, until=args.until, per_repo=args.max_pages)
    write_jsonl(args.output, result)
    print(json.dumps(receipt, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
