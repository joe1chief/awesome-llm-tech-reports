# V2.0 Phase 4: Observatory evidence atlas

## Preview and scope

This preview is stacked on Phase 3 draft PR #47, not a production rollout. Open the
catalog's **Evidence atlas** entry, or start a static preview from the repository root:

```sh
make atlas-build
python -m http.server 8194 --bind 127.0.0.1 --directory docs
# http://127.0.0.1:8194/observatory/atlas/
```

The existing catalog, timeline, document Compare dialog, and four Observatory
archive links remain in place. Compare additionally links to ReleaseUnit-based
comparison. The seven hash routes share the host site's almanac tokens, use no
third-party runtime UI libraries, and lazy-load the interactive section modules.

## Data and guardrails

- The atlas shows the dated Phase 3 corpus: 325 ReleaseUnits, 379 model variants,
  354 unique source documents, and 40 completed extractions. These are separate
  units of analysis. The live catalog can move independently.
- Landscape plots use frozen deterministic coordinates, with retrospective time
  cuts and bounded two-hop neighborhoods. The four-lane evolution view only
  displays events supported by typed evidence; it does not infer first proposal
  from a release date or independent evaluation from self-reported scores.
- Disclosure coverage is not adoption. Design Space compares observed choices,
  not mutually exclusive industry standards. The radar uses typed, scoped flagship
  adoption for its populated ring. It never fills unsupported maturity bands or
  turns the research detector score into a probability.
- Two template-driven briefs render eight slots; original Phase 3 quotes are
  distinct from the legacy Observatory's scoped publisher cases. Unavailable
  coverage reads `Not Disclosed`, not `not adopted`.
- `analytics.publish_atlas` pins the graph and join rows to snapshot digests and
  rebuilds one compact JSON atomically. The existing refresh workflow can repack a
  new sealed snapshot; republishing the catalog alone does not update its evidence
  cohort. A failed atlas build keeps the previous good bundle. No model calls,
  new schedule, data collection or paid activity are introduced.

## Verification

`make check atlas-check observatory-check observatory-publish` passes against the
reviewed Phase 3 snapshot. The artifact contract tests verify byte-for-byte builds,
input tampering rejection, local paths and template slots. A local Chromium
preview exercised all seven routes and JSON requests at 320, 390 and 1440 CSS px,
including navigation from the original Compare dialog. No JS errors in the atlas
or document-width overflow were observed.

Separately, the newer scheduled main catalog from run #171 already triggers the
existing `test_published_catalog_preserves_source_and_uses_real_sico_abstract`
expectation for Qwen4-A3B highlights. This preview neither replaces that catalog
nor claims to remove the upstream mismatch; check again before merging with main.
