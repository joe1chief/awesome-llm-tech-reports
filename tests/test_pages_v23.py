from datetime import datetime, timezone
from pathlib import Path

import pytest

from report_pages_receipt import END, START, stamp


ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def test_v23_has_one_masthead_action_and_neutral_secondary_controls():
    home = (DOCS / "index.html").read_text()
    assert home.count('class="almanac-primary"') == 1
    assert 'class="almanac-primary" href="#archive"' in home
    assert home.count("Search the catalog") == 1
    assert "observatory-home-primary" not in home
    layout = (DOCS / "css/lmsys.css").read_text()
    assert ".hero-stat-value { display: block; color: var(--ink-primary)" in layout
    assert 'id="summary-documents"' in home and 'class="almanac-sky"' in home


def test_deployment_receipt_is_traceable_and_does_not_claim_collection_success():
    home = (DOCS / "index.html").read_text()
    when = datetime(2026, 12, 8, 10, 30, tzinfo=timezone.utc)
    marked = stamp(home, "joe1chief/awesome-llm-tech-reports", "48021628795", when)
    assert '<time datetime="2026-12-08T10:30:00+00:00">2026-12-08 10:30 UTC</time>' in marked
    assert "actions/runs/48021628795" in marked
    assert "Snapshot packaged" in marked and "Scheduled refresh: every 8 hours" in marked
    assert "actions/runs/48021628795" not in home
    assert stamp(marked, "joe1chief/awesome-llm-tech-reports", "48021628795", when) == marked
    with pytest.raises(ValueError):
        stamp(home, 'bad" url/repo', "123", when)
    with pytest.raises(ValueError):
        stamp(END + START, "owner/repo", "123", when)


def test_deploy_stamps_only_the_uploaded_copy():
    workflow = (ROOT / ".github/workflows/deploy.yml").read_text()
    assert 'cp -R docs "$RUNNER_TEMP/catalog-pages"' in workflow
    assert 'scripts/report_pages_receipt.py "$RUNNER_TEMP/catalog-pages/index.html"' in workflow
    assert "path: ${{ runner.temp }}/catalog-pages" in workflow
