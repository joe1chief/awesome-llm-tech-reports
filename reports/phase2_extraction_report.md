# V2.0 Phase 2: extraction pilot

- Mode: interrupted live pilot recovered by replaying authentic cached responses; no new requests.
- Selected 40 Tier 1/2 documents; parsed 40/40; completed extraction 35/40.
- Historical live run: 299 completed response receipts. The runner network policy interrupted the run before its billing summary. Per-request token counts and estimated historical charge are unavailable for these legacy cache entries. The live dispatch cap was USD 5. The token and cost figures below apply **only to zero-cost recovery**, not the live run.
- API calls: 0; cache hits: 293; reported input/output tokens: 0/0.
- Estimated token charge USD 0; held for usage not returned USD 0; cap USD 0. Estimates are not invoices. No cache discount is assumed.
- Quote pass rate of locateable attempts: first pass 513/585 (87.7%), correction 111/117 (94.9%).
- First pass: 19 passed all gates, 578 rejected (72 exact-quote misses).
- Correction: 66/111 batches clear; 2 rows passed all gates, 6 exact-quote misses remained.
- Semantic reconciliation: 2 repeated same-document claim rows merged, 1 ambiguous acronym or missing-evidence claims isolated.
- Quote matches verify source text, not scientific correctness or independent replication. No item is marked human-reviewed.

## Accepted records

- facts: 8
- evidence: 13
- experiments: 3
- candidates: 2
- rejected: 564
- Numeric records by metric: `active_params` 1; `total_params` 2.
- Distinguish architecture disclosures from measured benchmark performance; a context limit does not establish attainable accuracy at that length.

## Safely quarantined error examples

- `candidate_not_in_quote`: 226
- `concept_not_in_quote`: 86
- `quote_not_found_in_section`: 58
- `adoption_not_explicit`: 52
- `numeric_value_or_unit_not_in_quote`: 35
- `unsupported_unit`: 27
- `metric_unit_mismatch`: 13
- `unknown_concept`: 13
- `unknown_condition`: 13
- `incorrect_section_path`: 10
- `unsupported_metric`: 8
- `condition_not_in_quote`: 6

## Open concept candidates (top 20 by document support)

- QK-Clip (1 source records)
- Vision token redistribution (1 source records)

## Per-document ledger

| Document | Parser | Extraction |
| --- | --- | --- |
| `doc:21b75b3729e591604482ac0d` | parsed | complete |
| `doc:bbdc8ae7bb9d8c039b558a40` | parsed | complete |
| `doc:2aaa428be736f6a62af251a9` | parsed | complete |
| `doc:3b5630c75ecdfe13565fdebb` | parsed | incomplete_cached_responses |
| `doc:4ee0380ab462152c965019ee` | parsed | complete |
| `doc:62f9d534ec225f7d12f0109d` | parsed | complete |
| `doc:6d08afc5995052d305d99841` | parsed | complete |
| `doc:800d1629c5e01b40c316c198` | parsed | complete |
| `doc:89fed5c9b4e2281854ce8933` | parsed | complete |
| `doc:8d1cbfc872028d25341c8f4a` | parsed | complete |
| `doc:95d74c465fe38a2bdbd651f9` | parsed | complete |
| `doc:d93efbf8d2ab2b600592246a` | parsed | complete |
| `doc:071f6cc6365facc07713e6de` | parsed | complete |
| `doc:1eccc8cebed6cbeb5b384fad` | parsed | complete |
| `doc:2d5d3fff72594379377e7f55` | parsed | complete |
| `doc:41e29812d9dff955be289827` | parsed | complete |
| `doc:634ce998dda7a9f59ac7d735` | parsed | complete |
| `doc:b21146d964c4d663aef608a4` | parsed | complete |
| `doc:bfdeb2b372152a96aac6ee36` | parsed | complete |
| `doc:f41919f5de1ce8f5ef5dc652` | parsed | complete |
| `doc:f7ab3e8614fba293ee35cdc3` | parsed | complete |
| `doc:10d5a94d741b6929a1fe56fb` | parsed | complete |
| `doc:40704cbd7aa8f5a46232d7f0` | parsed | incomplete_cached_responses |
| `doc:622e71e46e598e916915533e` | parsed | complete |
| `doc:7df1ce29afba929a244bae8a` | parsed | complete |
| `doc:7f2c775fbcbcbdfa07458cf6` | parsed | complete |
| `doc:80d1817c0b659dddff71a975` | parsed | complete |
| `doc:943d6628002b87ebee1089c3` | parsed | complete |
| `doc:9abed5eed1834d1e7b168829` | parsed | complete |
| `doc:f755e344f37ebbf460b8980f` | parsed | complete |
| `doc:0baa2acaf0cb8f7040f6fb9a` | parsed | complete |
| `doc:5c5c753f91d9883bb4afe037` | parsed | complete |
| `doc:659272b8abe67d75eef09cd4` | parsed | complete |
| `doc:6976aa012dcd98c1c5e66ee0` | parsed | complete |
| `doc:798cb6699a4d813fd123441f` | parsed | incomplete_cached_responses |
| `doc:affe163d55d512cb9b2e908d` | parsed | complete |
| `doc:b2e3d56a89240909f310020a` | parsed | complete |
| `doc:de15afbe68c5a50d799b007d` | parsed | complete |
| `doc:04eb74b45d38ed5eebaff8aa` | parsed | incomplete_cached_responses |
| `doc:0e8d912096f3195f1b1f79db` | parsed | incomplete_cached_responses |

Recovery normalizes only unambiguous field aliases from the model envelope (`short_verbatim_quote` or `quote` → `verbatim_quote`; `numeric_value` → `value`) and exact dimension-compatible unit abbreviations. Quote, stance, numeric and conflict gates are unchanged. Incomplete documents were not materialized as if they completed.
