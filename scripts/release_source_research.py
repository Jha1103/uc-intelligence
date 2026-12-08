"""Build/verify a separate read-only, derived-only supplement. Never publishes.

Customer excerpts are deliberately not redistributed: their redistribution rights
are unestablished. Public source references and derived attributes remain usable.
"""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
from urllib.parse import urlsplit, urlunsplit

from backend.source_research import DEFAULT_DB, FRAMES, count, semantic_fields, relation

VERSION = 'uc-supplementary-semantic-v1'
VERIFICATION_FIELDS = ('thread_id', 'source_url', 'retrieval_mode', 'verification_date', 'reviewer_type', 'human_review_status', 'reconciliation_status')
EXTRA = {'trustpilot': ('source_url',), 'reddit': ('source_url',),
         'benchmark': ('source_urls', 'title', 'observed'),
         'ir_metrics': ('value', 'metric_definition', 'pdf_page', 'page_url', 'source_url'),
         'ir_cohorts': ('value', 'metric_definition', 'pdf_page', 'page_url', 'source_url'),
         'ir_categories': ('value', 'metric_definition', 'pdf_page', 'page_url', 'source_url'), 'pricing': (),
         'ir_documents': ('document_name', 'url', 'pages')}


def source_link(value):
    # Keep web references, never query strings, credentials or local document paths.
    urls = re.findall(r'https?://[^\s"\]<>]+', str(value or ''))
    cleaned = []
    for url in urls:
        parts = urlsplit(url)
        if parts.username or parts.password or not parts.hostname or parts.hostname in ('localhost', '127.0.0.1'):
            continue
        cleaned.append(urlunsplit((parts.scheme, parts.netloc, parts.path, '', '')))
    return ' '.join(cleaned)


