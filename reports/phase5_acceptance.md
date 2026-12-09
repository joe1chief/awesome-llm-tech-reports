# Phase 5 acceptance: two-track operations and quality evidence

This is a draft stacked on Phase 4. The preview does not activate production
workflows or Pages deployment, make paid API calls or publish a remote dataset.

| Check | Evidence |
| --- | --- |
| Fast Track | Existing eight-hour cron, catalog/timeline and Pages flow. Metadata grouping is recomputed only when catalog or overrides change. The collector links new publisher PDFs without mirroring them; 294 existing Git archive paths remain. The warm-data audit rejects new PDFs, cache, database and credential files. |
| Deep Track | 132 in-scope Tier 1/2 documents, 111 source checks due, 5 selected and 106 deferred; 0 source checks performed, 0 API calls, $0 estimated billing for the dry-run. The inherited intake ledger has 836 quarantine records, not newly failed documents. |
| Release integrity | Offline integration test rebuilds graph, statistics, hypotheses, a dated capture and the Atlas from verified inputs. It rejects a tampered asset before tracked writes, reproduces the validated delta, then blocks rewriting that date. Test-only snapshots are not published as history. |
| Cold assets | Local Parquet export, Dataset Card and SHA-256 manifest. Remote publication paths are tested using mocks, not executed. Raw or parsed assets do not ship. |
| Extraction quality | 20 review tasks: 16 scopes with actual predictions and 4 review-only prompts. Scores remain N/A until manually labeled. |
| Historical prediction | Five frozen-candidate baselines and exact metrics tested on synthetic cases. The lone older graph snapshot has no contemporaneous source-version index, so Precision/Recall@10/20/50 and PR-AUC remain N/A. Capture forward rather than invent historical provenance. |

Run `make check phase5-preview`. It covers the full test suite, the
zero-call Deep plan and an intact static release. The Fast renderer also
excludes the narrowly matched Qwen4-A3B publisher preface that exposed an
existing assertion failure on main after run #171, leaving its stored source
text untouched. See the [operations guide](../docs/ARCHITECTURE_V2.md) for
environment opt-ins, publishing and review.
