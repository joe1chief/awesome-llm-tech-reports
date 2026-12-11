"""Check annotated extraction recall against admitted, source-bound results.

Annotations are evaluator-only. Never send this file, expected labels, or
negative probes as prompts in the measured recall run.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import unicodedata


GOLD = Path(__file__).resolve().parents[2] / 'data/eval/extraction_regression_v1.json'


def normalize(text):
    return ' '.join(unicodedata.normalize('NFKC', text).replace('\u200b', '').replace('\u00ad', '').split()).casefold()


def _same_measurement(actual, expected):
    if not isinstance(actual, dict):
        return False
    for key, value in expected.items():
        if key == 'conditions':
            for cond, label in value.items():
                observed = actual.get('conditions', {}).get(cond, '')
                if cond == 'benchmark':
                    # CursorBench and CursorBench 4.0 name the same benchmark
                    # in this pinned system-card section alone.
                    if not re.fullmatch(re.escape(label) + (r'(?: 4\.0)?' if label == 'cursorbench' else ''), observed):
                        return False
                elif observed != label:
                    return False
        elif key == 'any_condition':
            if not any(actual.get('conditions', {}).get(k) in allowed for k, allowed in value.items()):
                return False
        elif actual.get(key) != value:
            return False
    return True


def _source_literal(gold, evidence):
    if gold.get('page') is not None and str(evidence.get('page_or_anchor')) != str(gold['page']):
        return False
    if gold.get('section_path') and evidence.get('section_path') != gold['section_path']:
        return False
    quote = evidence.get('verbatim_quote', '')
    return bool(quote and normalize(gold['excerpt']) in normalize(quote))


def score(results, gold):
    """Fail on any missing required fact; empty proposals cannot pass.

    Input is a sealed or isolated extraction *after* the real admission gate,
    represented as facts/evidence/experiments plus its taxonomy identity.
    """
    if results.get('taxonomy_sha256') != gold['taxonomy_sha256']:
        raise ValueError('regression taxonomy mismatch')
    hits, misses = [], []
    by_evidence = {ev['evidence_id']: ev for ev in results.get('evidence', [])}
    for case in gold['cases']:
        for target in case['positives']:
            matched = any(
                row.get('release_unit_id') == case['release_unit_id']
                and row.get('doc_id') == case['doc_id']
                and _same_measurement(row, target['match'])
                and any(
                    ev.get('doc_id') == case['doc_id']
                    and ev.get('source_sha256') == case['source_sha256']
                    and ev.get('parser_version') == gold['parser_version']
                    and ev.get('verified_in_source') is True
                    and _source_literal(target, ev)
                    for ref in row.get('evidence_ids', [])
                    if (ev := by_evidence.get(ref)) is not None
                )
                for row in results.get(target['bucket'], [])
            )
            (hits if matched else misses).append(target['id'])
    # A regression set without positive annotations must never pass.
    return {'passed': bool(hits) and not misses, 'hits': hits, 'misses': misses}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('results', type=Path, help='isolated extraction directory with manifest.json and JSONL results')
    args = parser.parse_args()
    manifest = json.loads((args.results / 'manifest.json').read_text())
    result = {'taxonomy_sha256': manifest['taxonomy_sha256']}
    for key in ('facts', 'experiments', 'evidence'):
        path = args.results / (key + '.jsonl')
        data = path.read_bytes()
        expected = manifest.get('output_sha256', {}).get(f'data/extracted/{path.name}')
        if expected != sha256(data).hexdigest():
            raise ValueError(f'regression result digest mismatch: {path.name}')
        result[key] = [json.loads(line) for line in data.splitlines() if line.strip()]
    report = score(result, json.loads(GOLD.read_text()))
    print(json.dumps(report))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
