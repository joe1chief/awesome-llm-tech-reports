# Technical Observatory V2

## Two tracks

| Track | Cadence | Work | Publication |
| --- | --- | --- | --- |
| Fast | GitHub Actions cron `23 */8 * * *` UTC | Catalog/source metadata, deterministic ReleaseUnit and DisclosureTier projection, timeline, bounded legacy Observatory update | Existing catalog/Pages flow. No API key or LLM calls. |
| Deep | Cron `41 17 * * *` UTC or manual dispatch | Bounded Tier 1/2 checks, changed-source extraction, quote and numeric validation, evidence graph, statistics, radar/briefs data, dated archive | Dry-run initially; opt into artifact, PR, or direct publication. |

Fast writes `data/normalized/live/` only when catalog/override inputs change, keeping the Phase 1–3 pilot reproducible. Its legacy mirror pointers stay valid; new publisher PDFs are linked, not mirrored. A successful workflow does not imply the source or retry queue was complete. The scheduler may delay runs.

Deep starts from a single commit and validates a previous sealed ledger (or the untouched pilot pair). It selects a bounded number of checks, not a fixed number of paid requests. It skips pinned matching sources, rotates checks of mutable URLs, and does not ask the extractor to repeat a matching source digest, parser version and binding. Scope, taxonomy or source changes invalidate reuse. Chunk-level parsed/extractor caches and request accounting live under `.cache/` in the execution environment; hosted runners do not share raw full-text caches. Cross-run reuse on hosted runners comes from the checked document ledger. A partial response is not admitted as a complete document. A transient fetch failure preserves only the prior verified source version; a known newer incompatible revision does not inherit the old facts.

Deep stages compact JSON/JSONL with source hashes, exact excerpts, model usage and stable identifiers. It regenerates the observed layers and derives labeled hypotheses separately; this scheduled graph build uses no extra hypothesis-generation calls. Publication verifies the whole digest allowlist, one immutable UTC snapshot per day, the matching commit, and a reproducible Atlas. New document/graph coverage is shown against its date and catalog digest, not silently substituted for the live foreground catalog.

## Running locally

```sh
uv sync --group phase2-pdf
make check
make phase5-preview
python -m http.server 8194 --bind 127.0.0.1 --directory docs
# /observatory/atlas/
```

The preview performs no source requests or model calls from Deep Track. `--live` requires an empty staging output directory, the current UTC date and exactly one of `--max-cost-usd <amount>` and `--no-cost-cap`. It writes a staged delta, never pushes or changes credentials. Human reviewers or the authorized workflow can apply it only to the exact base commit.

### GitHub configuration

- `REPORTS_AUTO_REFRESH` and `REPORTS_DATABASE_URL` retain their previous roles for Fast Track.
- Deep reads GitHub Secrets `LLM_API_KEY`, optionally `LLM_BASE_URL` and `LLM_MODEL`. The old Phase 2 environment-only key is not implicitly copied. Supply `LLM_INPUT_USD_PER_MTOK` and `LLM_OUTPUT_USD_PER_MTOK` for non-default model/endpoint combinations. Do not put a secret into Git, job logs, CLI arguments or generated data.
- Set `REPORTS_DEEP_LIVE=true` only when ready for real calls. Set `REPORTS_DEEP_MAX_DOCS` (default 5 checks); choose `REPORTS_DEEP_MAX_COST_USD` or explicitly opt into uncapped scheduling with `REPORTS_DEEP_ALLOW_UNCAPPED=true`. There is no implicit USD cap.
- Scheduled `REPORTS_DEEP_PUBLISH` accepts `artifact` (default), `pr`, `direct`. Manual dispatch has equivalent explicit inputs. PR mode requires the repository setting allowing the Actions token to create PRs; the generated PR may require workflow approval. Direct mode also requires `REPORTS_DEEP_ALLOW_DIRECT=true` and existing branch/Pages permissions; it never bypasses branch protection. A concurrent main change stops release and leaves the candidate artifact for review; no force push. Deployment checks the revision again before release.

## Hot data, cold assets

- Immutable pilot: `data/normalized/`, `data/extracted/`, `data/graph/`, `data/hypotheses/` and `data/phase3_inputs/`.
- Incremental: `data/normalized/live/`, the sealed `deep/` subdirectories, and `data/snapshots/YYYY-MM-DD/`. The active pointer switches only after the bundle verifies.
- Cold data: `.cache/`, parsed pages, original PDFs, Parquet, DuckDB and credentials do not belong in new Git changes. Existing archive compatibility URLs are retained.

```sh
uv run python -m analytics.storage.sync_artifacts export --output .cache/exports/phase5-preview
uv run python -m analytics.storage.sync_artifacts audit --staged
```

The optional export writes Parquet, a Dataset Card and a SHA-256 manifest. Use the CLI's explicit `publish-hf` (requires `HF_TOKEN` and the optional `huggingface-hub` package) or `publish-github` (requires `GH_TOKEN` or `GITHUB_TOKEN` plus an existing release). Inspect the dataset card, permissions and matching source licenses before publishing.

## Human review and prediction backtest

1. Review `data/staging/deep/candidate_concepts.jsonl` against the publisher's exact quotation. Decide whether to merge with an existing concept, add a scoped alias, propose a new ID, or reject. Proposals do not update the taxonomy automatically.
2. Inspect the Job Summary and `data/quarantine/deep/rejected.jsonl`. Record reason, model/prompt or source revision, attempted correction, and outcome. Never add rejected rows directly to the fact graph.
3. Copy `data/eval/golden_set_template.jsonl` to a reviewed JSONL after inspecting the pinned sources. Mark independently reviewed scopes, not predictions as ground truth. Run `uv run python -m analytics.evaluation.eval_extraction --input path/to/reviewed.jsonl`.
4. Keep contemporaneous captures in Git. Run `uv run python -m analytics.evaluation.backtest_prediction --cutoff YYYY-MM-DD --through YYYY-MM-DD` once two verified snapshots bracket an outcome window. Use only frozen candidates and document versions; absent labels, missing versions and lost coverage are not negative observations. See the [initial coverage report](../reports/backtest_baseline.md).

## Phase 6 public research layer

See [Signal Layer](SIGNAL_LAYER.md) for the separate weekly collector, cost controls and abstaining backtest.
