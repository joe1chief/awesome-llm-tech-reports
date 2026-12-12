"""Produce compact, provenance-aware Crossing Atlas assets from cold public metadata."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from analytics.evaluation.backtest_crossing import make_snapshot
from analytics.extraction.taxonomy import load_taxonomy
from analytics.normalization.institutions import (
    FLAGSHIP, PATH as INSTITUTION_PATH, github_index, load_institutions,
)
from analytics.operations.state import install, read
from analytics.prediction.adoption_crossing import build_watchlist
from analytics.prediction.build_phase3 import json_text
from analytics.prediction.inputs import jsonl
from analytics.signals.ingest_infra_releases import signals as release_signals
from analytics.signals.map_concepts import aggregate_features
from analytics.publish_atlas import build_atlas

ROOT = Path(__file__).resolve().parents[2]
COLD = Path(".cache/signal_layer")
HOT = Path("data/signals")
WEB = Path("docs/observatory/atlas/signals")
FILES = ("crossing_watchlist.json", "concept_trajectories.json")
SNAPSHOT_RE = re.compile(r"crossing_\d{4}-\d{2}-\d{2}\.json")
MAX_HOT = 2_000_000


def ordinal(value):
    return date.fromisoformat(value[:10]) if isinstance(value, str) and len(value) >= 10 else None


def utc(value):
    if len(value) == 10:
        return datetime.combine(date.fromisoformat(value), time.max, tzinfo=timezone.utc)
    out = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if out.tzinfo is None:
        raise ValueError("Timezone is required for observation time")
    return out.astimezone(timezone.utc)


def https(value):
    if not value:
        return None
    try:
        p = urlsplit(value)
        return value if p.scheme == "https" and p.hostname and not p.username and not p.password else None
    except ValueError:
        return None


def safe_provenance(ev):
    return next((https(e.get("source_url")) for e in ev if https(e.get("source_url"))), None)


def core_events(root, atlas, as_of):
    """Use sealed actual observation receipts, never release-month metadata as observed time."""
    day = atlas["metadata"]["as_of"]
    manifest = read(root / "data/snapshots" / day / "manifest.json")
    seen = max(r["observed_at"] for r in manifest["input_receipts"])
    if utc(seen) > utc(as_of):
        return [], [], []
    evidence = {e["evidence_id"]: e for e in atlas["evidence"] if e["verified_in_source"] is True}
    units = {x["release_unit_id"]: x for x in atlas["units"]}
    docs = {x["doc_id"]: x for x in atlas["documents"]}
    echoes, outcomes, milestones = [], [], []
    for row in atlas["facts"]:
        refs = [evidence[x] for x in row.get("evidence_ids", ()) if x in evidence]
        if row.get("stance") not in {"cited_only", "ablated_rejected"} or not refs:
            continue
        published = docs.get(row["doc_id"], {}).get("published_date")
        echoes.append({"concept_id": row["concept_id"], "stance": row["stance"],
                       "release_unit_id":row["release_unit_id"], "doc_id":row["doc_id"], "observed_at":seen,
                       "evidence_ids":[r["evidence_id"] for r in refs], "verified_in_source":True})
        milestones.append((row["concept_id"], {"stage":"early_echo", "date": published or seen[:10],
                          "label": f"{units[row['release_unit_id']]['name']}: {row['stance'].replace('_', ' ')}",
                          "date_basis":"source_publication" if published else "first_verified_observation",
                          "source_url":safe_provenance(refs), "evidence_ids":[r["evidence_id"] for r in refs]}))
    for edge in atlas["technical_kg"]["edges"]:
        refs = [evidence[x] for x in edge.get("evidence_ids", ()) if x in evidence]
        cid = edge.get("concept_id")
        if not cid or not refs:
            continue
        if edge["relation"] == "adopts" and edge.get("stance") == "adopted_production" and edge.get("flagship"):
            stage, target, actor = "flagship", "lab_to_flagship", edge.get("org")
        elif edge["relation"] == "implements":
            stage, target, actor = "infra", "lab_to_infra", edge.get("source")
        else:
            continue
        if not actor:
            continue
        unit = units.get(edge["release_unit_id"], {})
        observed_date = seen[:10]
        published = sorted({
            value for ref in refs
            if (value := docs.get(ref["doc_id"],{}).get("published_date"))
            and re.fullmatch(r"\d{4}-\d{2}-\d{2}",value) and value <= observed_date
        })
        evidence_day = published[0] if published else observed_date
        milestones.append((cid, {"stage":stage, "date":observed_date,
                                "label": unit.get("name") or str(actor), "date_basis":"first_verified_observation",
                                "source_url":safe_provenance(refs), "evidence_ids":[r["evidence_id"] for r in refs]}))
        outcomes.append({"concept_id":cid,"target":target,"actor_id":str(actor),
                         "event_id":edge["edge_id"],"event_date":evidence_day,"observed_at":seen,"verified":True,
                         "event_date_verified":bool(published),
                         "date_basis":"source_disclosure" if published else "observation_only","evidence_ids":[r["evidence_id"] for r in refs]})
    return echoes, outcomes, milestones


def infra_events(root, infos, cutoff):
    """GitHub Release Note mentions are not adoption; only positively checked claims qualify."""
    if not infos:
        return [], []
    taxonomy = load_taxonomy(root / "data/taxonomy/seed_taxonomy.yaml")
    concept_ids = {x["concept_id"] for x in taxonomy["concepts"]}
    owners = github_index(load_institutions(root / INSTITUTION_PATH))
    outcomes, milestones = [], []
    releases = {}
    for row in sorted(infos, key=lambda x: x.get("observed_at", "")):
        if not isinstance(row.get("observed_at"), str) or utc(row["observed_at"]) > utc(cutoff):
            continue
        releases[(row["repo"],row["release_id"])] = row
    for row in releases.values():
        # Reclassify cached raw release text under the active vocabulary without
        # rewriting the provider receipt or backdating the feature contract.
        if isinstance(row.get("title"), str) and isinstance(row.get("body"), str):
            records = release_signals(row["title"], row["body"], taxonomy["concepts"])
        else:
            records = row.get("signals", ())
        for rec in records:
            cid = rec.get("concept_id")
            url = https(row.get("url"))
            if cid not in concept_ids or not url or not rec.get("quote") or rec.get("kind") != "release_note_support":
                continue
            seen = row["observed_at"]
            published = row.get("published_at") or seen
            rid = "release:" + sha256((url + cid + rec["quote"]).encode()).hexdigest()[:24]
            outcomes.append({"concept_id":cid,"target":"lab_to_infra","actor_id":row["repo"],
                             "event_id":f"{row['repo']}:{row['release_id']}:{cid}","event_date":published[:10],"observed_at":seen,"verified":True,"event_date_verified":True,
                             "evidence_ids":[rid]})
            owner_ids = owners.get(row["repo"].split("/", 1)[0].casefold(), ())
            milestones.append((cid, {"stage":"infra","date":published[:10], "institution_ids":list(owner_ids),
                                    "label":row["repo"] + " " + row.get("tag", ""),
                                    "date_basis":"publisher_release","source_url":url,"evidence_ids":[rid]}))
    return outcomes, milestones


def read_optional(path):
    return jsonl(path) if path.is_file() else []


def trajectories(rows, names, milestones, date_stamp, receipt):
    dates = defaultdict(list)
    markers = defaultdict(list)
    for cid, item in milestones:
        markers[cid].append(item)
    for row in rows:
        cid = row["concept_id"]
        dates[cid].append({"month":row["month"],"paper_count_m":row.get("paper_count_m")})
    return {"schema_version":1,"as_of":date_stamp,"time_basis":"visible today grouped by arXiv v1 publication month",
            "coverage":receipt,
            "concepts":{cid:{"canonical_name":names[cid],"months":points,
                              "events":sorted(markers[cid],key=lambda m:(m["date"],m["stage"],m["label"]))}
                        for cid,points in sorted(dates.items()) if cid in names}}


def compact_coverage(raw, papers, enriched, infra):
    # Do not copy arbitrary request URLs, provider credentials, or response payloads.
    keys = ("completed_queries", "pending_queries", "requests", "status", "since", "until",
            "split_queries", "papers_in_window", "total_cached_papers", "phrase_batches")
    fields = {k: raw[k] for k in keys if k in raw and isinstance(raw[k],(str,int,bool))}
    dates = sorted(r["published_v1_date"] for r in papers if isinstance(r.get("published_v1_date"),str))
    fields.update(arxiv_papers=len(papers), openalex_matches=len({r["arxiv_id"] for r in enriched}),
                  infra_releases=len({(r["repo"],r["release_id"]) for r in infra}),
                  oldest_v1=dates[0] if dates else None, latest_v1=dates[-1] if dates else None)
    return fields


def build(root, *, cold, since, as_of):
    tax = load_taxonomy(root / "data/taxonomy/seed_taxonomy.yaml")
    papers = read_optional(cold / "arxiv.jsonl")
    enriched = read_optional(cold / "openalex.jsonl")
    infra = read_optional(cold / "infra_releases.jsonl")
    manifest_path = cold / "arxiv.receipt.json"
    raw = read(manifest_path) if manifest_path.is_file() else {}
    coverage = compact_coverage(raw, papers, enriched, infra)
    atlas = build_atlas(root)
    echoes, outcomes, markers = core_events(root,atlas,as_of)
    other, signals = infra_events(root,infra,as_of)
    coverage["core_snapshot"] = atlas["metadata"]["as_of"]
    coverage["framework_inventory_complete"] = False
    names = {r["concept_id"]:r["canonical_name"] for r in tax["concepts"]}
    frontier_path = root / INSTITUTION_PATH
    flagship = [row for row in load_institutions(frontier_path) if row.tier == FLAGSHIP]
    frontier_ids = {i for row in flagship for i in row.openalex_ids}
    flagship_slugs = {row.institution_id for row in flagship}
    registry_hash = sha256(frontier_path.read_bytes()).hexdigest()
    identity = sha256(json_text({
        "seed": sha256((root/"data/taxonomy/seed_taxonomy.yaml").read_bytes()).hexdigest(),
        "frontier": registry_hash,
        "feature_contract": "crossing-v3-affiliation-registry",
    }).encode()).hexdigest()
    pit = aggregate_features(tax,papers,enriched,echoes,frontier_ids,as_of=as_of,since=since,mode="pit",flagship_slugs=flagship_slugs,
                             institution_registry_sha256=registry_hash)
    descriptive = aggregate_features(tax,papers,enriched,echoes,frontier_ids,as_of=as_of,since=since,mode="descriptive",flagship_slugs=flagship_slugs,
                             institution_registry_sha256=registry_hash)
    date_stamp = as_of[:10]
    for r in descriptive:
        for paper in (r.get("representative_papers") or [])[:1]:
            if not (url := https(paper.get("url"))) or not paper.get("published_v1_date"):
                continue
            if not any(cid == r["concept_id"] and m["stage"] == "academic" for cid,m in markers):
                markers.append((r["concept_id"], {"stage":"academic","date":paper["published_v1_date"],
                                "label":paper.get("title") or "Sampled paper","date_basis":"arXiv v1 publication",
                                "source_url":url,"evidence_ids":[]}))
    targets = {}
    for h in (6,12):
        w = build_watchlist(pit,[*outcomes,*other],as_of=date_stamp,horizon_months=h)
        for x in w["targets"].values():
            for row in x["candidates"]:
                row["canonical_name"] = names.get(row["concept_id"],row["concept_id"])
        targets[str(h)] = w["targets"]
    watch = {"schema_version":1,"as_of":date_stamp,"observed_at":as_of,
             "horizon_months":6,"targets":targets["6"],"horizons":{h:{"targets":v} for h,v in targets.items()},
             "coverage":coverage,"status":"sampled_ranking" if papers else "no_ingest",
             "interpretation":"Relative watch priority from sampled public papers; not a probability or confirmed adoption."}
    trajectory = trajectories(descriptive,names,[*markers,*signals],date_stamp,coverage)
    cohort = [{**row,"as_of":date_stamp,"inputs_observed_at":row.get("inputs_observed_at") or as_of}
              for row in pit if row["month"] == date_stamp[:7]]
    capture = make_snapshot(as_of=date_stamp,captured_at=as_of,
                            taxonomy_sha256=identity,
                            features=cohort,events=[*outcomes,*other],
                            coverage={target:{"complete":False,"scope_id":"sampled-ledger","since":date_stamp}
                                      for target in ("lab_to_flagship","lab_to_infra")})
    watch["capture_sha256"] = capture["sha256"]
    scope = "Bounded arXiv sample" if coverage.get("status") != "complete" else "Completed configured arXiv queries"
    watch["source_scope"] = (f"{scope}: {coverage['arxiv_papers']:,} papers; "
                             f"{coverage['openalex_matches']:,} OpenAlex matches. "
                             "These are observed counts, not coverage of all research.")
    return watch,trajectory,capture


def source_inventory(cold):
    """Fingerprint the exact current raw observation rows without publishing them."""
    result = {}
    for name,key in (("arxiv","arxiv_id"),("openalex","arxiv_id"),("infra_releases","release_id")):
        records = [{"id":str(r.get(key,"")),"observed_at":r.get("observed_at"),
                    "sha256":sha256(json_text(r).encode()).hexdigest()}
                   for r in read_optional(cold / f"{name}.jsonl")]
        result[name] = sorted(records,key=lambda r:(r["id"],r["observed_at"] or "",r["sha256"]))
    return json_text(result).encode()


def cold_parquet(cold):
    """Local, queryable observations with source identities and complete raw row payloads."""
    import polars as pl

    for name, key in (("arxiv", "arxiv_id"), ("openalex", "arxiv_id"), ("infra_releases", "release_id")):
        rows = read_optional(cold / f"{name}.jsonl")
        if not rows:
            continue
        data = pl.DataFrame(
            {"source_id":[str(r.get(key,"")) for r in rows],
             "observed_at":[str(r.get("observed_at","")) for r in rows],
             "payload_json":[json_text(r).strip() for r in rows]},
            schema={"source_id":pl.String,"observed_at":pl.String,"payload_json":pl.String},
        )
        with NamedTemporaryFile(dir=cold, prefix="signal-table-", delete=False) as f:
            temporary = Path(f.name)
        try:
            data.write_parquet(temporary, compression="zstd")
            temporary.replace(cold / f"{name}.parquet")
        finally:
            temporary.unlink(missing_ok=True)


def output(root, cold, *, since, as_of, emit, fixture=False):
    if ordinal(since) > ordinal(as_of) or utc(as_of) > datetime.now(timezone.utc):
        raise ValueError("An invalid or future collection window was specified")
    watch, trajectory, capture = build(root,cold=cold,since=since,as_of=as_of)
    receipt = source_inventory(cold)
    watch["source_inventory_sha256"] = sha256(receipt).hexdigest()
    content = [json_text(x).encode() for x in (watch,trajectory)]
    if sum(map(len,content)) > MAX_HOT:
        raise ValueError("Signal asset publication exceeds 2 MB")
    print(json.dumps(watch["coverage"],sort_keys=True))
    if not emit:
        return
    if not fixture and (utc(as_of).date()!=datetime.now(timezone.utc).date() or not watch["coverage"]["arxiv_papers"]):
        raise ValueError("Publication requires a nonempty contemporaneous corpus")
    day=as_of[:10]
    frozen = root / "data/snapshots" / f"crossing_{day}.json"
    snap = json_text({"as_of":as_of, "coverage":watch["coverage"],
                      "taxonomy_sha256":capture["payload"]["taxonomy_sha256"],"capture_sha256":capture["sha256"],
                      "source_inventory_sha256":watch["source_inventory_sha256"],
                      "files":{name:sha256(data).hexdigest() for name,data in zip(FILES,content)},
                      "targets":watch["targets"]}).encode()
    if frozen.is_file() and frozen.read_bytes() != snap:
        raise ValueError("Crossing snapshot is immutable for its UTC day")
    cold_parquet(cold)
    for name,data in zip(FILES,content):
        for dest in (HOT,WEB):
            install(root,dest/name,data)
    install(root,frozen.relative_to(root),snap)
    index = json_text(capture).encode()
    install(cold,Path("captures")/day/"bundle.json",index)
    install(cold,Path("captures")/day/"sources.json",receipt)


def verify_hot(root=ROOT):
    paths=[root/HOT/n for n in FILES]
    if not any(x.exists() for x in paths):
        if any((root/WEB/n).exists() for n in FILES):
            raise ValueError("Unsealed site-only signal assets")
        return
    digest={}
    total=0
    for name,p in zip(FILES,paths):
        raw=p.read_bytes()
        total += len(raw)
        if raw!=(root/WEB/name).read_bytes():
            raise ValueError("Repository and site signal assets diverge")
        digest[name]=sha256(raw).hexdigest()
    if total>MAX_HOT:
        raise ValueError("Signal assets oversized")
    w=read(paths[0])
    snap=read(root/"data/snapshots"/f"crossing_{w['as_of']}.json")
    if snap["files"]!=digest:
        raise ValueError("Signals unsealed")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root",type=Path,default=ROOT)
    p.add_argument("--cold",type=Path)
    p.add_argument("--since",default=(datetime.now(timezone.utc).date()-timedelta(days=1095)).isoformat())
    p.add_argument("--as-of",default=None)
    p.add_argument("--emit",action="store_true")
    p.add_argument("--check",action="store_true")
    a=p.parse_args()
    if a.check:
        verify_hot(a.root)
        print("Signal assets verified.")
        return
    stamp = a.as_of or datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")
    if len(stamp)==10:
        stamp=utc(stamp).isoformat()
    cold = (a.cold or a.root/COLD).resolve()
    if not cold.is_relative_to((a.root/COLD).resolve()):
        p.error("Raw data must stay under .cache/signal_layer")
    output(a.root,cold,since=a.since,as_of=stamp,emit=a.emit)


if __name__=="__main__":
    main()
