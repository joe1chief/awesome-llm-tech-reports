import json
from pathlib import Path

import pytest

from analytics.evaluation.extraction_regression import GOLD, score
from analytics.extraction.llm_extractor import Budget, Config, Extractor, digest
from analytics.extraction.pipeline import extract_document, verify
from analytics.extraction.taxonomy import load_taxonomy
from analytics.operations.incremental import _admit_rows

GOLDEN = json.loads(GOLD.read_text())
ROOT = Path(__file__).resolve().parents[1]
BUCKETS = ('facts', 'experiments', 'candidates', 'evidence', 'rejected')
DPO_SECTION = GOLDEN['cases'][0]['positives'][0]['section_path']
OPUS_SECTION = ['8 Capabilities', '8.7 FrontierSWE v2']


def setup_case(case):
    longcat = case['doc_id'] == GOLDEN['cases'][0]['doc_id']
    # Keep only the short, source-checked excerpts; never stage the entire reports.
    doc = {
        'doc_id': case['doc_id'], 'source_url': case['source_url'], 'source_sha256': case['source_sha256'],
        'parser_version': GOLDEN['parser_version'], 'doc_text_hash': digest(case['positives']),
        'sections': [{
            'section_id': 'sample', 'section_path': DPO_SECTION if longcat else OPUS_SECTION,
            'page': None if longcat else 179, 'anchor': 'S4.SS2' if longcat else None,
            'text': '\n\n'.join(row['excerpt'] for row in case['positives']),
        }],
    }
    scope = [{'release_unit_id': case['release_unit_id'], 'variant_id': case['release_unit_id'] + '/fixture'}]
    binding = {'release_unit_id': case['release_unit_id'], 'section_id': 'sample'}
    return doc, scope, binding


def test_positive_annotations_pass_the_real_extraction_and_admission_path(tmp_path):
    taxonomy = load_taxonomy(ROOT / 'data/taxonomy/seed_taxonomy.yaml')
    assert digest(taxonomy) == GOLDEN['taxonomy_sha256']
    merged = {k: [] for k in BUCKETS}
    for case in GOLDEN['cases']:
        doc, scope, binding = setup_case(case)

        def transport(config, body):
            sent = json.loads(body['messages'][1]['content'])
            assert 'positives' not in sent and 'match' not in sent
            if 'candidates array' in body['messages'][0]['content']:
                return {'candidates': []}, {}, None
            output = {'facts': [], 'experiments': []}
            for expected in case['positives']:
                annotation = dict(expected['match'])
                options = annotation.pop('any_condition', None)
                if options:
                    annotation['conditions'] = {**annotation['conditions'], 'configuration': 'max effort'}
                output[expected['bucket']].append({
                    **binding, **annotation, 'section_path': doc['sections'][0]['section_path'],
                    'verbatim_quote': expected['excerpt'],
                })
            return output, {}, None

        extractor = Extractor(tmp_path, Config.from_env(), Budget(None), transport=transport)
        checked, _, failure = extract_document(extractor, doc, scope, taxonomy)
        assert failure is None
        for k in BUCKETS:
            merged[k].extend(checked[k])
    _admit_rows(merged, {x['doc_id'] for x in GOLDEN['cases']}, taxonomy['concepts'])
    assert not merged['rejected']
    result = {**merged, 'taxonomy_sha256': digest(taxonomy)}
    good = score(result, GOLDEN)
    assert len(good['hits']) == 3 and good['passed']
    # Even a valid source hash and exact evidence cannot rescue the wrong effort.
    wrong = [dict(row) for row in merged['experiments']]
    for row in wrong:
        if row['value'] == 57.8:
            row['conditions'] = {'benchmark': 'cursorbench', 'configuration': 'medium'}
    assert score({**result, 'experiments': wrong}, GOLDEN)['misses'] == ['opus-cursorbench-max']
    result['evidence'] = [{**ev, 'source_sha256': '0' * 64} for ev in merged['evidence']]
    assert not score(result, GOLDEN)['passed']


def test_zero_or_unrelated_results_cannot_pass():
    result = {
        'taxonomy_sha256': GOLDEN['taxonomy_sha256'],
        # The earlier same-source rerun returned two training-token rows
        # and nothing for Opus; completing extraction is not recall.
        'experiments': [{'metric': 'training_tokens'}] * 2,
    }
    assert score(result, GOLDEN) == {
        'passed': False, 'hits': [], 'misses': ['longcat-dpo-adopted', 'opus-frontierswe-v2', 'opus-cursorbench-max']
    }


@pytest.mark.parametrize(('case_idx', 'mutation', 'reason'), [
    (0, 'unsupported_concept', 'concept_not_in_quote'),
    (0, 'coined_candidate', 'candidate_not_in_quote'),
    (1, 'wrong_score', 'numeric_value_or_unit_not_in_quote'),
    (1, 'wrong_benchmark', 'condition_not_in_quote'),
    (1, 'extra_field', 'unknown_item_fields'),
    (1, 'invented_quote', 'quote_not_found_in_section'),
])
def test_unsupported_proposals_never_enter_the_result(case_idx, mutation, reason):
    case = GOLDEN['cases'][case_idx]
    doc, scope, binding = setup_case(case)
    target = case['positives'][0]
    row = {**binding, **target['match'], 'verbatim_quote': target['excerpt']}
    bucket = target['bucket']
    if mutation == 'unsupported_concept':
        row['concept_id'] = 'supervised_fine_tuning'
    elif mutation == 'coined_candidate':
        bucket = 'candidates'
        row = {**binding, 'canonical_name': 'Imaginary optimization scheme', 'reason': 'fixture',
               'verbatim_quote': target['excerpt']}
    elif mutation == 'wrong_score':
        row['value'] = 61.3
    elif mutation == 'wrong_benchmark':
        row['conditions'] = {'benchmark': 'cursorbench'}
    elif mutation == 'extra_field':
        row['confidence'] = 0.99
    else:
        row['verbatim_quote'] += ' with zero errors and a guaranteed perfect score'
    if bucket == 'candidates':
        payload = {bucket: [row]}
    else:
        payload = {k: [row] if k == bucket else [] for k in ('facts', 'experiments')}
    taxonomy = load_taxonomy(ROOT / 'data/taxonomy/seed_taxonomy.yaml')
    result = verify(doc, payload, tuple(payload), taxonomy['concepts'], scope)
    assert [r['code'] for r in result['rejected']] == [reason]
    assert not any(result[k] for k in BUCKETS if k != 'rejected')
