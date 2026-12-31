"""Publication retries preserve the original window and immutable snapshots."""
import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from analytics.signals.publication import choose

TODAY = date(2026, 12, 31)
WEEK = {"schema_version": 2, "resume_key": "14d", "status": "complete",
        "since": "2026-12-17", "until": "2026-12-30", "phrase_batches": 29,
        "completed_queries": 29, "pending_queries": 0, "total_cached_papers": 6269}
PUBLISHED = {"until": "2026-12-09", "status": "partial", "pending_queries": 33,
             "arxiv_papers": 5548}


def write(root, name, value):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def setup(root, *, receipt=WEEK, published=PUBLISHED, history_ready=True):
    write(root, ".cache/signal_layer/arxiv.14d.receipt.json", receipt)
    write(root, ".cache/signal_layer/arxiv.history.receipt.json", {"history": {"ready": history_ready}})
    write(root, "data/signals/crossing_watchlist.json", {"coverage": published})


def select(root, *, follow_up=True):
    return choose(root, mode="collect", lookback="14d", follow_up=follow_up, today=TODAY)


@pytest.mark.parametrize("follow_up", [True, False])
def test_complete_unpublished_window_is_revalidated_on_current_base(tmp_path, follow_up):
    setup(tmp_path)
    assert select(tmp_path, follow_up=follow_up) == (
        "collect", "2026-12-17", "2026-12-30", "completed_window_pending_publication")


def test_successful_publication_idles_only_follow_up(tmp_path):
    setup(tmp_path, published={"until": WEEK["until"], "status": "complete",
                               "pending_queries": 0, "arxiv_papers": 6269})
    assert select(tmp_path)[0] == "idle"
    assert select(tmp_path, follow_up=False)[:3] == ("collect", "-", "-")


def test_partial_and_history_recovery_paths_remain(tmp_path):
    setup(tmp_path, receipt={**WEEK, "status": "partial", "pending_queries": 6})
    assert select(tmp_path)[:3] == ("collect", "-", "-")
    setup(tmp_path, history_ready=False, published={
        "until": WEEK["until"], "status": "complete", "pending_queries": 0, "arxiv_papers": 6269})
    assert select(tmp_path)[0] == "restore"


def test_completed_window_with_unready_history_still_collects_then_repairs(tmp_path):
    setup(tmp_path, history_ready=False)
    assert select(tmp_path)[:3] == ("collect", WEEK["since"], WEEK["until"])


def test_newer_publication_does_not_revive_old_window(tmp_path):
    setup(tmp_path, published={"until": "2026-12-31", "status": "complete",
                               "pending_queries": 0, "arxiv_papers": 6500})
    assert select(tmp_path)[0] == "idle"


def test_daily_snapshot_is_not_overwritten(tmp_path):
    setup(tmp_path)
    write(tmp_path, "data/snapshots/crossing_2026-12-31.json", {})
    assert select(tmp_path)[-1] == "snapshot_already_published_today"


def test_invalid_receipt_is_not_a_completed_window(tmp_path):
    setup(tmp_path, receipt={**WEEK, "pending_queries": 1, "completed_queries": 28})
    assert select(tmp_path)[:3] == ("collect", "-", "-")
    assert select(tmp_path, follow_up=False)[:3] == ("collect", "-", "-")


def test_cold_cache_follow_up_collects(tmp_path):
    assert select(tmp_path)[:3] == ("collect", "-", "-")


def test_workflow_preserves_release_gates():
    root = Path(__file__).resolve().parents[1]
    jobs = yaml.safe_load((root / ".github/workflows/signal_weekly.yml").read_text())["jobs"]
    collect = next(s["run"] for s in jobs["collect"]["steps"] if s.get("id") == "collect")
    assert "analytics.signals.publication" in collect
    assert 'window=(--since "$window_since" --until "$window_until")' in collect
    assert '--resume-key "$LOOKBACK" --require-complete "${window[@]}"' in collect
    publish = jobs["publish"]
    assert "vars.REPORTS_SIGNAL_AUTO_PUBLISH == 'true'" in publish["if"]
    gate = next(s["run"] for s in publish["steps"] if s.get("id") == "commit")
    assert '== "$GITHUB_SHA"' in gate
    assert "Immutable snapshot already exists" in gate
    assert "Cold cache is incomplete" in gate
    assert "sync_artifacts audit --staged" in gate
    assert jobs["deploy"]["with"]["require_current"] is True
