# Foundation Model Observatory: Phase 1

This module adds an evidence layer alongside the release catalog. It neither changes catalog entries nor runs automatic extraction or prediction on the live site.

| Stage | Output | Release gate |
| --- | --- | --- |
| 1. Evidence foundation | Catalog audit, four-domain taxonomy, v1 evidence contract, checked source samples | Immutable cited bytes, correct model scope, quote resolves at cited PDF page |
| 2. Descriptive analytics | Four-domain evidence and disclosure matrices | Explicit denominators and missingness; publisher reports are not independent results |
| 3. Temporal graphs | Mention co-occurrences and evidence-backed relations as separate layers | Reproducible time cuts and versioned evidence |
| 4. Topics | Inference efficiency and agent evaluation | Each assertion links to the evidence layer |
| 5–7. Research radar and evaluation | Candidate hypotheses, time-split baselines and prospective evaluation | Hypotheses never enter the factual graph; frozen inputs and no leakage |

Inspired by [*Predicting new research directions in materials science using large language models and concept graphs*](https://doi.org/10.1038/s42256-026-01206-y): keep extraction, concept normalization, and prediction separable. Co-occurrence is only a mention signal. It is not adoption, evidence of a mechanism, or a claim of novelty.

## Reproduce

```sh
make observatory-audit
make observatory-check
uv run python scripts/report_observatory.py candidates qwen2-5-1m --max-pages 8
```

The audit and validator are offline. The extraction sample emits alias matches from existing pinned archives, bounded by PDF size and page count. Its output is **unreviewed mentions** on stdout; it cannot write evidence, run queries against providers, or call a model. Neither this candidate output nor the current word cloud may be counted as technique adoption.

## Catalog baseline

Snapshot: catalog bytes at main commit `2819727e5d1a3db4e7647156c4071137758e568f` (SHA-256 `97b8b0bd74c3b17099c1d9f84f6a83a15745d9a540b43b70c71649d9ab42c13b`). The audit recomputes against whatever catalog is checked out and reports its hash. A release row is the unit; follow-up events and models outside the catalog are not included.

- **375** release rows: **371** link a catalog document, **4** do not.
- **346** distinct catalog document identifiers, not a deduplicated external corpus or a PDF count.
- **111** distinct referenced local PDF paths; this does not count duplicate flat-archive links or publisher-hosted PDFs.
- **165/375** have a recorded total parameter count. The remaining **210** are unknown to the catalog, not evidence that the authors never disclosed it.
- Report types: 111 archived PDFs, 65 technical-report links, 158 model-card links, 16 system-card links, 21 official technical pages. Presence here says nothing about current upstream URL health or specific technology coverage.

## Evidence contract v1

[Taxonomy](../data/observatory/taxonomy.json) contains stable concept IDs, canonical labels, cross-domain assignments, aliases, and definitions. Alias collisions fail validation; a term with multiple domains stays one concept. Start with this small vocabulary and extend it when checked evidence requires a distinction.

[Evidence sample](../data/observatory/evidence.json) is a separate versioned JSON object. Documents point to catalog IDs and existing local archive paths; a SHA-256 pins the exact bytes regardless of source URL redirects. `published_on` refers to the saved source edition and is nullable. `checked_on` records the check date; do not interpret it as the source's historical acquisition date or use it to backdate an experiment. PDF pages are one-based physical indexes, not printed page labels.

Each fact adds an isolated subject scope (variant, stage, conditions), normalized concept, relation, disclosure status, review status, extraction method, claim, and short exact excerpt with PDF page and section. Measurements, if present, carry value, unit and metric. The executable schema is enforced by `report_observatory.py`: it checks field sets, cross-references, PDF SHA-256, and the literal quote on the pinned page. Wrong model archives, unmatched excerpts and unresolved facts are rejected. `source_checked` means verified against a source, not reviewed by a human or independently reproduced. Human review must be recorded separately.

The six seed facts span three existing archives: Qwen2.5-1M, DeepSeek-R1, and gpt-oss. This is a small implementation sample, not representative coverage or a benchmark. Phase 2 should aggregate only qualified facts, report what remains unknown, and keep within-document method descriptions separate from independently validated results.

## Optional model-assisted extraction (Phase 1)

```sh
uv run python scripts/report_observatory_llm.py prepare qwen2-5-1m --start-page 7 --end-page 7 > request.json
# Run with a model of your choice, or paste the request into a chat you control.
# Save only its JSON response as response.json; the repository does not send it.
uv run python scripts/report_observatory_llm.py ingest qwen2-5-1m --start-page 7 --end-page 7 \
  --model-label "your model and version" --response response.json
```

The optional adapter only prepares explicitly selected pages from pinned local archives. It does not make network requests or use credentials. Its packet digest ties the response to exact source bytes, extracted pages, instructions and taxonomy. Unknown concepts, new pages, fabricated quotes, duplicate rows and attempts to set review or publication status are rejected. Quoted strings are checked against the supplied page text; that does **not** establish that the passage supports the proposed relation. Only separately reviewed entries may enter `evidence.json`.

The [checked pilot](../data/observatory/llm-pilot.json) contains four ChatGPT draft candidates from three selected pages, kept outside the six source-checked facts. It is a smoke test for model-assisted intake, not an extraction quality measurement.

## Descriptive views (Phase 2)

`make observatory-build` produces the public Pages view in `docs/observatory/` and a downloadable, versioned `matrix.json`. `make observatory-matrix-check` rejects stale output in PR CI; scheduled and publish runs rebuild the page alongside the release catalog. Production computes only from trusted, committed inputs and never calls a model.

The disclosure table covers all catalog release rows by release year. The matrix shows the small sampled subset and keeps source-checked claims, reviewed mentions, draft candidates, unresolved claims, and unknown cells distinct. A model's proposed relation is deliberately not published in the matrix. Domain totals count each release once per state, but releases can have different states for different concepts. Report presence and sample coverage are not adoption rates. Expand a checked record to see its original source, page, conditions, and exact excerpt.

## Archive pipeline and concept landscape (Phase 3)

The existing refresh workflow now builds both Observatory views after the canonical catalog is written. It emits the catalog ref first, then the optional Observatory ref under `docs/observatory/`; Pages deploys the latest successfully published ref. No secondary push-triggered workflow, secret, paid model, or external service is required. Repository readers can open the generated JSON under `docs/observatory/`, and site readers can open the Observatory and its landscape page. Reviewed evidence remains in `data/observatory/evidence.json`. The optional model candidate intake remains separate.

On PRs, the GitHub runner regenerates the Observatory from the checked-out archive and checks that the published outputs match the committed preview. The read-only run also uploads an `observatory-preview` artifact containing the HTML and JSON without committing or deploying anything.

`make observatory-publish`—the same build used in PR CI—creates the disclosure and evidence matrix, a page-level co-occurrence graph, and its coverage ledger. The baseline processes up to 120 unique local archive paths and the first three pages of each PDF, with per-file and per-page size limits. The selection is deterministic, round-robin by archive year and organization. Matching aliases is a discovery aid only. The graph deduplicates identical PDF bytes, counts a pair once per page, and includes supporting PDF hashes and page locations without publishing extracted page strings. Explicit statuses account for oversized, encrypted, unreadable, duplicate or unsampled paths; missing text is not a negative finding. Neither edge support nor sample coverage is adoption, causation, or a prediction.

### Publication isolation and freshness

The refresh commits the canonical catalog **before** running the bounded Observatory stage. On success, the Observatory publishes a second commit with both of its views from one catalog hash. Pages prefers that ref and falls back to the catalog ref if the optional step itself cannot finish. Scans use a staging directory: both outputs must validate before any snapshot files are replaced. If a scan or evidence check fails, the last good views are retained and their status reads **stale** with separate current and published catalog hashes. With no good snapshot, the pages show **unavailable** and publish no matrix or graph data. A failure is still emitted as a warning; it is not counted as a successful update. Pages also compares its catalog-version marker with the snapshot digest so a failure that prevents the status commit is still visible to readers.

The PDF parser is pinned to pypdf 7.3.0. This pins an extraction dependency, not the entire historical environment or first-observed source ledger. `make observatory-publish` and the **Observatory preview (read-only)** workflow run in strict mode and fail if the current inputs cannot produce a coherent snapshot; the manual workflow uploads HTML and JSON and never writes or deploys. GitHub exposes this manual workflow after its definition reaches the default branch.

### Incremental archive scans

The publishing workflow reuses page metadata keyed by the PDF's SHA-256.
An entry is reusable only when the taxonomy, extractor and alias code, pypdf
version, and extraction limits still match. Changed PDFs are parsed again;
missing, encrypted, and failed PDFs are not cached. The cache contains only
page flags and concept IDs, is bounded to the current sample, and does not
contain PDF bytes or page text. It is not part of the catalog or Pages output.

The default-branch publishing workflow restores and saves this disposable
cache with GitHub Actions. Pull-request validation starts with an empty cache,
builds a second time, and verifies byte-identical graph JSON and HTML. If the
cache is missing or unreadable, the archive is rebuilt from source PDFs.

## Core archive screening and first evidence review

[The frozen core register](../data/observatory/corpus.json) is separate from
automatic archive scanning. The unit is one unique archived PDF identified by
its content hash, not a release event or an independent experimental result.
Start with catalog-linked, publisher-origin archived material; group it by
primary reading question (data, algorithm, infrastructure or evaluation); then
check the archived title/model binding, remove wrong or ambiguous editions,
and retain a short source locator and reason for each entry. Selection is
purposive, balancing reading questions rather than sampling the model market.
A publisher snapshot is not a formal report. Related releases and publishers
are not statistically independent.

This edition contains 48 documents (12 per stratum): 22 technical reports,
9 model cards, 4 system cards and 13 publisher snapshots. A PDF saved from
the Gemma 3 URL displayed Gemma 4; the Qwen-Image file was Qwen-Image-Layered;
the original NVIDIA Nano 4B binding did not establish the exact variant; and
another candidate captured an unrelated announcement. These were not treated
as eligible originals. The Qwen3.5 catalog-month conflict is explicitly
flagged and must not be used for chronology. Catalog dates are copied
metadata, not a source-version or historical acquisition ledger.

The evidence register has 18 scoped, publisher-disclosed records across 15
screened documents (12 added in this wave across the four domains). The other
33 documents are screened but await claim review. Checking a quote and its
scope is not independent replication or human peer review. A corpus label
alone never enters the evidence matrix or the concept graph as adoption.

The strict Observatory pipeline validates the pinned PDF bytes and screening
anchors, bundles the corpus page and JSON with the matrix and landscape, and
checks all three use the same current catalog digest. The frozen corpus
remains bound to its original archive commit, not to future report links.

## Technical briefs: inference efficiency and Agent evaluation

[Topic inputs](../data/observatory/topics.json) record seven cases anchored to
core PDFs. The generator checks both PDF hashes and short page excerpts;
the test conditions and comparisons are editorial judgments, not scores
recomputed by CI. Inference separates first-token wait, inter-token latency,
analytical bounds, and configured per-GPU throughput. Agent evaluation
separates single-patch, scaffolded attempts, evaluation sources, harnesses,
and pairwise preferences. The briefs intentionally have no cross-report
leaderboard. Each topic ends with the variables to fix before a comparison
and a concrete experiment to run next. No experiments are run in publishing.

### Machine-readable experiment ledger

[Experiment inputs](../data/observatory/experiments.json) extend the briefs
with numerical source locators, explicit result types, source units, relevant
test conditions, and explicit unknowns. The build checks that each numeric
literal appears in its cited excerpt and anchors that excerpt to the pinned
PDF. Canonical units are derived, not copied back into source values. A
sample size is not a score; an analytical bound is not a measurement;
a throughput ratio retains its reference model. CI does not rerun the
experiments or automatically certify that all author-reported conditions
were equivalent.

The pilot comparison gate permits only the same-report TTFT stack contrast
with matching known model, device, workload, batch, TP and protocol. It is
not a single-factor ablation. Other requested pairs preserve reasons for
blocking, including metric, source, harness, benchmark or retry-policy
differences. The topic view shows a chart only for the permitted contrast;
JSON contains every observation and comparison decision.

### Historical archive coverage (not a trend or backtest)

[Archive receipts](../data/observatory/archive-receipts.json) bind recorded
GitHub schedule timestamps to the checked-out main commit, its Git tree and
the blob IDs for the frozen corpus paths. The build takes the latest selected
checkpoint at or before the UTC cutoff and compares exact bytes, not model
release dates. Missing receipts produce unknown coverage; a missing path or
different blob does not prove the source was unavailable elsewhere. Exact
membership does not imply labels or fact reviews existed at that time.

The four verified snapshots contain the same 48 pinned PDF versions, so this
slice provides no growth signal. The 10 November cut has no retained receipt
in this pilot. The set was screened retrospectively and is explicitly not
eligible for historical prediction tests. A genuine backtest needs
contemporaneously frozen inputs and a separately frozen future outcome set.

To audit the receipt input independently, save each run's GitHub REST
`actions/runs/RUN_ID` response as `run-RUN_ID.json`, its
`git/commits/HEAD_SHA` response as `commit-HEAD_SHA.json`, and the complete
`git/trees/TREE_SHA?recursive=1` response as `tree-TREE_SHA.json` in a
temporary directory. Run `uv run python scripts/report_observatory_time.py DIR`.
The normal GitHub pipeline validates the frozen manifest offline and embeds
coverage plus membership in the corpus preview and JSON; it does not call
those APIs on each build.

### Research question register

[The research register](../data/observatory/research-questions.json) contains ten
untested proposals anchored in the topic evidence: five on inference
efficiency and five on Agent evaluation. Each explains what selected primary
research already did, what remains to test, and a paired design with a control,
treatment, fixed factors, primary metric, guardrail and explicit criterion
for not supporting the hypothesis. The thresholds are design targets, not
reported results. This is a targeted related-work check, not a systematic
assessment of novelty. The register is versioned and linked from the preview
and topic JSON. It cannot write to the fact graph, experimental observations
or historical corpus. A real run requires a separate pre-run freeze of inputs,
sample sizes, thresholds and analysis rules, and a genuinely held-out outcome.

## V2.0 Phase 1: release normalization (offline)

The V2.0 data foundation is separate from the live Observatory views above.
Build and check it from the repository root:

```sh
uv run python -m analytics.normalization.build_release_units
uv run python -m analytics.normalization.build_release_units --check
```

- [Pydantic v2 contracts](schemas/) and [JSON Schema](../data/normalized/schema.json) define
  the typed entities. For interchange, load each corresponding JSONL file as the array
  of the same name, then validate with `Phase1Snapshot`. Missing URLs use distinct
  placeholders, never artificial sources.
- [Audit](../reports/phase1_audit.md) reports the snapshot's exact input hash, grouping
  and tier counts, candidate clusters and unresolved disclosure rows. The manifest
  ties the outputs to the catalog and override hashes. Compare with the live catalog
  digest; when it changes, rebuild explicitly before downstream use. The existing
  eight-hour workflow does not write or require this offline snapshot.
- [Overrides](../data/overrides/release_unit_overrides.yaml) use immutable catalog row
  IDs and reasons. A self-anchor isolates that row; an override may point at an
  existing anchor (chained anchors are rejected). Optional document tier overrides
  are guarded by the exact source URL. Same-paper references alone do not link
  release events. Date-scoped family rules and release metadata are conservative
  and can be refined without discarding the original 379 catalog identities.
- LiteRT is represented as packaging, not evidence of a particular quantization
  format. In the six-role schema it shares the packaging class with quantized
  artifacts; read the separate `packaging` field. Source dates that are unavailable
  remain null. Tier 4 can mean missing catalog metadata, not a verified empty source.
- No PDFs, OCR text, vectors or database artifacts are created. This phase does not
  seed evidence, adoption or predictions. The existing checked Observatory evidence
  and published site stay exactly where they are.

## V2.0 Phase 2: bounded document extraction pilot

The new [seed taxonomy](../data/taxonomy/seed_taxonomy.yaml) is independent of
the live Observatory taxonomy. It contains 164 concepts across four domains,
with cross-tags and problem groups. Candidate terms are deliberately kept
outside either taxonomy.

Run from a checkout with a current Phase 1 snapshot:

```sh
# No inference requests and no writes to data/extracted.
uv run --group phase2-pdf python -m analytics.extraction.pipeline \
  --max-docs 40 --max-cost-usd 0 --concurrency 4 --dry-run --offline

# Inject LLM_API_KEY into the process with the local secret manager.
# Do not add it to shell history, tracked files, or GitHub logs.
uv run --group phase2-pdf python -m analytics.extraction.pipeline \
  --max-docs 40 --no-cost-cap --concurrency 4

# Recheck cached evidence and compare the five output files without spending.
uv run --group phase2-pdf python -m analytics.extraction.pipeline --cache-only --max-docs 40
```

- `LLM_API_KEY` is required only for model requests. `LLM_BASE_URL` defaults
  to the official OpenAI HTTPS API. `LLM_MODEL` defaults to `gpt-6-luna`.
  An alternative provider or model requires explicit
  `LLM_INPUT_USD_PER_MTOK` and `LLM_OUTPUT_USD_PER_MTOK` values. The default
  assumes [OpenAI Standard pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
  for short requests. The client reserves a conservative maximum before each
  dispatch, including concurrent and uncertain billed attempts; observed
  charges are estimates from returned token counts, not invoices.
- The parser tries pinned arXiv HTML, then a hash-verified local PDF or a safe
  public source fallback. It preserves section locators and physical PDF
  pages. The optional PyMuPDF group adds table extraction where detectable;
  the pypdf fallback does not promise to reconstruct tables or OCR scans.
- Ignored `.cache/parsed_docs/` and `.cache/extractions/` hold parsed source
  and response receipts. The extraction cache binds source text, parser,
  taxonomy, model, endpoint, the actual prompt and attempt. Cache hits still
  pass deterministic validation and incur no extra model calls. Changes in
  any component invalidate the corresponding receipts.
- The first pass checks the closed taxonomy and numeric observations; the
  second proposes new terms separately. An exact match after whitespace and
  Unicode normalization is required, in the named section. Unknown, mixed,
  contradictory or ungrounded records are withheld; each failed chunk/stage
  can use one correction. Unresolved issues go into redacted quarantine
  receipts, not the facts file. Some scientifically valid claims will be
  omitted by this conservative policy; this pilot is not a recall estimate.
- The generated facts, metric observations and evidence are extraction records
  with source receipts, not human-reviewed findings or inputs to the live
  Observatory. The presence of a quotation does not establish its scope or
  correctness beyond the checked rules. No work here changes Pages, the
  canonical catalog, or the eight-hour scheduler.

### Secret injection and manual workflow

`.env.example` contains only non-secret defaults. The CLI reads the process
environment: inject `LLM_API_KEY` with your local secret manager. If you use a
local dotenv file, `.env.local` is ignored and is not loaded automatically.
Never copy a credential into the template, workflow file, or PR.

On GitHub, configure a **secret**, not a plain variable: in Settings →
Environments → `phase2-extraction`, add `LLM_API_KEY`. Restrict deployment
branches to the protected default branch and use environment approval where
available. The Phase 2 workflow is manual, starts in offline mode by default,
and only passes the key to the explicitly selected live step. It neither runs
on the catalog schedule nor commits or deploys its outputs.

There is no default dollar cap. For a live run, choose `--no-cost-cap`
explicitly, or supply `--max-cost-usd` if you want a cap for that run. A blank
manual live workflow input means uncapped, still bounded by the document count
and job timeout. Usage accounting stays on either way. The archived pilot
report still records the limits used for that historical trial.

### Resume only incomplete documents

`--resume-incomplete` starts from the checked-in pilot manifest and validates its
output digests and pins the Phase 1 catalog used by that pilot, even if the
public catalog has since refreshed. A changed parsed source fingerprint is
reported and not submitted. It selects only incomplete document IDs;
it never replaces missing IDs with new papers. The earlier completed cohort
is not submitted again or overwritten. Use `--dry-run --resume-incomplete
--offline` for a zero-API preflight. An explicit live resume still requires
`--no-cost-cap` or `--max-cost-usd`.

The manual Actions entry also supports `resume`. It holds the additional,
gate-checked output under `.cache/phase2_resume/` and uploads only that output
as an artifact. This is deliberately not a raw cache upload or an automatic
merge into the checked-in pilot or live site. A new runner will start the
selected incomplete documents from their beginnings if it has no cache.

## V2.0 Phase 3: separated evidence graphs

```sh
uv run python -m analytics.prediction.build_phase3 --as-of 2026-12-08 --check
```

The build reads the Phase 1 normalization and Phase 2 pilot plus the five
completed resume documents from the independently verified Actions artifact.
The checked-in resume receipt pins the original ZIP digest, output digests,
source hashes and frozen cohort. Canonical Phase 1/2 products are unchanged.

- `data/graph/cooccurrence.json`: verified-quote co-occurrence, formed
  within document/section before ReleaseUnit deduplication; independent
  catalog organizations, six-month descriptive slope, and deterministic
  four-domain coordinates. It is not exhaustive full-text frequency.
- `data/graph/technical_kg.json`: closed relation set and valid evidence
  IDs. Missing type-specific evidence produces missing edges, not negative
  adoption. Variant-specific claims are not generalized across checkpoints.
- `data/graph/statistics.json` and `gap_diagnostics.json`: explicit
  denominator, scope and missingness. Framework/evaluation inventories
  are incomplete; cross-stage claims and missing edges are not proof of lag.
- `data/hypotheses/latest.json` and the immutable
  `data/snapshots/2026-12-08/` bundle: unreviewed research questions only.
  The bundle remains outside the live site. Publication/release period
  proxies are not the first historical availability of the evidence.

Use `--literature` for a bounded public arXiv/OpenAlex metadata screen.
Zero results do not certify novelty. The compact included search receipt
makes the checked-in edition reproducible without network access. Paid
generation is opt-in via `--model`, `LLM_STRONG_MODEL`, `LLM_API_KEY`,
and an explicit cost choice. For a different strong model, set
`LLM_STRONG_INPUT_USD_PER_MTOK` and `LLM_STRONG_OUTPUT_USD_PER_MTOK`.
The committed edition distinguishes deterministic templates from actual
LLM-generated candidates and does not pad a thin evidence pool to 10.
