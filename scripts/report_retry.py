"""Bounded work scheduling shared by refreshes; persisted as existing source state."""

from collections import defaultdict, deque
from datetime import date, timedelta

RETRY_SOURCE = "report-retries"


def after_days(day, count):
    return (date.fromisoformat(day) + timedelta(days=count)).isoformat()


def retry_delay(attempt):
    return min(7, 2 ** min(3, max(0, attempt - 1)))


def remember_candidate(seen, key, stamp, today, candidate, reason, *, failed=True):
    previous = seen.get(key)
    previous = previous if isinstance(previous, dict) and previous.get("stamp") == stamp else {}
    attempts = previous.get("attempts", 0) + int(failed)
    seen[key] = {
        "stamp": stamp,
        "first_pending": previous.get("first_pending", today),
        "retry_on": after_days(today, retry_delay(attempts)) if failed else today,
        "attempts": attempts,
        "reason": reason,
        "candidate": candidate,
    }


def pending_candidates(entries, seen, key_for, *, dedupe=True):
    """A fresh observation supersedes buffered metadata; a paginated feed may omit old work."""
    fresh = []
    observed = set()
    for entry in entries:
        key = key_for(entry)
        if not dedupe or key not in observed:
            fresh.append(entry)
        observed.add(key)
    for key, retry in seen.items():
        if key not in observed and isinstance(retry, dict) and retry.get("candidate"):
            fresh.append(retry["candidate"])
    return sorted(
        fresh,
        key=lambda entry: (
            not isinstance(retry := seen.get(key_for(entry)), dict),
            retry.get("first_pending", "") if isinstance(retry, dict) else "",
        ),
    )


def pending_health(seen, today):
    pending = [entry for entry in seen.values() if isinstance(entry, dict)]
    reasons = defaultdict(int)
    for entry in pending:
        reasons[entry.get("reason", "legacy retry")] += 1
    return {
        "queued": len(pending),
        "due": sum(entry.get("retry_on", today) <= today for entry in pending),
        "oldest_pending": min((entry["first_pending"] for entry in pending if entry.get("first_pending")), default=None),
        "reasons": dict(sorted(reasons.items())),
    }


def document_batch(due, limit, prior):
    """Reserve a minority share for upgrades and rotate vendors independently in each tier."""
    groups = {"first_document": defaultdict(deque), "upgrade": defaultdict(deque)}
    for when, row in sorted(due, key=lambda entry: (entry[0], entry[1]["key"])):
        kind = "upgrade" if row.get("report") else "first_document"
        groups[kind][row["key"].split("/", 1)[0]].append(row)
    cursors = dict(prior.get("last_vendor", {}))
    last_kind = prior.get("last_kind")
    upgrade_quota = max(1, limit // 4)
    selected = defaultdict(int)
    for _ in range(limit):
        first, upgrade = groups["first_document"], groups["upgrade"]
        if not first and not upgrade:
            return
        if not first:
            kind = "upgrade"
        elif not upgrade:
            kind = "first_document"
        elif limit == 1:
            kind = "first_document" if last_kind != "first_document" else "upgrade"
        else:
            kind = "first_document" if selected["first_document"] < limit - upgrade_quota else "upgrade"
        vendors = groups[kind]
        ordered = sorted(vendors)
        vendor = next((name for name in ordered if name > cursors.get(kind, "")), ordered[0])
        row = vendors[vendor].popleft()
        if not vendors[vendor]:
            del vendors[vendor]
        selected[kind] += 1
        cursors[kind] = vendor
        last_kind = kind
        yield kind, row, {"last_vendor": cursors.copy(), "last_kind": last_kind}
