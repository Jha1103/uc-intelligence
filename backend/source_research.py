"""Source-aware read-only research adapter for local and sanitized release data.

No cross-frame pooled rates. Filters are equality-only and strictly allowlisted.
Raw source text and identity mappings are deliberately absent from results.
"""
import json
import os
import sqlite3
from pathlib import Path

from .queries import InvalidFilterError, _connect

DEFAULT_DB = Path(__file__).resolve().parents[1] / 'data/research_integration/multisource_20261208/integrated.sqlite'


def database():
    # Hosted processes must NEVER fall back to a private workspace database.
    from .public_release import enabled
    if enabled():
        return Path(os.environ.get('UC_SUPPLEMENT_DB', Path(os.environ.get('UC_RELEASE_ROOT', 'release')) / 'supplement.sqlite'))
    return Path(os.environ.get('UC_SUPPLEMENT_DB', DEFAULT_DB))
FRAMES = {
    'trustpilot': ('trustpilot_reviews', 'evidence_id', ('source_country_label', 'category_provisional', 'price_change_label_original', 'provider_label_original'), 'review_date'),
    'pricing': ('pricing_annotations', 'public_review_id', ('category_provisional', 'pricing_label_original', 'text_available', 'alternative_mention_label_original'), 'month_label'),
    'reddit': ('reddit_threads', 'thread_id', ('frame', 'uc_considered', 'chosen_provider', 'resolution_status', 'evidence_access'), 'post_date'),
    'benchmark': ('competitor_experiments', 'experiment_id', ('evidence_class', 'verification_status', 'source_cutoff'), 'source_cutoff'),
    'ir_metrics': ('ir_metrics', 'metric_id', ('theme', 'source_id', 'unit', 'scope', 'reporting_period'), 'reporting_period'),
    'ir_cohorts': ('ir_cohorts', 'record_id', ('source_id', 'unit', 'scope', 'reporting_period', 'year_basis'), 'reporting_period'),
    'ir_categories': ('ir_categories', 'record_id', ('source_id', 'unit', 'scope', 'reporting_period', 'year_basis'), 'reporting_period'),
    'ir_documents': ('ir_documents', 'source_id', ('document_type', 'reporting_period', 'status'), 'reporting_period'),
}


def relation(frame, connection):
    if frame not in FRAMES:
        raise InvalidFilterError('Unknown evidence frame')
    table, identity, allowed, date = FRAMES[frame]
    if frame == 'ir_documents' and not connection.execute("SELECT 1 FROM sqlite_master WHERE name='ir_documents'").fetchone():
        table = "(SELECT source_id,document_name,document_type,reporting_period,url,status,pages FROM ir_sources WHERE status='available' AND document_type IN ('shareholder_letter','earnings_call_transcript','draft_red_herring_prospectus','red_herring_prospectus'))"
    semantic = semantic_fields(frame)
    if semantic and connection.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_labels'").fetchone():
        cols = ','.join(f"json_extract(s.labels_json,'$.{field}.value') AS semantic_{field}" for field in semantic)
        table = f"(SELECT t.*,{cols} FROM {table} t LEFT JOIN semantic_labels s ON s.frame='{frame}' AND s.evidence_id=t.\"{identity}\" AND s.version='uc-supplementary-semantic-v1')"
        allowed = (*allowed, *('semantic_' + f for f in semantic))
    return table, identity, allowed, date


def predicate(filters, allowed):
    if not isinstance(filters, dict) or set(filters) - set(allowed):
        raise InvalidFilterError('Unsupported source-aware filters')
    clauses, params = [], []
    for key, value in sorted(filters.items()):
        if value is not None and not isinstance(value, (str, int, float)):
            raise InvalidFilterError('Filter values must be scalar')
        clauses.append(f'"{key}" IS ?')
        params.append(value)
    return ' AND '.join(clauses) or '1', params


