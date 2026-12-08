"""Unified, additive research contract. SQL counts; verified evaluation artifact.

Review totals include only app reviews and Trustpilot. Annotation links, source
documents, conversations and financial cells never become additional reviews.
"""
import contextlib
import json
import sqlite3

from . import queries, source_research as sources, reference_evaluation

NAMES = {'app_reviews': 'App reviews', 'google_play': 'Google Play', 'apple_app_store': 'Apple App Store',
         'trustpilot': 'Trustpilot', 'reddit': 'Reddit', 'benchmark': 'Competitor benchmarks',
         'pricing': 'Pricing annotations', 'ir_metrics': 'Investor metrics', 'ir_cohorts': 'Investor cohort cells',
         'ir_categories': 'Investor category records', 'ir_documents': 'Investor documents'}
TYPES = {'app_reviews': 'customer_review', 'google_play': 'customer_review', 'apple_app_store': 'customer_review',
         'trustpilot': 'customer_review', 'reddit': 'conversation', 'benchmark': 'benchmark', 'pricing': 'linked_annotation',
         'ir_metrics': 'issuer_metric', 'ir_cohorts': 'cohort_cell', 'ir_categories': 'category_record', 'ir_documents': 'source_document'}


def evaluation():
    try:
        return {'available': True, **reference_evaluation.load()}
    except FileNotFoundError:
        return {'available': False, 'limitation': 'No verified classification evaluation artifact is available in this build.'}


def catalog(db_path=None):
    frames = []
    with contextlib.closing(queries._connect(db_path)) as c:
        for frame in ('app_reviews', 'google_play', 'apple_app_store'):
            where = '1' if frame == 'app_reviews' else 'source = ?'
            params = [] if frame == 'app_reviews' else [frame]
            n, classified, lo, hi, known, released = c.execute(
                f"SELECT COUNT(*),COUNT(classification_status),MIN(review_date),MAX(review_date),COUNT(NULLIF(review_date,'')),SUM(CASE WHEN NULLIF(review_text,'') IS NOT NULL THEN 1 ELSE 0 END) FROM reviews WHERE {where}", params).fetchone()
            frames.append({'id': frame, 'display_name': NAMES[frame], 'evidence_type': TYPES[frame], 'available': True,
                'record_count': n, 'classification': {'classified': classified, 'total': n, 'method': 'Existing provisional app-review classifications'},
                'analytical_fields': sorted(queries.ALLOWED_FILTERS), 'date_coverage': {'from': lo, 'to': hi, 'known': known, 'unknown': n-known},
                'evidence_availability': {'released_statements': released or 0, 'policy': 'privacy_screened_statements'},
                'dataset_version': queries.dataset_version(db_path), 'limitations': ['Records, not unique customers; classifications provisional; no verified booking outcomes.'],
                'selection': {'filters': {} if frame == 'app_reviews' else {'source': frame}}})
        app_total = c.execute('SELECT COUNT(*) FROM reviews').fetchone()[0]
        if sources.available():
            c.execute('ATTACH DATABASE ? AS supplementary', (f'file:{sources.database()}?mode=ro',))
            customer_total = c.execute('SELECT (SELECT COUNT(*) FROM reviews)+(SELECT COUNT(*) FROM supplementary.trustpilot_reviews)').fetchone()[0]
        else:
            customer_total = app_total
    values = sources.filter_values()
    if sources.available():
        with contextlib.closing(queries._connect(sources.database())) as c:
            for frame in sources.FRAMES:
                if frame not in values:
                    frames.append({'id': frame, 'display_name': NAMES[frame], 'evidence_type': TYPES[frame], 'available': False,
                                   'record_count': None, 'limitations': ['This supplementary frame is unavailable in this build.']})
                    continue
                facts = sources.count(frame)
                table, _, _, date = sources.relation(frame, c)
                lo, hi = c.execute(f'SELECT MIN(NULLIF("{date}",\'\')),MAX(NULLIF("{date}",\'\')) FROM {table}').fetchone()
                classified = c.execute('SELECT COUNT(*) FROM semantic_labels WHERE frame=? AND version=?', (frame, 'uc-supplementary-semantic-v1')).fetchone()[0] if sources.semantic_fields(frame) else None
                frames.append({'id': frame, 'display_name': NAMES[frame], 'evidence_type': TYPES[frame], 'available': True,
                    'record_count': facts['denominator'], 'classification': {'classified': classified, 'total': facts['denominator'],
                        'method': 'Supplementary provisional semantic layer' if classified is not None else 'Supplied structured evidence; not semantic review classifications'},
                    'analytical_fields': sorted(set(values[frame]) | ({'title','observed'} if frame=='benchmark' else {'value','metric_definition'} if frame in ('ir_metrics','ir_cohorts','ir_categories') else set())), 'date_coverage': {'from': lo, 'to': hi, 'known': facts['known_date_or_period'], 'unknown': facts['unknown_date_or_period']},
                    'evidence_availability': {'policy': 'derived_only_no_customer_text', 'source_references': True},
                    'dataset_version': facts['snapshot_version'], 'limitations': [facts['limitations']], 'selection': {'evidence_frame': frame},
                    'provenance': facts['sql_provenance']})
    else:
        frames.extend({'id': f, 'display_name': NAMES[f], 'evidence_type': TYPES[f], 'available': False, 'record_count': None,
                       'limitations': ['Supplementary database unavailable; app reviews are not a substitute.']} for f in sources.FRAMES)
    return {'format': 'uc-research-catalog-v1', 'customer_review_records': customer_total, 'app_review_records': app_total,
            'review_total_definition': 'App-store review records plus Trustpilot review records only; pricing annotations are links, not additional reviews.',
            'frames': frames, 'classification_evaluation': evaluation(),
            'limitations': ['Source denominators remain separate. Complaint reviews, demand conversations, benchmarks and issuer disclosures are not interchangeable populations.',
                            'Independent human accuracy and actual 90-day repeat-booking outcomes remain unavailable.']}
