# Model catalog maintenance

[data/catalog.json](data/catalog.json) is the public snapshot. The catalog builder generates the README index, the Pages catalog, the release timeline, and the technical word cloud. The timeline includes dated releases awaiting documentation. The README and website indexes list models with a source document.

## Discovery and inclusion

The refresh scans the Hugging Face organizations and vendor indexes in [configs/report-sources.json](configs/report-sources.json). Each source has its own cursor. Failed or deferred items can be retried without discarding work from other sources.

Beipo, Cloudflare, Deep Principle, KRAFTON, Nex-AGI, Nous Research, Preferred Networks, Ricursive, Sber and SenseTime now have Hub feeds alongside their reviewed backfills. The watcher checks the owner and applies `hub_model_pattern` to the entire repository name, ignoring case. A new untagged model must identify itself as a generative model in its pinned card. Existing release IDs and announcement dates survive Hub updates.

ZCode is a separate dated release source. Only explicit Coding Plan availability notices count; app updates that merely mention a model do not. For configured Hugging Face families without a recognized task tag, the watcher requires the revision-pinned card to identify the model and its generative purpose. A missing card can be retried without treating the revision as collected.

Eligible candidates that hit a request failure or a scan budget are stored as small records in that source's existing cursor. They can still be checked after a feed rotates, without saving page bodies. A new observation supersedes an older candidate. Transient item failures back off by 1, 2, 4, then at most 7 days; hitting a budget does not count as an error. A failed or deferred scan does not advance its watermark.

