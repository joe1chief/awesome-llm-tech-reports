# Deep Track: two-document extraction regression

This is a release decision check, not a source of catalog facts. An accepted row must carry verified evidence for the pinned document bytes and parser, match the model scope, and cite the pinned section or PDF page with the relevant source excerpt. Do not add the answer key to model prompts.

| Required positive | Source grounding |
|---|---|
| LongCat-Flash-Omni adopted DPO | [Technical report §4.2](https://arxiv.org/html/2511.00279#S4.SS2), explicit first-party adoption |
| Opus 5.5 FrontierSWE v2 score 62.3% | [System card](https://www.anthropic.com/claude-opus-5-5-system-card#page=179), PDF page 179, §8.7; a publisher-reported evaluation, not independent replication |
| Opus 5.5 CursorBench score 57.8% at max effort | Same PDF page, §8.8; do not omit or change the effort setting |

The six offline negative controls use a concept or candidate absent from a real quote, an unsupported score, the wrong benchmark, an extra field, and a fabricated quote suffix. Every negative must remain rejected by the production checker. Tests use mocked extraction responses to exercise the real admission path, not to claim live recall.

Before increasing the batch, run the same two pinned inputs through the unmodified measurement path and score the resulting sealed tables:

```sh
pytest -q tests/test_extraction_gold_regression.py
python -m analytics.evaluation.extraction_regression /path/to/sealed/data/extracted/deep
```

The scorer exits 1 for a recall miss and fails on a taxonomy or result file hash mismatch. The answer key is evaluator-only. An empty response, unrelated training-token values, or a CursorBench score without the correct effort cannot clear this gate. The latest measured run, [48796831889](https://github.com/joe1chief/awesome-llm-tech-reports/actions/runs/48796831889), missed all three required positives; do not expand on its strength.
