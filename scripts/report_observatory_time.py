"""Conservative as-of membership using dated GitHub main-branch tree receipts."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from hashlib import sha1
from html import escape
import re

from report_observatory import DATA, DOMAINS, day, load, need, shape

REPO = "https://github.com/joe1chief/awesome-llm-tech-reports"
WORKFLOW_ID = 415840469
OID = re.compile(r"[a-f0-9]{40}")
STATES = ("exact_archive", "different_blob", "path_not_in_tree")


def blob_oid(row, root):
    path = (root / row["archive_path"]).resolve()
    need(path.is_relative_to(root.resolve()) and path.is_file(), "Cannot fingerprint historical archive")
    with path.open("rb") as f:
        digest = sha1(f"blob {path.stat().st_size}\0".encode(), usedforsecurity=False)
        for chunk in iter(lambda: f.read(2 ** 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def timestamp(value):
    need(isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", value),
         "Historical receipt must use UTC seconds")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def receipt_from_api(run, commit, tree, docs):
    """Tie run ID -> checkout commit -> tree OID -> one blob identity per path."""
    full_name = REPO.split("github.com/", 1)[1]
    need(run["repository"]["full_name"] == full_name and run["head_repository"]["full_name"] == full_name
         and run["repository"]["private"] is False, "Unexpected repository in receipt")
    need(run["workflow_id"] == WORKFLOW_ID and run["head_branch"] == "main" and run["event"] == "schedule"
         and run["status"] == "completed" and run["conclusion"] == "success", "Unexpected run in receipt")
    need(run["head_sha"] == commit["sha"] and commit["tree"]["sha"] == tree["sha"], "Unbound historical tree")
    need(tree["truncated"] is False, "Truncated tree cannot establish absence")
    paths = {entry["path"]: entry["sha"] for entry in tree["tree"] if entry["type"] == "blob"}
    return {"run_id": run["id"], "workflow_id": run["workflow_id"], "branch": run["head_branch"],
            "event": run["event"], "head_sha": commit["sha"], "tree_sha": tree["sha"], "run_created_at": run["created_at"],
            "blobs": {row["catalog_id"]: paths.get(row["archive_path"]) for row in docs}}


def build(authored, corpus, root, fingerprint=blob_oid):
    shape(authored, "version sample_id cutoffs checkpoints", "time-slice register")
    need(authored["version"] == 1 and authored["sample_id"] == corpus["sample_id"], "Time-slice sample changed")
    cuts = authored["cutoffs"]
    need(isinstance(cuts, list) and bool(cuts) and cuts == sorted(set(cuts)), "Unordered or duplicate cutoffs")
    dates = [day(cut) for cut in cuts]
    dcs = {r["catalog_id"]: r for r in corpus["documents"]}
    local = {k: fingerprint(row, root) for k, row in dcs.items()}
    times = []
    run_ids = set()
    for checkpoint in authored["checkpoints"]:
        shape(checkpoint, "run_id workflow_id branch event head_sha tree_sha run_created_at blobs", "historical checkpoint")
        run = checkpoint["run_id"]
        observed = timestamp(checkpoint["run_created_at"])
        need(type(run) is int and run > 0 and run not in run_ids, "Invalid or repeated workflow run")
        need(checkpoint["workflow_id"] == WORKFLOW_ID and checkpoint["branch"] == "main"
             and checkpoint["event"] == "schedule", "Historical receipt must be a catalog schedule on main")
        need(all(isinstance(checkpoint[k], str) and OID.fullmatch(checkpoint[k]) for k in ("head_sha", "tree_sha")),
             "Historical receipt has an invalid commit or tree")
        inventory = checkpoint["blobs"]
        need(isinstance(inventory, dict) and set(inventory) == set(dcs), "Receipt must cover expected archive paths")
        need(all(v is None or isinstance(v, str) and OID.fullmatch(v) for v in inventory.values()),
             "Invalid historical blob identity")
        need(not times or times[-1][0] < observed, "Historical receipt timestamps must rise strictly")
        times.append((observed, checkpoint))
        run_ids.add(run)
    need(bool(times), "No dated checkpoint")

    def classify(checkpoint, key):
        saved = checkpoint["blobs"][key]
        return "path_not_in_tree" if saved is None else "exact_archive" if saved == local[key] else "different_blob"

    first_verified = {}
    for observed, checkpoint in times:
        for key in dcs:
            if classify(checkpoint, key) == "exact_archive":
                first_verified.setdefault(key, observed.strftime("%Y-%m-%dT%H:%M:%SZ"))
    anchors = []
    for cut, date_value in zip(cuts, dates):
        ceiling = datetime.combine(date_value, datetime.max.time(), tzinfo=timezone.utc)
        past = [row for observed, row in times if observed <= ceiling]
        if not past:
            anchors.append({"cutoff_utc": cut, "status": "no_eligible_checkpoint", "counts": None,
                            "by_stratum": None, "membership": None, "checkpoint": None})
            continue
        checkpoint = past[-1]
        status = {key: classify(checkpoint, key) for key in sorted(dcs)}
        count = Counter(status.values())
        strata = {d: sum(status[k] == "exact_archive" for k, row in dcs.items() if row["stratum"] == d) for d in DOMAINS}
        anchors.append({"cutoff_utc": cut, "status": "verified_checkpoint", "counts": {s: count[s] for s in STATES},
                        "by_stratum": strata, "membership": status,
                        "checkpoint": {k: v for k, v in checkpoint.items() if k != "blobs"}})
    return {"version": 1, "cutoff_semantics": "Latest selected catalog schedule head at or before end of UTC day.",
            "coverage_scope": "Exact local PDF bytes in sampled public main trees; not first publication or contemporary review.",
            "historical_prediction_ready": False,
            "prediction_limit": "The core sample was selected later and there is no prospective frozen candidate universe.",
            "corpus_size": len(dcs), "first_verified_checkpoint_by_document": first_verified, "slices": anchors}


def render(bundle):
    rows = []
    for s in bundle["slices"]:
        cut = escape(s["cutoff_utc"])
        cp, counts = s["checkpoint"], s["counts"]
        if cp is None:
            rows.append(f'<tr><th scope="row">{cut}</th><td colspan="4">No dated checkpoint retained; coverage unknown</td></tr>')
            continue
        run_url = f'{REPO}/actions/runs/{cp["run_id"]}'
        commit_url = f'{REPO}/tree/{cp["head_sha"]}'
        rows.append(f'<tr><th scope="row">{cut}</th><td><a href="{run_url}">{escape(cp["run_created_at"])}</a> · '
                    f'<a href="{commit_url}">Pinned tree</a></td><td>{counts["exact_archive"]}/{bundle["corpus_size"]}</td>'
                    f'<td>{counts["different_blob"]}</td><td>{counts["path_not_in_tree"]}</td></tr>')
    return f"""<section id="historical-coverage"><h2>Historical archive coverage</h2>
