# Phase 2: strict structured extraction preview

Run the opt-in preview against the sealed Phase 1 cohort. The default production
and archived replay paths are unchanged.

```sh
uv run python -m analytics.extraction.pipeline --structured-preview --dry-run --offline --max-docs 5
uv run python -m analytics.extraction.pipeline --structured-preview --cache-only --max-docs 5
```

The first command reads local source caches or archives, makes no model requests,
and writes a dry-run receipt. Cache-only mode can revalidate exact matching
responses without billing, but cannot populate an empty response cache. A real
model run requires explicitly selecting a live budget mode and existing provider
configuration. Model/provider support for strict schemas must be verified before
such a run; no automatic fallback to loose JSON is allowed for this preview.

* Stage 1 consumes parser section IDs/pages, the active closed vocabulary, and the
  shared institution registry. Strict API schemas also get local shape checking
  before evidence evaluation. Stage 2 starts only after Stage 1 checks across
  the document are resolved. Stage 2 sees the verified closed concept IDs.
* A document can use at most one bounded repair request, with item indexes and
  selected source excerpts. A wrong anchor may get a uniquely located
  section suggestion. Near matches (including fuzzy scores) are hints only.
  Publication-quality preview rows require an unambiguous, normalized exact
  match in the claimed section. For PDFs, deterministic dehyphenation does not
  change the saved literal quote. No binary inference from ambiguous K/M
  notation, or inferred active parameter count for dense models.
* Primary, subject-bound adoption and supported numeric rows pass the existing
  stance, numeric, and cross-row conflict gates. Unsupported metrics,
  externally sourced claims, scope-qualified proposals, framework notes and
  unanchored metadata remain review material, not canonical facts or graph
  edges. Structured experiment metadata does not widen the closed metric
  whitelist. Stage 1 institution suggestions cannot override catalog bindings.
* Outputs, including quarantine and review, live in
  `.cache/phase2_structured/`. Nothing merges them into a sealed cohort, triggers
  extraction on the eight-hour refresh, or changes a historical snapshot.