Official-index errors distinguish primary and fallback requests without logging query strings. A reachable fallback does not mark the primary scan clean. Guaranteed publisher document indexes (currently Anthropic's system-card table) are resolved separately from release feeds: a card can enrich an existing release but cannot create a release or change its date. The card scan uses the collection floor rather than the latest scan date, checks a changed author URL promptly, and rechecks unchanged URLs at most once a month after success, within the same request budget. Video and image links are not report candidates; extensionless publisher PDFs remain eligible when their contents verify the model identity.

Amazon discovery uses the publisher's AWS news index. Thinking Machines discovery checks its official news and Hub organization. For a verified release, retain the public announcement date rather than treating a Hub repository's creation date as launch.

A successful recheck of an existing model card or official page waits seven days before another opportunistic upgrade attempt. First-document checks and failed source lookups retain their previous backoff, so this releases some queue capacity without raising the per-run request budget or dropping due work.

Report retries are split between releases awaiting their first document and releases eligible for an upgrade. When both queues are active, most slots go to first documents. Vendors rotate within each queue, and the cursor is saved together with the release result. The workflow summary reports source coverage separately from deployment, with each source's last clean scan, backlog, and reasons for delays. A successful Pages deployment does not imply complete source coverage.

Reviewed `publisher_documents` entries match an exact catalog model. For GitHub sources, the resolver verifies that the publisher's revision-pinned README links the approved repository path, then downloads the PDF from the same commit. Publisher PDF endpoints may be extensionless. In both cases the document must be complete and its PDF cover or metadata must match the configured subject; catalog variants share a document only when explicitly mapped. A failed or mismatched lookup retains the prior document and reports the failure. The mapped documents use the existing bounded report recheck window; GitHub documents keep a stable identity and a content SHA-256 across revisions.

The site links an archived copy when present, otherwise a direct official or arXiv PDF. Model cards and system cards keep their document labels; a PDF button does not change the document type. No new external PDFs are mirrored by these mappings.

The resolver checks report links in revision-pinned Hugging Face model cards, then matches arXiv papers and checks official vendor sources. A model card or official technical page can serve as the source when a standalone report is unavailable. Releases that still need a stronger source are checked daily for their first 30 days and weekly through day 90.

### Late reports

After day 90, the watcher groups public releases with missing documents, technical pages or cards by publisher and model family. It skips local archives and releases with an active retry. Each run checks up to three due families or reviewed GitHub repositories after the normal retry queues. `--late-limit N` changes this budget, capped by `--limit`. Set it to zero to disable these polls. `--backfill-only` skips live discovery. A successful group waits seven days before its next poll. Failures back off for 1, 2, 4 and then 7 days.

The arXiv search includes the publisher and report titles because paper metadata sometimes omits the affiliation. The watcher checks the six most recently updated results. A paper needs a matching affiliation or a verified byline, such as the configured `arxiv_authors` entry for [Qwen Team](https://arxiv.org/html/2505.09388v1). The title must name the exact model or its family. A family report also needs the full variant in an architecture or model configuration table. Benchmark comparisons and passing mentions are insufficient. The search uses the revision date for discovery and keeps the paper's original publication date.

New Hub revisions and official report notices can still enrich an older release. A document notice for a known model preserves its launch date. For reviewed GitHub mappings the watcher checks the repository head first and verifies the pinned README and approved PDF on change. Unchanged paper revisions and repository heads skip repeat document downloads. The `late-reports` source state shares the existing database with the regular queues.

Read `sources[].targets`, `events`, `updated`, `review` and `warnings` in the `late-reports` preview entry. The Actions summary links to papers that need manual review. A review item leaves the existing document in place. Reuse a local SQLite file to observe rotation and deduplication across previews.

The public catalog covers language, vision-language, and generative multimodal models. Task metadata, tags, and known model families help exclude releases such as embeddings, classifiers, robot controllers, and standalone draft models. Quantized packages are grouped with the base model when their relationship is known.

The [parameter policy](configs/report-parameters.json) currently requires at least 3 billion total parameters when the count can be established. MoE models use total parameters. Models with an unknown count remain eligible. The same rules apply when previously collected releases are published again.

Use [configs/report-backfill.json](configs/report-backfill.json) to add dated official evidence for missed releases or correct existing entries. Set `historical` to import an older release outside the replay window, or use `correction` to replace an incorrect date, source, or excerpt. Review redistribution rights before adding an exact PDF URL to a vendor's mirror list. Approved PDFs are stored under the release year and organization and in the flat `pdf/` archive.

When adding a PDF, verify the specific model against the document title, cover, or an explicit model-specific link. Generic labels do not establish identity, and a readable cover takes precedence over a referring label. Use [configs/report-document-repairs.json](configs/report-document-repairs.json) only for verified misattributions: the repair applies to the exact release key and old document ID, including when that ID is still in stored state. It does not overwrite a different report or a local archive.

OpenAI's newsroom feed includes research and customer stories. Retry release or card candidates, not incidental model mentions. A verified Hugging Face card revision can replace a floating link only for the same repository; the release date and URL stay unchanged. A pending source retry reports its stored reason rather than calling every deferral a scan limit.

## Local commands

Use Python 3.11 or later, Node.js, and uv. Run these commands from the repository root.

```sh
make check
uv run python scripts/report_watch.py --vendor meituan --strict
uv run python scripts/report_watch.py --vendor alibaba_qwen --late-limit 3 --sqlite .report-state/preview.sqlite3
uv run python scripts/report_catalog.py build
```

The watcher previews changes by default. Pass `--since YYYY-MM-DD` to replay from a specific date. Use `--strict` to get a nonzero exit status for source errors, deferred items, or document lookup warnings. To inspect a local publication, use a full checkout with `REPORTS_DATABASE_URL` unset and pass `--publish --sqlite .report-state/watch.sqlite3`. Reuse the SQLite path when repeating a replay so completed work can be skipped.

For a sparse checkout, use a Git file manifest to validate the PDF paths.

```sh
git ls-tree -r --name-only HEAD > /tmp/llm-report-files.txt
make check CATALOG_CHECK_ARGS='--pdf-manifest /tmp/llm-report-files.txt'
```

## Technical word cloud

The word cloud uses the latest release year with indexed documents. A newer timeline year with only undocumented releases does not move the cloud to an empty year. The extractor reads archived PDFs, source PDFs, model cards, and official technical pages. It skips references and navigation where possible and uses the catalog excerpt when it cannot extract readable source text. Terms count once per distinct document. The glossary in [configs/report-terms.json](configs/report-terms.json) normalizes English and Chinese aliases, and the extractor also recognizes recurring technical phrases.

Each scheduled run processes up to 30 new or due sources. To process a larger batch, dispatch the refresh workflow with `mode=publish` and `word_cloud_only=true`. For a local run using archived PDFs, run `uv run python scripts/report_wordcloud.py --local-only --limit 250` and rebuild the catalog. The repository stores extracted terms in [data/report-text-terms.json](data/report-text-terms.json). The site publishes [term counts, source coverage, and the displayed terms](docs/data/word-cloud.json).

## GitHub Actions and Supabase

[Refresh model technical reports](.github/workflows/refresh-reports.yml) runs every eight hours when the `REPORTS_AUTO_REFRESH` repository variable is `true`. Pushes to `main` on configured paths rebuild the snapshot from stored and verified evidence and deploy it. Use the workflow's `preview` mode to inspect source results, or `publish` to save and deploy a refresh. A failed Pages deployment can be rerun for the same published commit.

The workflow runs `make check` on the incoming catalog and again on the newly generated snapshot before committing it. If the second check fails, the public catalog stays on the previous version. Inspect the failing test in **Publish verified changes**. The next run reuses the release records and source cursors already saved in the database.

For a new deployment, apply the [Supabase migration](supabase/migrations/202611120001_llm_reports.sql) and provision a login for `reports_runtime` with access to the `llm_reports` schema. Store the session pooler connection in the `REPORTS_DATABASE_URL` Actions secret. Run a preview to confirm discovery, then publish and check the Pages deployment before enabling the schedule.

If the shared `ai-research-radar` repository is resumed, review its workflow states and existing delivery drafts there before enabling live delivery.

### README almanac figures

`make header` rebuilds the cover, Fig. 1, and local navigation badges. The main catalog build and check run the same generator automatically, including during scheduled publication. The cover counts documented models, distinct archived files, and organizations, and shows the date span of all release records. Figures embed local artwork and path-based type; no remote image or font request is required. The scheduled interval is not a guarantee of successful collection.

The README summary, report index, archive links, and preview captions are generated between the `REPORT-CATALOG` markers. Edit the generator, not the generated section. Each scheduled publication runs `scripts/stage-report-snapshot.sh` after collection. It builds and checks the outputs, then stages README, its figures, and Pages data from the same snapshot. The workflow commits only when the staged files changed. The offline publication regression test runs that same staging command with changed fixture data and proves an identical rerun creates no diff. The latest recorded event describes snapshot coverage, not the date of a successful collection. The cover URL includes its content fingerprint so changed counts reach GitHub's image cache.

Cover artwork: Albrecht Dürer, [*The Northern Celestial Hemisphere* (1515)](https://commons.wikimedia.org/wiki/File:Albrecht_D%C3%BCrer,_The_Northern_Celestial_Hemisphere,_1515,_NGA_43181.jpg), National Gallery of Art, NGA 43181 ([CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/)).

The README cover, overview plate, local badges, timeline preview, and word cloud share checked-in vector glyphs. The cover, timeline, and word cloud regenerate from catalog data. Fig. 1 and the badges also regenerate: they count configured Hub organizations and official entry URLs (not successful scans), documented and pending releases, timeline events, and distinct archived PDFs. GitHub renders the surrounding Markdown with its own typography.
