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

The v1.0 registry currently contains **55** rows in five categories (the count is
of registry entities, not distinct legal employers; some rows are grouped).
OpenAlex ID wins over exact provider display name, then regexes match only
`authorships[].raw_affiliation_strings`. Exclusions apply to that affiliation
text, not paper abstracts. The cache stores exact results per search name,
with bounded lookup work in each job; reruns resume unqueried names. A
`--institution` filter is optional and uses canonical OpenAlex institution IDs,
without dropping other authors' affiliations from matching papers.
GitHub owners can associate a code link or framework release with one or more
entities; those links are not paper affiliations. Fresh enrichment receipts
pin the registry hash; old affiliations with no current registry receipt do not
count in the new flagship-share denominator. The 6-month institution count
itself remains a union of observed IDs.

Both Atlas matrices read the generated `institution-display.json` join from the
same registry as the Phase 1 `--institution-map` export. The display join
leaves source publisher strings, sealed evidence, and historical signal
snapshots intact. Unknown publisher labels keep their original spelling.
