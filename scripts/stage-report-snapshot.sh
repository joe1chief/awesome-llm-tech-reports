#!/usr/bin/env bash
# Run from the repository root in the initialized Python environment.
set -euo pipefail

python scripts/report_catalog.py build
python scripts/report_catalog.py check
# Fast Track emits grouping on production runs. The standalone catalog builder
# also works when no canonical grouping projection has been generated yet.
grouping=()
if [[ -f docs/data/release-units.json ]]; then
  grouping+=(docs/data/release-units.json)
fi
git add -- README.md data assets/diagrams assets/badges docs/data/models.json \
  docs/data/catalog-version.json "${grouping[@]}" docs/data/word-cloud.json docs/timeline.html \
  docs/assets/diagrams/technical-word-cloud.svg ':(glob)20*/**/*.pdf' ':(glob)pdf/*.pdf'

if git diff --cached --quiet -- README.md; then
  echo 'README snapshot unchanged.'
else
  echo 'README snapshot rebuilt and staged with the catalog and site.'
fi
