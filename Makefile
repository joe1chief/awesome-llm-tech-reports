.PHONY: check header observatory-check observatory-audit observatory-build observatory-matrix-check observatory-publish
check: taxonomy-check
	uv run ruff check
	uv run pytest
	node --test .github/actions/wait-pages-artifact/test.cjs tests/test_pdf_links.cjs tests/test_institution_matrix.cjs
	node --check docs/js/app.js
	node --check docs/js/arena_compare.js
	node --input-type=module --check < docs/observatory/atlas/crossing.js
	uv run python -m analytics.signals.build_signal_layer --check
	uv run python scripts/report_catalog.py check $(CATALOG_CHECK_ARGS)

header:
	python3 scripts/generate_header_figs.py

observatory-check:
	uv run python scripts/report_observatory.py check
	uv run python scripts/report_observatory_llm.py check-pilot

observatory-audit:
	uv run python scripts/report_observatory.py audit

observatory-build:
	uv run python scripts/report_observatory_matrix.py build

observatory-matrix-check:
	uv run python scripts/report_observatory_matrix.py check

observatory-publish:
	uv run python scripts/report_observatory_publish.py strict

.PHONY: atlas-build atlas-check
atlas-build:
	uv run python -m analytics.publish_atlas

atlas-check:
	uv run python -m analytics.publish_atlas --check

.PHONY: phase5-preview
phase5-preview:
	uv run python -m analytics.operations.deep_track --dry-run --max-docs 5
	$(MAKE) atlas-check observatory-check observatory-publish

.PHONY: taxonomy-check
taxonomy-check:
	uv run python analytics/taxonomy/validate_taxonomy.py
