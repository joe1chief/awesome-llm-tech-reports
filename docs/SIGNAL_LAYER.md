# Phase 6 · Research signals

The Signal Layer uses a **sampled public research corpus** independently of the
Core evidence graph. It ranks which mechanisms may deserve investigation, not
which technologies will be adopted. It never writes a signal or prediction back
into the Core facts.

- arXiv scans six categories, with queries generated from the seed taxonomy,
  explicit request and date bounds, one connection and at least three seconds
  between requests. Cached query pages retain v1 dates separately from the
  actual retrieved abstract revision and observation time.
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

The weekly workflow is on the default branch only. It uses a 14-day window and
a repo-scoped cache for public raw metadata. By default it retains verified
outputs as an artifact; set `REPORTS_SIGNAL_AUTO_PUBLISH=true` to allow an
automatic commit and Pages deployment after checks. Use manual 36-month collections
to prime the cold cache; a weekly run refuses to replace broader published coverage
with a cold-start sample. A concurrent change to main stops publication rather than force-pushing.

Raw acquisitions and point-in-time capture tables stay under
`.cache/signal_layer/`. Only compact watchlist and trajectory JSON, dated
prediction metadata and the backtest report are tracked. An empty or inconclusive
historical comparison is reported as **N/A**, not as zero or a confirmed win.
