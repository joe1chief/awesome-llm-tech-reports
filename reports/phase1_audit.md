# V2.0 Phase 1: repository audit and normalization

## Audit completed before implementation

- Repository baseline: main `e48522ef21acb5dbca5ba2e25f717614a45a753f` (443 tracked files).
- The canonical source is `data/catalog.json` v1, not the generated site export. At baseline:
  379 unique catalog rows, 375 linked reports, 4 without a report, 111 referenced archive PDFs.
- `data/observatory/` separately holds the existing 32-concept taxonomy, 18 checked evidence records,
  frozen corpus, experiments and research questions. No conversion or rewrite of those facts in this phase.
- `report_catalog.py` builds and checks README, timeline, SVGs and `docs/data/models.json`;
  `stage-report-snapshot.sh` stages the same validated snapshot. The frontend has no separate npm build.
- The three Actions files cover refresh, read-only Observatory preview and Pages deployment.
  Refresh cron remains `23 */8 * * *`; catalog publication precedes the isolated Observatory build;
  Pages uploads validated `docs/`. The phase is a separate offline command, not a publication prerequisite.
- Verified route/entry inventory: Catalog `/#archive`, Timeline `/timeline.html`, Compare dialog driven
  by `docs/js/arena_compare.js`, Evidence matrix `/observatory/`, Concept landscape
  `/observatory/landscape.html`, Source corpus `/observatory/corpus.html`, Technical briefs
  `/observatory/topics.html`. They and the Dürer masthead/styles are not modified.

## Current normalized snapshot

Catalog SHA-256: `6f515d8aee6e579c58c2554e5d19c54a85df8e14f065bd67863c0963e7bee021`.

- 379 original catalog rows → 325 release units; 24 are multi-variant.
- 379/379 variant-to-unit and variant-to-document joins, 0 orphans.
- 354 document records including 4 per-variant no-report placeholders. Local PDF hashes: 110. Recorded fetch dates: 0.
- Existing Observatory evidence, experiments and hypotheses are not copied into the normalized fact layer.
  No adoption or non-adoption was inferred.

| Disclosure tier | Document records | Catalog variants |
| --- | ---: | ---: |
| `tier_1_full_report` | 76 | 100 |
| `tier_2_system_card_or_blog` | 61 | 62 |
| `tier_3_model_card` | 188 | 188 |
| `tier_4_stub_or_empty` | 29 | 29 |

A tier describes the disclosure recognizable from the catalog, not four-domain coverage or adoption.
Tier 1 metadata candidates are not a claim that all architecture, data, ablations and evaluations were independently read.
Tier 4 includes no link, URL-only catalog records, and ambiguous archived types; it does not assert that the upstream source is empty.
A local hash pins referenced archived bytes, not necessarily current upstream contents. Acquisition dates stay null without evidence.

## Largest merged groups (up to 15)

| Release unit | Variants | Catalog names |
| --- | ---: | --- |
| `ru:nvidia/nemotron-labs-sigma-distill` | 10 | Nemotron-Labs-Sigma-distill-3B-nfe16; Nemotron-Labs-Sigma-distill-3B-nfe2; Nemotron-Labs-Sigma-distill-3B-nfe4; Nemotron-Labs-Sigma-distill-3B-nfe8; Nemotron-Labs-Sigma-distill-8B-nfe16; Nemotron-Labs-Sigma-distill-8B-nfe2; Nemotron-Labs-Sigma-distill-8B-nfe4; Nemotron-Labs-Sigma-distill-8B-nfe8; Nemotron-Labs-Sigma-distill-spec-3B; Nemotron-Labs-Sigma-distill-spec-8B |
| `ru:allenai/molmoweb-2` | 8 | MolmoWeb 2; molmoweb2_27B_stage1; molmoweb2_4B; molmoweb2_4B_stage1; molmoweb2_4B_stage2; molmoweb2_9B; molmoweb2_9B_stage1; molmoweb2_9B_stage2 |
| `ru:openbmb/minicpm5-15b-a2-5b` | 7 | MiniCPM5-15B-A2.5B; MiniCPM5-15B-A2.5B-Base; MiniCPM5-15B-A2.5B-LiteRT; MiniCPM5-15B-A2.5B-Midtrain; MiniCPM5-15B-A2.5B-Q3_gud-LCO-GGUF; MiniCPM5-15B-A2.5B-Q4_K_M-LCO-GGUF; MiniCPM5-15B-A2.5B-SFT |
| `ru:nvidia/nemotron-labs-teacher` | 5 | NVIDIA-Nemotron-Labs-Teacher-Chat; NVIDIA-Nemotron-Labs-Teacher-Competition-Coding; NVIDIA-Nemotron-Labs-Teacher-General-Reasoning; NVIDIA-Nemotron-Labs-Teacher-Instruction-Following; NVIDIA-Nemotron-Labs-Teacher-STEM |
| `ru:inclusionai/ling-3-0-flash-base` | 3 | Ling-3.0-flash-base; Ling-3.0-flash-base-30T; Ling-3.0-flash-base-midtrain |
| `ru:inclusionai/ling-3-0-tiny-base` | 3 | Ling-3.0-tiny-base; Ling-3.0-tiny-base-30T; Ling-3.0-tiny-base-midtrain |
| `ru:inclusionai/zwz2@8e1c46bed9a0b967` | 3 | ZwZ2-27B; ZwZ2-4B; ZwZ2-9B |
| `ru:nvidia/nvidia-nemotron-3-5-super-vl-120b-a12b-bf16` | 3 | NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-Base-BF16; NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-BF16; NVIDIA-Nemotron-3.5-Super-VL-120B-A12B-NVFP4 |
| `ru:tencent/contextpilot@cbda1c7ab57cc7b9` | 3 | ContextPilot-14B; ContextPilot-8B; ContextPilot-E4B |
| `ru:tencent/hunyuan-hy4` | 3 | Hunyuan Hy4; Hy4-base; Hy4-FP8 |
| `ru:tencent/wemm-ecom` | 3 | WeMM-Ecom-35B-A3B; WeMM-Ecom-4B; WeMM-Ecom-9B |
| `ru:tencent/wemm-video@1118f87e9c4b3f35` | 3 | WeMM-Video-35BA3B; WeMM-Video-4B; WeMM-Video-9B |
| `ru:allenai/bwen-8b` | 2 | Bwen-8B; Bwen-8B-Stage1 |
| `ru:allenai/molmo3@43628d4d9f2c1cdd` | 2 | Molmo3-4B; Molmo3-8B |
| `ru:google/medgemma-2-a4b-it` | 2 | medgemma-2-A4B-it; medgemma-2-E4B-it |

