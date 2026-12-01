"""Prepare ONLY clearly-labelled synthetic fixtures for an isolated local demo.

This is a test classification simulator, NOT the production classifier. Production
classification is manual. Never use these records as research evidence.
"""
import copy
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.discovery_pipeline import Pipeline, PACK, VERSION, CODEBOOK, now, write


def fixture_rows():
    return [
        {'source': 'google_play', 'source_id': 'synthetic-phase6-play', 'text': 'SYNTHETIC TEST DATA: a single bathroom cleaning option is missing. Pipeline canary alpha.', 'rating': 1,
         'source_updated_at': '2026-12-01T00:00:00+00:00', 'synthetic': True},
        {'source': 'apple_app_store', 'source_id': 'synthetic-phase6-apple', 'text': 'SYNTHETIC TEST DATA: bathroom cleaning was cancelled. Pipeline canary beta.', 'rating': 2,
         'source_updated_at': '2026-12-01T00:00:00+00:00', 'synthetic': True},
    ]


def classified_payload(batch):
    # A schema-complete template is used solely to create deterministic TEST fixtures.
    with Path(os.environ.get('UC_DEMO_TEMPLATE', PACK / 'classified_reviews.jsonl')).open() as f: template = json.loads(next(f))
    records = []
    for i, original in enumerate(batch['records']):
        rec = copy.deepcopy(template)
        for key, value in list(rec.items()):
            if isinstance(value, list): rec[key] = []
        rec.update({k: original[k] for k in ('review_id', 'source', 'source_review_id', 'review_text', 'review_date', 'rating',
            'app_version', 'source_url', 'language', 'content_hash', 'collected_at')})
        rec.update(review_index=2000+i, analysis_status='classified', source_analysis_status='synthetic_test_fixture',
            dataset_version=batch['base_version'], classification_version=CODEBOOK['codebook_version'],
            classification_method='chatgpt_semantic', classification_status='provisional',
            classification_reason='SYNTHETIC TEST FIXTURE ONLY; simulated manual handoff, no model or human label validation.',
            classification_uncertainty=template['classification_uncertainty'], human_reviewed=False, requires_human_review=True,
            pilot_sample=False, primary_barrier='service_suitability', primary_customer_problem='service_suitability',
            service_category='cleaning', service_subcategory='bathroom_cleaning', service_scope='core_service',
            service_categories=['cleaning'], service_subcategories=['bathroom_cleaning'], research_tags=['single_bathroom_gap'],
            evidence_excerpt=original['review_text'], evidence=[{'field':'research_tag','label':'single_bathroom_gap',
                'excerpt':original['review_text'],'method':'chatgpt_adjudicated'}])
        for key in ('customer_segment','qualifying_90_day_repeat','actual_repeat_evidence','repeat_intention'):
            rec[key] = 'unknown'
        records.append(rec)
    return {'schema_version': VERSION, 'batch_id': batch['batch_id'], 'codebook_version': CODEBOOK['codebook_version'],
        'provenance': {'method':'manual_chatgpt_assisted','classified_at':now(),'human_validated':False,
                       'test_fixture':True,'note':'Simulated manual classification; no live AI call and no human validation.'},
        'records':records}


def prepare_handoff(pipe, batch_id):
    if not pipe.demo: raise ValueError('Fixtures require an isolated demo')
    pipe.approve_privacy(batch_id, 'synthetic-fixture-review', 'SYNTHETIC fixture attestation only; never an approval for customer text.')
    filename = batch_id + '.classified.json'
    write(pipe.root / 'inbox' / filename, classified_payload(pipe.batch(batch_id)))
    return filename


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(); p.add_argument('--root', type=Path, required=True); p.add_argument('--batch-id')
    a = p.parse_args(); pipe = Pipeline(a.root, demo=True)
    if a.batch_id:
        print(json.dumps({'test_data':True,'classified_fixture':prepare_handoff(pipe,a.batch_id)}))
    else:
        rows=fixture_rows(); write(pipe.root / 'demo_collection.json', {'test_data':True,'records':rows+[rows[0]]})
        print('Isolated synthetic collection fixture prepared; no publication performed.')