<p>Each cutoff uses the latest selected scheduled run at or before that UTC date. The checked-out main commit,
not a model’s release date, establishes whether the exact PDF bytes were present.</p>
<div class="scroll" tabindex="0"><table><thead><tr><th scope="col">Cutoff (UTC)</th><th scope="col">Dated checkpoint</th>
<th scope="col">Exact PDF matches</th><th scope="col">Different bytes</th>
<th scope="col">Path not in tree</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p>Not in this tree does not mean unpublished. Coverage says nothing about the first publication date,
concept adoption or trend. This retrospectively selected set is not suitable for historical prediction tests.</p></section>"""

def main():
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description="Check frozen receipts against downloaded GitHub API responses.")
    parser.add_argument("responses_dir", type=Path)
    args = parser.parse_args()
    docs = load(DATA / "corpus.json")["documents"]
    for cp in load(DATA / "archive-receipts.json")["checkpoints"]:
        d = args.responses_dir
        rebuilt = receipt_from_api(load(d / f'run-{cp["run_id"]}.json'),
                                   load(d / f'commit-{cp["head_sha"]}.json'),
                                   load(d / f'tree-{cp["tree_sha"]}.json'), docs)
        need(rebuilt == cp, f'API record does not match receipt for run {cp["run_id"]}')
        print(f'Verified run {cp["run_id"]}: {len(rebuilt["blobs"])} paths')


if __name__ == "__main__":
    main()