## Tier 4 catalog entries

| Variant ID | Model | Reason |
| --- | --- | --- |
| `2025-02_gemma_2` | Gemma 2 | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-03_qwen2_5_omni` | Qwen2.5-Omni | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-07_glm_4_5` | GLM-4.5 | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-07_grok_4` | Grok 4 | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-08_glm_4_5v` | GLM-4.5V | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-09_gemini_robotics_1_5` | Gemini Robotics 1.5 | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-09_glm_4_6` | GLM-4.6 | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-11_grok_4_1_fast` | Grok 4.1 Fast | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-12_glm_4_6v` | GLM-4.6V | archive type unresolved; do not infer depth solely from PDF storage |
| `2025-12_glm_4_7` | GLM-4.7 | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-03_glm_5_turbo` | GLM-5-Turbo | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-03_gpt_5_3_instant` | GPT-5.3 Instant | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-03_gpt_5_4_thinking` | GPT-5.4 Thinking | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-04_glm_5v_turbo` | GLM-5V-Turbo | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-04_gpt_5_5` | GPT-5.5 | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-04_hy3_preview` | Hy3-preview | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-05_gpt_5_5_instant` | GPT-5.5 Instant | archive type unresolved; do not infer depth solely from PDF storage |
| `2026-06_glm_5_2` | GLM-5.2 | archive type unresolved; do not infer depth solely from PDF storage |
| `allenai--molmoweb-2` | MolmoWeb 2 | catalog URL only; actual source depth unverified |
| `google--gemini-4-argon` | Gemini 4 Argon | catalog URL only; actual source depth unverified |
| `google--medgemma-2-a4b-it` | medgemma-2-A4B-it | no catalog report |
| `google--medgemma-2-e4b-it` | medgemma-2-E4B-it | no catalog report |
| `inclusionai--duo-1-0-distill` | Duo-1.0-distill | no catalog report |
| `inclusionai--duo-1-0-distill-quant` | Duo-1.0-distill-quant | no catalog report |
| `openai--gpt-5-6` | GPT-5.6 | catalog URL only; actual source depth unverified |
| `openai--gpt-6-1-terra` | GPT-6.1 Terra | catalog URL only; actual source depth unverified |
| `openai--gpt-6-2` | GPT-6.2 | catalog URL only; actual source depth unverified |
| `openai--gpt-6-astra` | GPT-6 Astra | catalog URL only; actual source depth unverified |
| `openai--gpt-6-sol` | GPT-6 Sol | catalog URL only; actual source depth unverified |

## Reproduce and review

```sh
uv run python -m analytics.normalization.build_release_units
uv run python -m analytics.normalization.build_release_units --check
make check
uv run python scripts/report_catalog.py build
make observatory-check observatory-publish
git diff --exit-code -- docs README.md data/catalog.json .github/workflows
```

Use exact catalog IDs in the override file. Do not silently merge similar family names,
models that only share a report, or later releases. A singleton may be pending human adjudication.
Nothing in Phase 1 reads the network or publishes an HTML or Pages change.