def count(frame, filters=None, denominator_filters=None, db_path=None, base_ids=None):
    db_path = database() if db_path is None else db_path
    if not isinstance(frame, str) or frame not in FRAMES:
        raise InvalidFilterError('Unknown evidence frame; pooling is not supported')
    table, identity, allowed, date = FRAMES[frame]
    c = _connect(db_path)
    try:
        semantic = semantic_fields(frame)
        table, identity, allowed, date = relation(frame, c)
        scope, scope_params = predicate({} if denominator_filters is None else denominator_filters, allowed)
        if base_ids is not None:
            if not isinstance(base_ids, list) or len(base_ids) > 10000 or any(not isinstance(i, str) for i in base_ids):
                raise InvalidFilterError('Invalid source evidence IDs')
            scope += f' AND "{identity}" IN (SELECT value FROM json_each(?))'
            scope_params.append(json.dumps(base_ids))
        where, params = predicate({} if filters is None else filters, allowed)
        c.execute('PRAGMA query_only=ON')
        ids = [r[0] for r in c.execute(f'SELECT DISTINCT "{identity}" FROM {table} WHERE ({scope}) AND ({where}) ORDER BY "{identity}"', scope_params + params)]
        n, d, pct = c.execute(f'SELECT COUNT(DISTINCT CASE WHEN ({where}) THEN "{identity}" END),COUNT(DISTINCT "{identity}"),100.0*COUNT(DISTINCT CASE WHEN ({where}) THEN "{identity}" END)/NULLIF(COUNT(DISTINCT "{identity}"),0) FROM {table} WHERE {scope}', params + params + scope_params).fetchone()
        coverage = c.execute(f'SELECT COUNT(*),COUNT(NULLIF("{date}",\'\')) FROM {table} WHERE {scope}', scope_params).fetchone()
        meta = json.loads(c.execute("SELECT value FROM integration_metadata WHERE key='provenance'").fetchone()[0])
        return {'frame': frame, 'source': FRAMES[frame][0], 'snapshot_version': meta['integration_version'],
                'semantic_layer_version': 'uc-supplementary-semantic-v1' if semantic else None,
                'sql_provenance': {
                    'numerator_ids_sql': f'SELECT DISTINCT "{identity}" FROM {table} WHERE ({scope}) AND ({where}) ORDER BY "{identity}"',
                    'numerator_ids_parameters': scope_params + params,
                    'denominator_sql': f'SELECT COUNT(DISTINCT "{identity}") FROM {table} WHERE {scope}',
                    'denominator_parameters': scope_params},
                'app_snapshot_version': meta['app_snapshot_version'], 'numerator': n, 'denominator': d,
                'percentage': pct, 'evidence_ids': ids, 'filters': filters or {},
                'denominator_filters': denominator_filters or {}, 'known_date_or_period': coverage[1],
                'unknown_date_or_period': coverage[0] - coverage[1],
                'status': 'unavailable' if d == 0 else 'observed' if n else 'zero',
                'unit': 'annotations of existing reviews' if frame == 'pricing' else 'source records, not unique customers',
                'limitations': meta['limitations'].get(frame, 'Identified available letters, earnings transcripts, DRHP and RHP only; supporting releases are not additional core documents. Unavailable inventory entries are excluded.')}
    finally:
        c.close()


def semantic_fields(frame):
    if frame == 'trustpilot':
        return ('service_selection', 'scope_clarity', 'unexpected_charges', 'provider_choice', 'category_trust', 'repeat_behaviour')
    if frame == 'reddit':
        return ('consideration', 'recommendation', 'intention', 'actual_choice')
    return ()


def available():
    return database().is_file()


def filter_values():
    if not available():
        return {}
    c = _connect(database())
    try:
        values = {frame: {field: [r[0] for r in c.execute(f'SELECT DISTINCT "{field}" FROM {table} ORDER BY 1')]
                        for field in allowed} for frame, (table, _, allowed, _) in FRAMES.items()
                  if c.execute('SELECT 1 FROM sqlite_master WHERE name=?', (table,)).fetchone()}
        if 'ir_documents' not in values and c.execute("SELECT 1 FROM sqlite_master WHERE name='ir_sources'").fetchone():
            table, _, fields, _ = relation('ir_documents', c)
            values['ir_documents'] = {field: [r[0] for r in c.execute(f'SELECT DISTINCT "{field}" FROM {table} ORDER BY 1')] for field in fields}
        if c.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_labels'").fetchone():
            for frame in values:
                for field in semantic_fields(frame):
                    values[frame]['semantic_' + field] = [r[0] for r in c.execute(
                        "SELECT DISTINCT json_extract(labels_json,?) FROM semantic_labels WHERE frame=? AND version=? ORDER BY 1",
                        ('$.' + field + '.value', frame, 'uc-supplementary-semantic-v1'))]
        return values
    finally:
        c.close()


