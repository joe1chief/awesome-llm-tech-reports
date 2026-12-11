# Deep Track vocabulary migration preview

Baseline: `aa46b004933fd6ad1fd1c8495dd0c53e40aa3d5c`, offline audit for 2026-12-11. The input is the sealed Phase 2 pilot and its sealed resume, not a new extraction.

| Item | Historical ledger | Preview | Disposition |
| --- | ---: | ---: | --- |
| Concepts in vocabulary | 164 | 91 | Both vocabulary hashes pinned |
| Facts | 15 | 11 | 4 quarantined in preview |
| Evidence records | 24 | 13 | Preview keeps original evidence bytes only for retained facts/experiments |
| Numeric experiment records | 3 | 3 | Retained without editing values or units |
| Candidate concepts | 6 | 0 | Kept in historical ledger, not promoted |
| Historical rejected records | 836 | 0 imported | Original quarantine retained in historical receipt |
| New migration quarantine records | 0 | 4 | No safe mapping |
| Layer 2 edges | 14 | 11 | Verified against preview evidence and current release bindings |

Context parallelism, semantic deduplication, and GRPO were relabeled only with an explicit quote anchor and unchanged source/subject fingerprint. Generic Sparse MoE was not mapped to Fine-Grained MoE: the four old claims' quotes establish MoE but do not establish the finer mechanism. The per-fact receipt links the prior ID to the preview ID, or records a reason for quarantine. The 40 historical completed documents are not certified as complete extractions using the new vocabulary.

```sh
uv run python -m analytics.operations.taxonomy_migration_preview \
  --as-of 2026-12-11 --output .cache/taxonomy-migration-preview
uv run pytest -q tests/test_taxonomy_migration_preview.py tests/test_phase5_pipeline.py \
  tests/test_phase5_incremental.py tests/test_phase2_validators.py tests/test_observatory_publish.py
```

This is a preview, not a publishable delta: it has no active pointer and does not modify any historical snapshots or workflows. It checks sealed provenance and quote scope without fetching sources again or calling a model. A follow-up live integration must explicitly accept a digest-bound migration and continue to re-extract source documents under the new vocabulary. The existing live mismatch gate stays on.
