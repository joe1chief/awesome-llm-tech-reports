# Phase 6 · Research signals

The Signal Layer uses a **sampled public research corpus** independently of the
Core evidence graph. It ranks which mechanisms may deserve investigation, not
which technologies will be adopted. It never writes a signal or prediction back
into the Core facts.

- arXiv scans six categories, with queries generated from the seed taxonomy,
  explicit request and date bounds, one connection and at least three seconds
  between requests. Cached query pages retain v1 dates separately from the
  actual retrieved abstract revision and observation time. Completed configured
  query batches are counted by original root, not pagination leaves. When a
  network error or request cap interrupts a root, its pages are queried anew;
  only fully closed roots with a consistent collection identity are reusable.
- OpenAlex performs DOI, arXiv ID or unique exact-title alignment with
  conservative conflict checks. When a key is supplied, the collector checks
  free usage first and refuses paid prepaid accounts. The legacy
  `OPENALEX_MAILTO` setting is accepted for compatibility but does not grant
  quota. Affiliation and citation coverage may be partial and is not a zero.
- Framework release notes count as publisher support evidence only when
  affirmative and directly scoped. A mention or proposed/experimental feature
  is not a typed adoption edge or an independent runtime validation.
- Partial scans do not imply complete coverage or negative labels. The
  descriptive trajectory groups papers visible now by v1 publication month.
  Training and rolling backtests instead use immutable contemporaneous captures,
  not today's revisions, affiliation lists or total citations. At a cutoff
  within a year, the whole current-year citation bucket is excluded. Growth
  and burst use complete calendar months, not the partial current month. A newly
  observed but undated old disclosure cannot count as a new adoption outcome.
- For 6- and 12-month windows, watch priority combines interpretable
  feature ranks; the baselines are paper volume, growth, and frontier-lab share.
  Sufficient covered examples and temporally independent calibration are
  required before optional logistic/HGB models can emit probabilities. The Atlas
  displays ranking tiers and evidence, not an uncalibrated percentage.

## Run and verify

```sh
uv run python -m analytics.signals.ingest_arxiv --since 2023-12-09 --until 2026-12-09 --max-requests 45
uv run python -m analytics.signals.ingest_openalex --max-requests 45
uv run python -m analytics.signals.ingest_infra_releases --since 2023-12-09 --max-pages 2
uv run python -m analytics.signals.build_signal_layer --emit
uv run python -m analytics.evaluation.backtest_crossing
make check atlas-check observatory-check observatory-publish
```

Only set credentials as process environment or GitHub Actions Secrets. No API
key or request containing the key is committed. GitHub Actions can provide its
built-in `GITHUB_TOKEN`; a shared personal token is not required.

### Resume a weekly collection

Run **Observatory public research signals** on the default branch with
`mode=collect` and `lookback=14d`. The Tuesday 19:17 UTC run uses these settings.
Thursday at 07:17 UTC it checks for unfinished weekly queries or a missing
historical sample. If neither needs work, it makes no provider calls.
Use `mode=check` to verify the published files offline.

The default budget is 45 sequential arXiv requests per run, including retries
and history repairs. The maximum is 96. Requests start at least six seconds
apart. A 429 without a valid `Retry-After` triggers waits of 30, 60 and 120
seconds. Both HTTP dates and delay seconds are supported. A longer cooldown
is saved for the next run. Each arXiv phase stops starting requests after ten
minutes. An incomplete primary scan fails its completeness check and blocks
the build. Inspect `pending_queries`, `rate_limited`, `retry_at` (Unix time),
and `cached_pages_reused` in its log.

The 14-day, manual 36-month and history scans keep separate checkpoints in
`.cache/signal_layer/`. Repeating a lookback resumes the same dates. A closed
query is reused only if its taxonomy, pagination and collection identity still
match. An incomplete query restarts at its first page. The collector accepts the
previous shared v2 receipt and saves each newly closed query before moving on.

### Recover lost history

Select `mode=restore` for a cache-only batch. It cannot publish. The collector
first merges available `arxiv.parquet` records into the index by paper ID.
It then samples the published date range in intervals of up to 183 days across
the taxonomy. The weekly job uses its remaining requests for the same repair.
If the summary says `Ready = False`, the cache is saved and no candidate is built.
Repeat `restore` to continue. Once ready, this mode also requests bounded
OpenAlex and release-note enrichment over the historical window.

Recovery requires the published number of distinct papers by the old cutoff
and a first publication date at least as early as the published one. New
observations keep their actual retrieval times. Meeting those two thresholds
does not reconstruct the original paper list or complete all historical queries.
The history receipt reports the sample threshold and query completion separately.
Use `collect` to build a verified candidate after recovery. By default it remains
an artifact. Automatic commits and Pages deployment require
`REPORTS_SIGNAL_AUTO_PUBLISH=true`, a current base and the existing coverage checks.

Raw acquisitions and point-in-time capture tables stay under
`.cache/signal_layer/`. Only compact watchlist and trajectory JSON, dated
prediction metadata and the backtest report are tracked. An empty or inconclusive
historical comparison is reported as **N/A**, not as zero or a confirmed win.

### Seed vocabulary and organization identity

- The active user-provided seed lives at `data/taxonomy/seed_taxonomy.yaml`.
  New closed-set extraction receives IDs, names, aliases, node types, and definitions
  grouped by the declared problem group. Multiple domains remain explicit tags.
- The original Phase 2 pilot keeps its hash-pinned vocabulary. Neither existing
  evidence nor concept IDs are relabeled by alias. Old Phase 3/4 snapshots remain
  readable; new displays group newly verified facts by the active seed.
- Phase 6 gates both short acronyms and declared ambiguous terms on nearby required
  context and rejects nearby exclusion anchors. arXiv search terms are recall candidates;
  only the deterministic match counts toward a signal.
- The shared institution table is `data/taxonomy/frontier_institutions.yaml`. The
  OpenAlex importer preserves all joint affiliations and uses the exact OpenAlex ID
  first. It searches for missing IDs using configured display names and caches exact,
  unambiguous results in `.cache/signal_layer/institution_id_cache.json`. No raw
  response or credential is written to that cache. Papers without known affiliations
  are excluded from the frontier-share denominator. Papers with several flagship
  institutions count once.
- Phase 1 can emit a read-only publisher join for the disclosure and design matrices:
  `uv run python -m analytics.normalization.build_release_units --institution-map`.
  Unknown publishers retain their name and have a null canonical institution ID.
  For a deliberately scoped lookup, add `--institution <slug>` and a separate
  `--output .cache/signal_layer/<cohort>.jsonl` path to the OpenAlex command.
  The broad signal refresh stays unfiltered by institution to retain its denominator.
- A changed seed does not authorize bulk LLM replay. Deep Track reports the new
  scope in dry-run; live publication fails closed until the verified cohort has
  been explicitly migrated.
