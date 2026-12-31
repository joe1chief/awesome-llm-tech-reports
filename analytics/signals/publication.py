"""Choose collection work without losing a completed, unpublished query window."""

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path


def read_json(path):
    if not path.is_file():
        return {}
    return json.loads(path.read_bytes())


def complete_receipt(receipt, lookback):
    return not (receipt.get("schema_version") != 2 or receipt.get("resume_key") != lookback
            or receipt.get("status") != "complete"
            or not isinstance(receipt.get("phrase_batches"), int)
            or receipt["phrase_batches"] <= 0
            or receipt.get("completed_queries") != receipt["phrase_batches"]
            or receipt.get("pending_queries") != 0)


def pending_window(receipt, published, lookback, today):
    """A complete receipt can still need publication after a skipped/failed job."""
    if not complete_receipt(receipt, lookback):
        return None
    since, until = (date.fromisoformat(receipt[key]) for key in ("since", "until"))
    if not since <= until <= today or (until - since).days > 1100:
        raise ValueError("Invalid completed arXiv window")
    last = published.get("until")
    if last and date.fromisoformat(last) > until:
        return None  # Do not revive an older already superseded window.
    if (not last or date.fromisoformat(last) < until
            or published.get("status") != "complete"
            or published.get("pending_queries") != 0
            or published.get("arxiv_papers", 0) < receipt.get("total_cached_papers", 0)):
        return since.isoformat(), until.isoformat()
    return None


def choose(root, *, mode, lookback, follow_up, today):
    cold = root / ".cache/signal_layer"
    receipt = read_json(cold / f"arxiv.{lookback}.receipt.json")
    if not receipt:
        receipt = read_json(cold / "arxiv.receipt.json")
    if receipt.get("resume_key") != lookback:
        receipt = {}
    published = read_json(root / "data/signals/crossing_watchlist.json").get("coverage", {})
    pending = pending_window(receipt, published, lookback, today)
    if follow_up:
        if not complete_receipt(receipt, lookback) or pending:
            mode = "collect"
        elif read_json(cold / "arxiv.history.receipt.json").get("history", {}).get("ready") is False:
            mode = "restore"
        else:
            mode = "idle"
    if mode == "collect":
        if (root / "data/snapshots" / f"crossing_{today.isoformat()}.json").is_file():
            # Preserve the immutable daily snapshot; revisit pending work on the next run.
            return "idle", "-", "-", "snapshot_already_published_today"
        if pending:
            return "collect", *pending, "completed_window_pending_publication"
    return mode, "-", "-", "scheduled_or_manual"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("collect", "restore"), required=True)
    parser.add_argument("--lookback", choices=("14d", "36m"), required=True)
    parser.add_argument("--follow-up", choices=("true", "false"), required=True)
    args = parser.parse_args()
    print(*choose(Path.cwd(), mode=args.mode, lookback=args.lookback,
                  follow_up=args.follow_up == "true", today=datetime.now(timezone.utc).date()))


if __name__ == "__main__":
    main()