def build(output, db=DEFAULT_DB):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    src = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    src.row_factory = sqlite3.Row
    dst = sqlite3.connect(output / 'supplement.sqlite')
    for frame, (table, identity, allowed, date) in FRAMES.items():
        fields = list(dict.fromkeys((identity, *allowed, date, *EXTRA[frame])))
        dst.execute(f'CREATE TABLE {table} (' + ','.join(f'"{field}"' for field in fields) + ')')
        source_table = relation(frame, src)[0] if frame == 'ir_documents' else table
        for row in src.execute(f'SELECT * FROM {source_table}'):
            values = []
            for key in fields:
                val = row[key]
                if key in ('source_url', 'page_url', 'source_urls', 'url'):
                    val = source_link(val)
                if key == 'metric_definition' and val:
                    val = val[:240]
                if key in ('observed', 'title') and val:
                    val = val[:240]
                values.append(val)
            dst.execute(f'INSERT INTO {table} VALUES (' + ','.join('?' for _ in fields) + ')', values)
    dst.execute('CREATE TABLE semantic_labels(frame TEXT,evidence_id TEXT,version TEXT,labels_json TEXT,PRIMARY KEY(frame,evidence_id,version))')
    if src.execute("SELECT 1 FROM sqlite_master WHERE name='semantic_labels'").fetchone():
        for frame, rid, version, labels in src.execute('SELECT frame,evidence_id,version,labels_json FROM semantic_labels'):
            values = {k: {'value': v['value'], 'excerpt': ''} for k, v in json.loads(labels).items()}
            dst.execute('INSERT INTO semantic_labels VALUES(?,?,?,?)', (frame, rid, version, json.dumps(values)))
    dst.execute('CREATE TABLE integration_metadata(key TEXT PRIMARY KEY,value TEXT)')
    has_verifications = src.execute("SELECT 1 FROM sqlite_master WHERE name='source_verifications'").fetchone()
    if has_verifications:
        dst.execute('CREATE TABLE source_verifications(' + ','.join('"' + k + '" TEXT' for k in VERIFICATION_FIELDS) + ')')
        for row in src.execute('SELECT ' + ','.join(VERIFICATION_FIELDS) + ' FROM source_verifications'):
            values = [source_link(row[k]) if k == 'source_url' else row[k] for k in VERIFICATION_FIELDS]
            dst.execute('INSERT INTO source_verifications VALUES(' + ','.join('?' for _ in VERIFICATION_FIELDS) + ')', values)
    meta = json.loads(src.execute("SELECT value FROM integration_metadata WHERE key='provenance'").fetchone()[0])
    # Exact explicit metadata projection, never copy private provenance wholesale.
    safe = {key: meta[key] for key in ('integration_version', 'app_snapshot_version', 'limitations')}
    safe['release_policy'] = 'derived_only_no_customer_text_v1'
    dst.execute('INSERT INTO integration_metadata VALUES(?,?)', ('provenance', json.dumps(safe)))
    dst.commit(); dst.execute('VACUUM'); dst.close(); src.close()
    digest = hashlib.sha256((output / 'supplement.sqlite').read_bytes()).hexdigest()
    manifest = {'format': 'uc-supplement-derived-v1', 'policy': 'derived_only_no_customer_text_v1',
                'sha256': digest, 'owner_publication_confirmed': False,
                'limitations': 'No original documents, customer statements, identity maps, annotation queues or model receipts. Labels provisional; partial sources and unknown outcomes retained. Separate denominators; no 90-day outcomes.',
                'counts': {f: count(f, db_path=output / 'supplement.sqlite')['denominator'] for f in FRAMES}}
    (output / 'supplement_manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    os.chmod(output / 'supplement.sqlite', 0o444)
    verify(output)
    return manifest


def verify(output):
    output = Path(output)
    manifest = json.loads((output / 'supplement_manifest.json').read_text())
    db = output / 'supplement.sqlite'
    if manifest['format'] != 'uc-supplement-derived-v1' or manifest['policy'] != 'derived_only_no_customer_text_v1':
        raise ValueError('supplement_policy')
    if hashlib.sha256(db.read_bytes()).hexdigest() != manifest['sha256']:
        raise ValueError('supplement_checksum')
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    expected = {v[0] for f,v in FRAMES.items() if f != 'ir_documents'} | {'semantic_labels', 'integration_metadata'}
    if tables - {'source_verifications', 'ir_documents'} != expected:
        raise ValueError('supplement_table_allowlist')
    if 'source_verifications' in tables:
        if {r[1] for r in c.execute('PRAGMA table_info(source_verifications)')} != set(VERIFICATION_FIELDS):
            raise ValueError('source_verification_column_allowlist')
        if c.execute("SELECT COUNT(*) FROM source_verifications v LEFT JOIN reddit_threads r USING(thread_id) WHERE r.thread_id IS NULL OR v.human_review_status!='not_human_verified' OR v.human_review_status IS NULL OR v.retrieval_mode NOT IN ('direct_page_visible_comments','indexed_post_and_visible_comments') OR v.retrieval_mode IS NULL").fetchone()[0]:
            raise ValueError('source_verification_identity_or_provenance')
        if c.execute('SELECT COUNT(*)-COUNT(DISTINCT thread_id) FROM source_verifications').fetchone()[0]:
            raise ValueError('source_verification_duplicates')
        if c.execute("SELECT COUNT(*) FROM source_verifications WHERE reconciliation_status IS NULL OR reconciliation_status NOT IN ('consistent_with_existing_choice_evidence','requester_choice_not_confirmed_by_source_check')").fetchone()[0]:
            raise ValueError('source_verification_reconciliation_status')
    forbidden = {'review_text', 'title', 'source_review_id', 'canonical_id', 'text_as_supplied', 'receipt_json', 'post_evidence_summary', 'comment_evidence_summary', 'input_sha256', 'model'}
    for frame, (table, identity, allowed, date) in FRAMES.items():
        if frame == 'ir_documents' and table not in tables:
            continue  # Existing verified seven-frame releases remain valid.
        columns = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
        expected_columns={identity, *allowed, date, *EXTRA[frame]}
        # A research-authored experiment name is not a customer review title.
        # Older verified supplements did not project this optional derived field.
        frame_forbidden=forbidden-{'title'} if frame=='benchmark' else forbidden
        if frame=='benchmark' and 'title' not in columns:expected_columns.discard('title')
        if columns & frame_forbidden or columns != expected_columns:
            raise ValueError('supplement_column_allowlist')
        if frame=='benchmark' and 'title' in columns and c.execute('SELECT COUNT(*) FROM competitor_experiments WHERE LENGTH(title)>240').fetchone()[0]:
            raise ValueError('benchmark_title_too_long')
        if count(frame, db_path=db)['denominator'] != manifest['counts'][frame]:
            raise ValueError('supplement_count')
    for labels, in c.execute('SELECT labels_json FROM semantic_labels'):
        if any(v['excerpt'] for v in json.loads(labels).values()):
            raise ValueError('customer_excerpt_not_permitted')
    from backend.privacy import findings
    secret = re.compile(r'AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|-----BEGIN .*PRIVATE KEY-----|/Users/|\.private\.')
    for table in tables:
        for row in c.execute(f'SELECT * FROM {table}'):
            for value in row:
                if isinstance(value, str) and (secret.search(value) or 'email' in findings(value)):
                    raise ValueError('supplement_private_value')
    if c.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
        raise ValueError('supplement_integrity')
    c.close()
    return manifest


def private_handoff(output, db=DEFAULT_DB):
    output = Path(output); output.mkdir(parents=True, exist_ok=False)
    root = db.parent
    for name in ('research_synthesis.md', 'opportunity_assessment_source_aware.private.csv',
                 'source_coverage.private.json', 'supplemental_metrics.private.json',
                 'app_hypothesis_metrics.private.json', 'deck_evidence_assignment.private.csv',
                 'claim_verification.private.json'):
        shutil.copyfile(root / name, output / name)
    blind = output / 'independent_annotation'; blind.mkdir()
    for name in ('golden_candidates_private.csv', 'demand_source_qa.csv', 'GOLDEN_SET_GUIDE.md'):
        shutil.copyfile(root / 'independent_annotation' / name, blind / name)
    for name in ('golden_candidates_private.csv', 'demand_source_qa.csv'):
        rows = list(csv.DictReader((blind / name).open(encoding='utf-8-sig')))
        if any(v for row in rows for k, v in row.items() if k.startswith('human_') or k in ('annotator', 'adjudication_status') and v not in ('', 'pending')):
            # Existing review-status/source-QA metadata isn't a human label.
            raise ValueError('human_annotation_fields_not_blank')
    metrics = []
    c = sqlite3.connect(f'file:{db}?mode=ro', uri=True)
    for frame in ('trustpilot', 'reddit'):
        for field in semantic_fields(frame):
            for value, in c.execute('SELECT DISTINCT json_extract(labels_json,?) FROM semantic_labels WHERE frame=? AND version=? ORDER BY 1', ('$.' + field + '.value', frame, VERSION)):
                metrics.append(count(frame, {'semantic_' + field: value}, db_path=db))
    (output / 'semantic_metrics.private.json').write_text(json.dumps(metrics, indent=2))
    with (output / 'semantic_evidence.private.csv').open('w', newline='') as f:
        w = csv.writer(f); w.writerow(['frame', 'evidence_id', 'version', 'labels_json', 'model', 'input_sha256', 'classified_at', 'human_validated'])
        w.writerows(c.execute('SELECT * FROM semantic_labels ORDER BY frame,evidence_id'))
    coverage = dict(c.execute('SELECT frame,COUNT(*) FROM semantic_labels WHERE version=? GROUP BY frame', (VERSION,)))
    c.close()
    with (output / 'deck_evidence_assignment.private.csv').open(encoding='utf-8-sig') as f:
        assignments = sum(1 for _ in csv.DictReader(f))
    if assignments != 197:
        raise ValueError('deck_assignment_count')
    readme = f'''# Private final research handoff — December 8

Private: do not upload this directory. Start with research_synthesis.md and the
source-aware opportunity matrix. The 197 deck-evidence assignments retain exact
SQL, supporting IDs, source links, definitions and limitations. Supplied-label
metrics are unchanged; semantic_metrics.private.json is a separate versioned layer.
New provisional semantic coverage: {json.dumps(coverage)}. Unknown is not no.
One withheld Trustpilot input remains unclassified; denominator stays 140.
No review reclassification, human agreement claim or 90-day booking outcome.

## Independent annotation

Give ONLY independent_annotation/ to an independent annotator. Open the two CSVs
in Excel (UTF-8), preserve IDs, source links and supplied text. Complete all blank
human_* fields plus annotator/adjudication fields using GOLDEN_SET_GUIDE.md. Inspect
the original Reddit post/comments for all five source-QA cases; distinguish the
requester from commenters, consideration, recommendation, intention and actual
completed provider choice. Record inaccessible/partial sources as unknown, not no.
Freeze and date an independently completed copy before opening AI predictions.
Predictions remain separately sealed in {root}/sealed_ai_predictions/ and must not
be provided with this task. No independent annotations have been performed here.

Semantic labels are AI predictions, not human truth. The prior synthesis remains
version-pinned; new semantic metrics do not retrospectively validate its hypotheses.
'''
    (output / 'README.md').write_text(readme)
    with (output / 'research_synthesis.md').open('a') as f:
        f.write('\n\n## Supplementary semantic update — December 8 application integration\n\n')
        f.write('Supplied classifications above remain distinct from the new provisional semantic layer. All counts below are deterministic source-specific SQL results; supporting IDs, exact filters, snapshot and limitations are in semantic_metrics.private.json. These are overlapping record signals, not prevalence or measured retention.\n\n')
        for metric in metrics:
            label = next(iter(metric['filters'].items()))
            f.write(f"- {metric['frame']} / {label[0]} = {label[1]}: {metric['numerator']}/{metric['denominator']} source records.\n")
        f.write('\nUnclassified/privacy-withheld records are not silently assigned unknown semantic predictions. Unknown classifications do not imply absence. Reddit classifications use privacy-screened partial summaries, not newly inspected source pages. The original five source-QA cases still require independent inspection.\n')
    return {'path': str(output), 'deck_assignments': assignments, 'semantic_coverage': coverage}


if __name__ == '__main__':
    p = argparse.ArgumentParser(); p.add_argument('operation', choices=['release', 'verify', 'handoff']); p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps({'release': build, 'verify': verify, 'handoff': private_handoff}[args.operation](args.output)))