def records(frame, ids=None, db_path=None):
    """Safe display projection: derived evidence only, never raw customer text."""
    if not isinstance(frame, str) or frame not in FRAMES:
        raise InvalidFilterError('Unknown evidence frame')
    path = database() if db_path is None else db_path
    c = _connect(path)
    c.row_factory = sqlite3.Row
    table, identity, allowed, date = FRAMES[frame]
    if frame == 'ir_documents':
        table, identity, allowed, date = relation(frame, c)
    try:
        rows = c.execute(f'SELECT * FROM {table} WHERE (? IS NULL OR "{identity}" IN (SELECT value FROM json_each(?))) ORDER BY "{identity}"',
                         (None if ids is None else 1, json.dumps(ids or [])))
        out = []
        has_labels = c.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_labels'").fetchone()
        for row in rows:
            r = dict(row); rid = r[identity]
            labels = {}
            if has_labels:
                result = c.execute('SELECT labels_json FROM semantic_labels WHERE frame=? AND evidence_id=? AND version=?',
                                   (frame, rid, 'uc-supplementary-semantic-v1')).fetchone()
                if result:
                    labels = json.loads(result[0])
            # No excerpts here: redistribution rights for customer source text are
            # not established. Refer readers to the source, expose derived labels.
            derived = {k: v['value'] for k, v in labels.items()}
            summary = '; '.join(f'{k}: {v}' for k, v in derived.items()) or 'Supplied source attributes; semantic validation pending.'
            if frame == 'ir_documents':
                summary = r.get('document_name') or r.get('document_type') or ''
            elif frame.startswith('ir_'):
                summary = '; '.join(str(r.get(k) or 'unknown') for k in ('metric_definition', 'value', 'unit', 'scope', 'reporting_period'))
            elif frame == 'benchmark':
                summary = ' — '.join(str(r.get(k))[:240] for k in ('title','observed') if r.get(k)) or '; '.join(str(r.get(k) or 'unknown') for k in allowed)
            link = r.get('source_url') or r.get('page_url') or r.get('url') or ''
            if frame == 'benchmark':
                link = r.get('source_urls', '')
            out.append({'review_id': rid, 'evidence_id': rid, 'source': frame, 'frame': frame,
                'review_date': r.get(date), 'rating': None, 'review_text': summary,
                'evidence_excerpt': '', 'research_tags': [k + ':' + v for k, v in derived.items() if v != 'unknown'],
                'service_categories': [r['category_provisional']] if r.get('category_provisional') else [],
                'classification_status': 'provisional' if labels else 'supplied_not_reclassified',
                'classification_method': 'gemini_semantic_supplement_v1' if labels else 'supplied',
                'human_reviewed': False, 'requires_human_review': True, 'evidence': [], 'hypotheses': [],
                'source_reference': link, 'source_attributes': {k: r.get(k) for k in allowed},
                'semantic_classifications': derived, 'text_release_status': 'derived_only_no_customer_text'})
            if frame == 'benchmark':
                out[-1]['source_attributes'].update({k: r.get(k) for k in ('title', 'observed', 'satisfaction_evidence', 'applicability') if r.get(k)})
            if frame.startswith('ir_'):
                out[-1]['source_attributes'].update({k: r.get(k) for k in ('value', 'metric_definition', 'pdf_page', 'document_name') if r.get(k)})
            if frame == 'reddit' and c.execute("SELECT 1 FROM sqlite_master WHERE name='source_verifications'").fetchone():
                verification = c.execute('SELECT retrieval_mode,verification_date,reviewer_type,human_review_status,reconciliation_status FROM source_verifications WHERE thread_id=?', (rid,)).fetchone()
                if verification:
                    out[-1]['source_verification'] = dict(verification)
        return out
    finally:
        c.close()


def library(selection, limit=20, offset=0):
    frame = selection.get('evidence_frame')
    if set(selection) - {'evidence_frame', 'filters', 'review_ids', 'query'} or selection.get('query'):
        raise InvalidFilterError('Supplementary evidence uses explicit source filters; text search is not available')
    result = count(frame, selection.get('filters'), base_ids=selection.get('review_ids'))
    ids = result['evidence_ids']
    return {'count': result['numerator'], 'review_ids': ids, 'selection': selection,
            'records': records(frame, ids[offset:offset + limit]), 'has_more': offset + limit < len(ids),
            'limit': limit, 'offset': offset, 'provenance': result, 'search_status': 'derived_only'}


def answer(bot, question, context=None):
    """Explicit source routes; SQL facts only. No pooled counts or model SQL."""
    from .corpus_research import answer as corpus_answer
    return corpus_answer(bot, question, context)
