# V2.0 Phase 2: extraction pilot

- Mode: live OpenAI-compatible API; incomplete documents only, no cohort substitutions.
- Selected 5 Tier 1/2 documents; parsed 5/5; completed extraction 5/5.
- API calls: 103; cache hits: 0; reported input/output tokens: 1936289/36474.
- Estimated token charge USD 0.2118659; held for usage not returned USD 0; no dollar cap set. Estimates are not invoices. No cache discount is assumed.
- Quote pass rate of locateable attempts: first pass 200/218 (91.7%), correction 51/54 (94.4%).
- First pass: 8 passed all gates, 220 rejected (18 exact-quote misses).
- Correction: 21/39 batches clear; 3 rows passed all gates, 3 exact-quote misses remained.
- Semantic reconciliation: 0 repeated same-document claim rows merged, 0 ambiguous acronym or missing-evidence claims isolated.
- Quote matches verify source text, not scientific correctness or independent replication. No item is marked human-reviewed.

## Accepted records

- facts: 7
- evidence: 11
- experiments: 0
- candidates: 4
- rejected: 272

## Safely quarantined error examples

- `candidate_not_in_quote`: 76
- `concept_not_in_quote`: 65
- `quote_not_found_in_section`: 20
- `adoption_not_explicit`: 17
- `numeric_value_or_unit_not_in_quote`: 17
- `unknown_concept`: 15
- `condition_not_in_quote`: 14
- `unsupported_unit`: 13
- `incorrect_section_path`: 10
- `unsupported_metric`: 6
- `metric_unit_mismatch`: 5
- `metric_not_supported_by_quote`: 5

## Open concept candidates (top 20 by document support)

- Masked Perplexity (1 source records)
- Quality-aware upsampling (1 source records)
- Token-constrained mixing (1 source records)
- inter-document masking (1 source records)

## Per-document ledger

| Document | Parser | Extraction |
| --- | --- | --- |
| `doc:3b5630c75ecdfe13565fdebb` | parsed | complete |
| `doc:40704cbd7aa8f5a46232d7f0` | parsed | complete |
| `doc:798cb6699a4d813fd123441f` | parsed | complete |
| `doc:04eb74b45d38ed5eebaff8aa` | parsed | complete |
| `doc:0e8d912096f3195f1b1f79db` | parsed | complete |
