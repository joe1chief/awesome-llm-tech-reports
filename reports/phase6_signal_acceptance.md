# Phase 6 acceptance · Crossing Watchlist

Observed snapshot: **2026-12-09T03:52:25Z**. This is a proposed release, not a production deployment.

## What was collected

- **5,548** distinct arXiv papers; actual v1 span 2023-12-12 to 2026-12-08.
- **34** taxonomy query batches across six categories; 45 HTTP requests, 11 query leaves complete and 33 pending. This is not an exhaustive backfill.
- Papers by v1 calendar year: 2023 7, 2024 266, 2025 952, 2026 4,323. Later years are overrepresented by the retrieval order.
- **2,181** exact arXiv ID matches from two bounded, free-budget-only request batches (44 + 16 requests); two conflicts were not merged.
- Six GitHub framework sources: **265** public release notes, seven anonymous requests. Mentions are not implementation labels.
- 124/164 taxonomy concepts have at least one mapped paper in these trajectories. 83 concepts have recent affiliation evidence; 76 have a usable completed-year citation bucket.
- Browser artifacts: **351,649 bytes** combined. Raw metadata, Parquet and provider receipts remain under the ignored cold directory.

## First 6-month priority slate

This rank describes observed research signals in a limited corpus, not calibrated adoption likelihood. “No confirmed actor in inventory” is a coverage limitation, not a claim that an established method has no adopters.

| Rank | Lab → Flagship | Lab → Infra |
| ---: | --- | --- |
| 1 | On-policy distillation · High | On-policy distillation · High |
| 2 | Linear attention · High | Supervised fine-tuning · High |
| 3 | Draft-and-verify speculative decoding · High | Draft-and-verify speculative decoding · High |
| 4 | Direct preference optimization · Medium | Linear attention · Medium |
| 5 | Mixed-precision training · Medium | Sparse mixture of experts · Medium |
| 6 | Group relative policy optimization · Medium | Group relative policy optimization · Medium |
| 7 | Reinforcement learning with verifiable rewards · Medium | Mixed-precision training · Medium |
| 8 | Post-training quantization · Medium | Direct preference optimization · Medium |
| 9 | Proximal policy optimization · Medium | Reinforcement learning with verifiable rewards · Medium |
| 10 | Controlled ablation · Medium | Post-training quantization · Medium |

## Validation

One prospective capture; no compatible later outcome snapshot for either horizon. Precision, recall, PR-AUC and mean lead time are **N/A**, not zero. See [backtest report](phase6_crossing_backtest.md). No LLM calls or probability calibration were made.
