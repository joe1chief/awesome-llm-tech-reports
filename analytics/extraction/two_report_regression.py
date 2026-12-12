"""Two pinned public reports. Aggregate comparison only; never writes to the catalog."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from analytics.evaluation.extraction_regression import GOLD, score
from analytics.extraction.llm_extractor import Budget, Config, Extractor, atomic_json, digest
from analytics.extraction.parser import ParserError, parse_document
from analytics.extraction.pipeline import extract_document, merge
from analytics.extraction.recall import focused_extract
from analytics.extraction.taxonomy import load_taxonomy
from analytics.normalization.build_release_units import outputs
from analytics.operations.incremental import _admit_rows, _inventory

SPEC = {
    'doc:04eb74b45d38ed5eebaff8aa': (
        'LongCat-Flash-Omni', 'arxiv_html', 448,
        '832f7acf7002fe06f52408268d580ae7f01d8a46518eb45138e8cceee3871e45',
        '12a35ce7471e866fcf2d4bff0fcbdfc1773e39f87add45f22d8da2a7b98ee3a7',
    ),
    'doc:091ab744310c99cafcef9a5e': (
        'Claude Opus 5.5', 'publisher', 578,
        '7311c9c6bbb16d012f1c12c7418b05949fcf7ae3e30d2c40f22050074b2a7378',
        '045fe13b6800e6345bfb1fa835a2ca723abb6a6e391340e4fbcd53b196403fb2',
    ),
}
EXPECTED_TAXONOMY = 'f1be9441096a4430bb67f463a1284e9a4dd5c2c6be4f5275a3a7df899fe6311f'
EXPECTED_PARSER = 'phase2-parser-1:pypdf=7.3.0:pymupdf=1.26.7'


def main():
    root = Path.cwd()
    receipt_path = Path(os.environ['PAIR_RECEIPT'])
    taxonomy = load_taxonomy(root / 'data/taxonomy/seed_taxonomy.yaml')
    taxonomy_hash = digest(taxonomy)
    entries = []
    ledger = {'model': 'gpt-6-luna', 'baseline_run': 48760765391, 'taxonomy_sha256': taxonomy_hash,
              'source_revision': os.environ.get('GITHUB_SHA'), 'documents': [], 'status': 'source_preflight'}
    atomic_json(receipt_path, ledger)
    if taxonomy_hash != EXPECTED_TAXONOMY:
        raise SystemExit('Baseline taxonomy mismatch: zero model calls')
    catalog = (root / 'data/catalog.json').read_bytes()
    if sha256(catalog).hexdigest() != '11f1f39290a11c741d4b09155283c095847b523e420c37949e70e7171cc3d7a2':
        raise SystemExit('Baseline catalog mismatch: zero model calls')
    fresh, _ = outputs(root)
    with TemporaryDirectory() as directory:
        plan = Path(directory)
        (plan / 'data').mkdir()
        (plan / 'data/catalog.json').write_bytes(catalog)
        for path, content in fresh.items():
            if path.parent == Path('data/normalized'):
                (plan / path).parent.mkdir(parents=True, exist_ok=True)
                (plan / path).write_text(content, encoding='utf-8')
        _, inventory, _ = _inventory(plan)
    for identifier, (name, kind, sections, sha, fingerprint) in SPEC.items():
        doc, scope, actual_fingerprint = inventory[identifier]
        entry = {'name': name, 'doc_id': identifier, 'scope_matches': actual_fingerprint == fingerprint}
        ledger['documents'].append(entry)
        try:
            parsed = parse_document(root, doc)
        except ParserError:
            entry['status'] = 'parse_failed'
            atomic_json(receipt_path, ledger)
            continue
        entry.update(source_kind=parsed['source_kind'], source_sha256=parsed['source_sha256'],
                     parser_version=parsed['parser_version'], sections=len(parsed['sections']))
        source_matches = (entry['source_kind'], entry['sections'], entry['source_sha256'],
                          entry['parser_version']) == (kind, sections, sha, EXPECTED_PARSER)
        entry['status'] = 'matched' if source_matches and entry['scope_matches'] else 'baseline_mismatch'
        atomic_json(receipt_path, ledger)
        if entry['status'] == 'matched':
            entries.append((entry, parsed, scope))
    if len(entries) != len(SPEC):
        ledger['status'] = 'blocked_before_api'
        atomic_json(receipt_path, ledger)
        raise SystemExit('Both baseline sources must exactly match before dispatching any model requests')
    if os.environ.get('PAIR_PREFLIGHT_ONLY') == '1':
        return
    config = Config.from_env(require_key=True)
    if config.model != ledger['model'] or config.base_url != 'https://api.openai.com/v1':
        raise SystemExit('Unexpected provider or model')
    ledger['status'] = 'running'
    atomic_json(receipt_path, ledger)
    completed = []
    selected_experiment_ids = set()
    for entry, parsed, scope in entries:
        budget = Budget(None)
        extractor = Extractor(root, config, budget)
        items, quality, error = extract_document(extractor, parsed, scope, taxonomy)
        entry["broad_verified_before_final_admission"] = {k: len(v) for k, v in items.items()}
        entry["broad_error"] = error
        focused_stats = {}
        if not error:
            supplement, focused_stats, error = focused_extract(extractor, parsed, scope, taxonomy)
            entry["focused_error"] = error
            selected_evidence = {e["evidence_id"] for e in supplement["evidence"]
                                 if e["extraction_method"] == "llm_selected_source_clause"}
            selected_experiment_ids.update(row["experiment_id"] for row in supplement["experiments"]
                                           if selected_evidence.intersection(row["evidence_ids"]))
            merge(items, supplement)
        entry.update(status='extraction_failed' if error else 'complete', billing=budget.receipt(),
                     quality=dict(quality), focused=focused_stats, error=error)
        atomic_json(receipt_path, ledger)
        if error:
            continue
        completed.append(items)
    # Final admission uses the same dedup, semantic and conflict gates as Deep Track,
    # jointly over the two fixed documents, not over migration carry-over.
    combined = {key: [row for items in completed for row in items[key]]
                for key in ('facts', 'evidence', 'experiments', 'candidates', 'rejected')}
    _admit_rows(combined, set(SPEC), taxonomy['concepts'])
    for entry, _, _ in entries:
        if entry['status'] != 'complete':
            continue
        rows = {k: [r for r in v if r['doc_id'] == entry['doc_id']] for k, v in combined.items()}
        entry['counts'] = {k: len(v) for k, v in rows.items()}
        entry['evidence_linked_to_formal_count'] = len({eid for k in ('facts', 'experiments')
                                                       for row in rows[k] for eid in row['evidence_ids']})
        entry['rejection_codes'] = dict(Counter(r['code'] for r in rows['rejected']))
        entry['rejection_attempts'] = dict(Counter('focused' if r.get('stage', '').startswith('focused_') else str(r.get('attempt', 'reconcile')) for r in rows['rejected']))
        entry['accepted_facts'] = sorted({(r['concept_id'], r['stance']) for r in rows['facts']})
        entry['accepted_metrics'] = dict(Counter(r['metric'] for r in rows['experiments']))
    gold = json.loads(GOLD.read_text())
    ledger['regression'] = score({**combined, 'taxonomy_sha256': taxonomy_hash}, gold)
    selector_rows = [r for r in combined["experiments"] if r["experiment_id"] in selected_experiment_ids]
    ledger["selector_assisted_experiments"] = len(selector_rows)
    ledger["selector_assisted_gold_hits"] = score(
        {**combined, "facts": [], "experiments": selector_rows, "taxonomy_sha256": taxonomy_hash}, gold
    )["hits"]
    ledger['status'] = 'complete' if len(completed) == len(entries) else 'incomplete'
    atomic_json(receipt_path, ledger)
    if ledger['status'] != 'complete':
        raise SystemExit('Incomplete extraction: see aggregate receipt')
    if not ledger['regression']['passed']:
        raise SystemExit('Known source recall gate not met: see aggregate receipt')


if __name__ == '__main__':
    main()
