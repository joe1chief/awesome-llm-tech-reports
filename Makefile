.PHONY: check header
check:
	uv run ruff check
	uv run pytest
	node --test .github/actions/wait-pages-artifact/test.cjs tests/test_pdf_links.cjs
	node --check docs/js/app.js
	node --check docs/js/arena_compare.js
	uv run python scripts/report_catalog.py check $(CATALOG_CHECK_ARGS)

header:
	python3 scripts/generate_header_figs.py
