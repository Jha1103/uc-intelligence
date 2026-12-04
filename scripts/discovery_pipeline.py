"""Incremental collection/manual classification/atomic local publication.

Private JSON files are the operational journal; no additional database service.
All mutating operations share a process-safe filesystem lock. Snapshot directories
are immutable; a single atomic pointer is the publication commit point.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unicodedata
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend import snapshots
from scripts import import_reviews
import jsonschema

PACK = Path(os.environ.get('UC_CONTRACTS_DIR', ROOT / 'UC_Research_Pack'))
SCHEMA = json.loads((PACK / 'classification_schema.json').read_text())
CODEBOOK = json.loads((PACK / 'codebook.json').read_text())
VERSION = 'uc-pending-v1'
SOURCES = ('google_play', 'apple_app_store')


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def normalized(text):
    # EXACT original intelligence/store.py methodology.
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='.write-')
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write('\n'); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(directory_fd)
        finally: os.close(directory_fd)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


class Rejected(ValueError):
    """Only safe, constant error codes are exposed to operational logs/UI."""


class Pipeline:
    def __init__(self, root=None, *, demo=False):
        self.root = Path(root or snapshots.pipeline_root()).resolve()
        self.demo = demo
        if demo and self.root == (ROOT / 'data/pipeline').resolve():
            raise Rejected('test_data_requires_isolated_root')
        for name in ('pending', 'inbox', 'runs', 'snapshots', 'observations', 'staging'):
            (self.root / name).mkdir(parents=True, exist_ok=True, mode=0o700)

    @contextlib.contextmanager
    def lock(self):
        with (self.root / 'pipeline.lock').open('a') as f:
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise Rejected('pipeline_busy') from None
            try: yield
            finally: fcntl.flock(f, fcntl.LOCK_UN)

    def current(self):
        pinned = snapshots.PINNED.get()
        if pinned and self.root == snapshots.pipeline_root():
            with contextlib.closing(sqlite3.connect(f"file:{pinned['db']}?mode=ro", uri=True)) as c:
                version = c.execute('SELECT DISTINCT dataset_version FROM reviews').fetchone()[0]
            return {'db': pinned['db'], 'records': pinned['records'], 'manifest': read(pinned['manifest']) if pinned['manifest'] else {
                'dataset_version': version, 'publication_timestamp': None}}
        pointer = self.root / 'active.json'
        if pointer.exists():
            name = read(pointer)['snapshot']
            if not re.fullmatch(r'uc-p6-[a-z0-9-]+', name): raise Rejected('invalid_pointer')
            d = self.root / 'snapshots' / name
            return {'db': d / 'reviews.sqlite', 'records': d / 'classified_reviews.jsonl',
                    'manifest': read(d / 'manifest.json')}
        db = Path(os.environ.get('UC_BASE_DB', ROOT / 'data/uc_intelligence.sqlite'))
        with contextlib.closing(sqlite3.connect(f'file:{db}?mode=ro', uri=True)) as c:
            version = c.execute('SELECT DISTINCT dataset_version FROM reviews').fetchone()[0]
            total = c.execute('SELECT COUNT(*) FROM reviews').fetchone()[0]
            sources = dict(c.execute('SELECT source,COUNT(*) FROM reviews GROUP BY source'))
        return {'db': db, 'records': Path(os.environ.get('UC_BASE_RECORDS', PACK / 'classified_reviews.jsonl')),
                'manifest': {'dataset_version': version, 'publication_timestamp': None, 'previous_version': None,
                    'total_review_records': total, 'source_distribution': sources,
                    'new_records_added': 0, 'existing_records_updated': 0, 'duplicate_records_excluded': 0,
                    'validation_results': {'origin':'Previously validated Phase 1 research snapshot; not a Phase 6 publication.'},
                    'database_checksum': import_reviews.sha256_file(db)}}

    def records(self):
        return {r['review_id']: r for r in import_reviews.load_jsonl(self.current()['records'])}

    def receipt(self, kind, data):
        result = {'run_id': uuid.uuid4().hex, 'kind': kind, 'timestamp': now(), **data}
        write(self.root / 'runs' / (result['run_id'] + '.json'), result)
        write(self.root / ('last_' + kind + '.json'), result)
        return result

    def collect_live(self, sources=None, max_reviews=100):
        sources=list(SOURCES)if sources is None else sources
        if (not isinstance(sources,list)or not sources or len(set(sources))!=len(sources)or any(s not in SOURCES for s in sources)
            or isinstance(max_reviews,bool)or not isinstance(max_reviews,int)or not 1<=max_reviews<=200):raise Rejected('invalid_bounded_collection_options')
        config = read(self.root / 'collector.json')
        rows, outcomes = [], []
        for index,source in enumerate(sources):
            remaining=max_reviews-len(rows)
            if remaining<=0:break
            limit=max(1,(remaining+len(sources)-index-1)//(len(sources)-index))
            write(self.root/'collection_progress.json',{'status':'running','source':source,'received_so_far':len(rows),'max_reviews':max_reviews,'timestamp':now()})
            out = self.root / 'observations' / (uuid.uuid4().hex + '.json')
            try:
                p = subprocess.run([config['python'], str(ROOT / 'scripts/collect_sources.py'),
                    '--legacy', config['legacy_engine'], '--source', source, '--output', str(out),'--limit',str(limit)],
                    capture_output=True, text=True, timeout=90)
                if p.returncode:
                    detail = json.loads(p.stdout.strip().splitlines()[-1])
                    outcomes.append({'source': source, 'status': 'failed', 'error_type': detail.get('error_type', 'collector_failed')})
                else:
                    received = read(out)['records'][:remaining]; rows.extend(received)
                    outcomes.append({'source': source, 'status': 'success', 'received': len(received)})
            except (OSError, subprocess.TimeoutExpired, ValueError, KeyError):
                outcomes.append({'source': source, 'status': 'failed', 'error_type': 'collector_unavailable_or_timeout'})
        result=self.collect(rows, source_outcomes=outcomes)
        write(self.root/'collection_progress.json',{'status':result['status'],'received':len(rows),'timestamp':now()})
        return result

    def collect(self, rows, *, source_outcomes=None):
        with self.lock():
            base = self.current()
            published = self.records()
            identities = {(r['source'], r['source_review_id']): r for r in published.values() if r['source_review_id']}
            pending_identities = {}
            hashes = {sha(normalized(r['review_text'])): r['review_id'] for r in published.values()}
            pending_pairs = set()
            retired = read(self.root / 'retired_batches.json') if (self.root / 'retired_batches.json').exists() else []
            for file in (self.root / 'pending').glob('*.json'):
                if file.name.endswith('.privacy.json'): continue
                batch = read(file)
                if batch['batch_id'] in base['manifest'].get('imported_batches', []) or batch['batch_id'] in retired: continue
                for r in batch['records']:
                    if r['source_review_id']:
                        pending_identities[(r['source'], r['source_review_id'])] = r
                    pending_pairs.add((r['review_id'], r['content_hash']))
                    hashes.setdefault(sha(normalized(r['review_text'])), r['review_id'])
            observed = read(self.root / 'observed.json') if (self.root / 'observed.json').exists() else {}
            counts = Counter(received=len(rows), new=0, updated=0, duplicates=0, unchanged=0, already_pending=0, conflicts=0, rejected=0)
            batch_rows, seen = [], set()
            observations = []
            for row in rows:
                text, source = row.get('review_text', row.get('text')), row.get('source')
                if row.get('synthetic') and not self.demo: raise Rejected('synthetic_data_blocked')
                if source not in SOURCES or not isinstance(text, str) or not text.strip() or len(text) > 30000:
                    raise Rejected('invalid_collected_record')
                sid = str(row.get('source_review_id', row.get('source_id')) or '')
                old = identities.get((source, sid)) if sid else None
                prior_pending = pending_identities.get((source, sid)) if sid else None
                h, nh = sha(text), sha(normalized(text))
                # Published identity always wins; do not regenerate IDs from absent scope.
                rid = (old or prior_pending)['review_id'] if old or prior_pending else 'uc_' + sha(json.dumps(
                    [source, row.get('source_scope', '') if sid else 'text-hash', sid or nh],
                    ensure_ascii=False, sort_keys=True, allow_nan=False))[:24]
                observation = {'review_id': rid, 'content_hash': h, 'source': source, 'source_review_id': sid,
                    'review_text': text, 'rating': row.get('rating', (old or {}).get('rating')), 'review_date': row.get('review_date') or row.get('published_at') or row.get('source_updated_at') or (old or {}).get('review_date'),
                    'app_version': row.get('app_version', (old or {}).get('app_version')), 'language': row.get('language') or (old or {}).get('language') or None,
                    'source_url': row.get('source_url', row.get('url')) or (old or {}).get('source_url') or None, 'collected_at': row.get('collected_at', row.get('retrieved_at')) or now()}
                observations.append(observation)
                if (rid, h) in seen:
                    observation['collection_status']='duplicate';counts['duplicates'] += 1; continue
                seen.add((rid, h))
                # Contradictory versions of one stable ID in a single collection are not resolved by order.
                if any(i == rid and content != h for i, content in seen): raise Rejected('conflicting_source_revisions')
                observed[rid] = h
                raw_schema = {'type':'object', 'properties':{k:SCHEMA['properties'][k] for k in observation}, 'required':list(observation)}
                if next(jsonschema.Draft202012Validator(raw_schema).iter_errors(observation), None):
                    counts['rejected'] += 1; observation['quarantine_reason'] = 'metadata_incompatible_with_classification_schema'; continue
                if old and old['content_hash'] == h:
                    observation['collection_status']='unchanged';counts['unchanged'] += 1; continue
                if (rid, h) in pending_pairs:
                    observation['collection_status']='already_pending';counts['already_pending'] += 1; continue
                canonical = hashes.get(nh)
                if canonical and canonical != rid:
                    counts['conflicts' if old else 'duplicates'] += 1
                    observation['duplicate_of'] = canonical
                    observation['collection_status']='duplicate'
                    continue
                counts['updated' if old else 'new'] += 1
                observation['collection_status']='updated'if old else'new'
                batch_rows.append({**{k:v for k,v in observation.items()if k!='collection_status'}, 'change': 'updated' if old else 'new',
                    'previous_content_hash': old['content_hash'] if old else None})
                hashes[nh] = rid
            batch_id = 'batch-' + uuid.uuid4().hex
            write(self.root / 'observations' / (batch_id + '.json'), {'records': observations, 'test_data': self.demo})
            write(self.root / 'observed.json', observed)
            if batch_rows:
                batch = {'schema_version': VERSION, 'batch_id': batch_id, 'collection_timestamp': now(),
                    'base_version': base['manifest']['dataset_version'], 'source_counts': dict(Counter(r['source'] for r in batch_rows)),
                    'codebook_version': CODEBOOK['codebook_version'], 'codebook_sha256': import_reviews.sha256_file(PACK / 'codebook.json'),
                    'classification_schema_sha256': import_reviews.sha256_file(PACK / 'classification_schema.json'),
                    'classification_instructions': 'docs/classification_handoff.md', 'privacy_status': 'blocked_pending_manual_review',
                    'collection_counts': dict(counts),
                    'test_data': self.demo, 'records': batch_rows}
                write(self.root / 'pending' / (batch_id + '.json'), batch)
            failed = any(o['status'] != 'success' for o in source_outcomes or []) or counts['rejected'] > 0 or counts['conflicts'] > 0
            return self.receipt('collection', {'status': 'partial' if failed and rows else 'failed' if failed else 'success',
                'outcome': ('partial_collection' if rows else 'collection_failed') if failed else 'pending_classification' if batch_rows else 'no_change', 'counts': dict(counts),
                'batch_id': batch_id if batch_rows else None, 'source_outcomes': source_outcomes or [], 'test_data': self.demo})

    def approve_privacy(self, batch_id, reviewer, note):
        """Local attestation only; no text is automatically sent to any external AI."""
        with self.lock():
            batch = self.batch(batch_id)
            if not reviewer.strip() or not note.strip(): raise Rejected('privacy_attestation_required')
            write(self.root / 'pending' / (batch_id + '.privacy.json'), {
                'batch_id': batch_id, 'batch_sha256': import_reviews.sha256_file(self.root / 'pending' / (batch_id + '.json')),
                'reviewer': reviewer, 'note': note, 'reviewed_at': now(),
                'scope': 'Approved original text for manual external classification; not independent label validation.'})

    def rebase_pending(self):
        """Explicit recovery for partially superseded batches, without losing records.

        Originals/attestations remain archived. A NEW batch requires NEW privacy
        approval and complete classification; already published texts are excluded.
        """
        with self.lock():
            base = self.current()['manifest']
            published = self.records()
            observed = read(self.root / 'observed.json')
            retired = read(self.root / 'retired_batches.json') if (self.root / 'retired_batches.json').exists() else []
            selected, parents, template = {}, [], None
            for path in (self.root / 'pending').glob('batch-*.json'):
                if path.name.endswith('.privacy.json'): continue
                b = read(path)
                if b['batch_id'] in retired or b['batch_id'] in base.get('imported_batches', []): continue
                parents.append(b['batch_id']); template = b
                for record in b['records']:
                    rid = record['review_id']; old = published.get(rid)
                    if observed.get(rid) != record['content_hash'] or old and old['content_hash'] == record['content_hash']: continue
                    selected[rid] = {**record, 'change': 'updated' if old else 'new', 'previous_content_hash': old['content_hash'] if old else None}
            if not selected: return {'status':'success','outcome':'no_current_pending_records'}
            bid = 'batch-' + uuid.uuid4().hex
            batch = {**template, 'batch_id':bid, 'collection_timestamp':now(), 'base_version':base['dataset_version'],
                     'records':list(selected.values()), 'source_counts':dict(Counter(r['source'] for r in selected.values())),
                     'rebased_from':parents, 'privacy_status':'blocked_pending_manual_review'}
            write(self.root / 'pending' / (bid + '.json'), batch)
            write(self.root / 'retired_batches.json', retired + parents)
            return self.receipt('collection', {'status':'success','outcome':'rebased_pending', 'batch_id':bid,
                'counts':{'new':sum(r['change']=='new' for r in selected.values()), 'updated':sum(r['change']=='updated' for r in selected.values()), 'duplicates':0}, 'test_data':self.demo})

    def batch(self, batch_id):
        if not re.fullmatch(r'batch-[a-f0-9]{32}', batch_id): raise Rejected('invalid_batch_id')
        path = self.root / 'pending' / (batch_id + '.json')
        if not path.exists(): raise Rejected('batch_not_found')
        return read(path)

    def validate(self, batch, payload, published):
        if (self.root / 'retired_batches.json').exists() and batch['batch_id'] in read(self.root / 'retired_batches.json'):
            raise Rejected('retired_batch_requires_rebased_handoff')
        if not isinstance(payload, dict) or set(payload) != {'batch_id', 'schema_version', 'codebook_version', 'records', 'provenance'}:
            raise Rejected('invalid_batch_envelope')
        if payload['batch_id'] != batch['batch_id'] or payload['schema_version'] != VERSION or payload['codebook_version'] != batch['codebook_version']:
            raise Rejected('batch_or_version_mismatch')
        provenance = payload['provenance']
        if not isinstance(provenance, dict) or provenance.get('method') not in ('manual_chatgpt_assisted','automated_batched_ai','owner_correction') or not provenance.get('classified_at') or provenance.get('human_validated') is not False:
            raise Rejected('classification_provenance_required')
        automated=provenance['method']=='automated_batched_ai'
        corrected=provenance['method']=='owner_correction'
        correction=None
        if corrected:
            cid=provenance.get('correction_id','')
            if not re.fullmatch(r'[a-f0-9]{32}',cid):raise Rejected('invalid_correction_identity')
            path=self.root/'corrections'/(cid+'.json')
            if not path.exists():raise Rejected('owner_correction_receipt_required')
            correction=read(path)
            if not correction.get('actor')or not correction.get('reason')or correction.get('batch_id')!=batch['batch_id']or len(payload['records'])!=1:raise Rejected('invalid_owner_correction_receipt')
        if automated and any(not provenance.get(k) for k in ('model','provider','prompt_version','codebook_version','input_approval_sha256','record_provenance')):
            raise Rejected('automated_provenance_required')
        try:
            if datetime.fromisoformat(provenance['classified_at'].replace('Z','+00:00')).tzinfo is None:
                raise ValueError()
        except (ValueError, TypeError, AttributeError): raise Rejected('invalid_classification_timestamp') from None
        if bool(provenance.get('test_fixture')) != self.demo: raise Rejected('test_provenance_mismatch')
        privacy = self.root / 'pending' / (batch['batch_id'] + '.privacy.json')
        if not privacy.exists() or read(privacy)['batch_sha256'] != import_reviews.sha256_file(self.root / 'pending' / (batch['batch_id'] + '.json')):
            raise Rejected('privacy_review_required')
        if batch['test_data'] != self.demo: raise Rejected('test_environment_mismatch')
        if batch['codebook_sha256'] != import_reviews.sha256_file(PACK / 'codebook.json') or batch['classification_schema_sha256'] != import_reviews.sha256_file(PACK / 'classification_schema.json'):
            raise Rejected('classification_contract_changed')
        from scripts.classification_contract import extended, METHODS
        contract=extended(SCHEMA) if automated or corrected else SCHEMA
        validator = jsonschema.validators.validator_for(contract)(contract)
        expected = {r['review_id']: r for r in batch['records']}
        records = payload['records']
        if not isinstance(records, list) or len(records) != len(expected): raise Rejected('missing_classifications')
        ids = [r.get('review_id') for r in records if isinstance(r, dict)]
        if len(ids) != len(set(ids)): raise Rejected('duplicate_ids')
        if set(ids) != set(expected): raise Rejected('review_identity_mismatch')
        observed = read(self.root / 'observed.json')
        for r in records:
            if next(validator.iter_errors(r), None): raise Rejected('invalid_classification_schema')
            original = expected[r['review_id']]
            if corrected:
                previous=published.get(r['review_id'])
                if (not previous or correction.get('base_version')!=batch['base_version']or
                    correction.get('before_sha256')!=sha(json.dumps(previous,sort_keys=True))or
                    correction.get('after_sha256')!=sha(json.dumps(r,sort_keys=True))):raise Rejected('stale_or_modified_owner_correction')
            for key in ('source', 'source_review_id', 'review_text', 'rating', 'review_date', 'app_version', 'language', 'source_url', 'collected_at', 'content_hash'):
                if r[key] != original[key]: raise Rejected('original_record_mismatch')
            if sha(r['review_text']) != r['content_hash']: raise Rejected('invalid_content_hash')
            if observed.get(r['review_id']) != r['content_hash']: raise Rejected('superseded_pending_revision')
            old = published.get(r['review_id'])
            if original['change'] == 'new' and old: raise Rejected('new_record_already_exists')
            if original['change'] == 'updated' and (not old or old['content_hash'] != original['previous_content_hash']):
                raise Rejected('updated_record_conflict')
            if r['human_reviewed'] or r['classification_status'] != 'provisional' or r['analysis_status'] != 'classified' or not r['requires_human_review']:
                raise Rejected('unsupported_validation_claim')
            # Preserve honest provenance without requiring a new schema enum.
            if r['classification_method'] not in (METHODS if automated else tuple(METHODS)+('chatgpt_semantic','chatgpt_context_review_and_rules')if corrected else ('chatgpt_semantic', 'chatgpt_context_review_and_rules')) or r['classification_version'] != CODEBOOK['codebook_version']:
                raise Rejected('classification_provenance_mismatch')
            if r['dataset_version'] != batch['base_version']: raise Rejected('classification_dataset_version_mismatch')
            for field, allowed in CODEBOOK['field_enums'].items():
                if (automated or corrected)and field=='classification_method': continue
                if field in r and r[field] is not None:
                    values = r[field] if isinstance(r[field], list) else [r[field]]
                    if any(v not in allowed for v in values): raise Rejected('invalid_codebook_value')
            for field, allowed in [('research_tags', CODEBOOK['research_tag_definitions']), ('secondary_barriers', CODEBOOK['barrier_definitions'])]:
                if any(v not in allowed for v in r[field]): raise Rejected('invalid_codebook_value')
            for field in ('hypothesis_support', 'hypothesis_related', 'hypothesis_contradiction'):
                if any(v not in CODEBOOK['hypotheses'] for v in r[field]): raise Rejected('invalid_hypothesis')
            for evidence in r['evidence']:
                field = evidence['field']
                allowed = (CODEBOOK['research_tag_definitions'] if field == 'research_tag' else
                           SCHEMA['properties'].get(field, {}).get('enum'))
                if allowed is not None and evidence['label'] not in allowed: raise Rejected('invalid_evidence_codebook_label')
            excerpts = [r['evidence_excerpt']] + [e['excerpt'] for e in r['evidence']] + [h['evidence_excerpt'] for h in r['hypothesis_evidence']]
            if any(not e or e not in r['review_text'] for e in excerpts): raise Rejected('invalid_evidence_excerpt')
            if automated:
                from scripts.ai_classifier import verify_provenance
                verify_provenance(self,batch,r,provenance)
        return records

    def publish(self, batch_id, filename):
        if (self.root/'EVALUATION_ONLY').exists():raise Rejected('evaluation_dataset_publication_forbidden')
        with self.lock():
            try:
                return self._publish(batch_id, filename)
            except Exception as error:
                self.receipt('publication', {'status': 'failed', 'validation': 'rejected',
                    'error': str(error) if isinstance(error, Rejected) else 'publication_internal_error', 'batch_id': batch_id if re.fullmatch(r'batch-[a-f0-9]{32}', str(batch_id)) else None})
                raise

    def _publish(self, batch_id, filename):
        batch = self.batch(batch_id)
        if (self.root / 'retired_batches.json').exists() and batch_id in read(self.root / 'retired_batches.json'):
            raise Rejected('retired_batch_requires_rebased_handoff')
        if not re.fullmatch(r'[a-zA-Z0-9_.-]+\.json', filename) or Path(filename).name != filename:
            raise Rejected('invalid_inbox_filename')
        payload = read(self.root / 'inbox' / filename)
        base = self.current()
        if batch_id in base['manifest'].get('imported_batches', []):
            old_receipt = base['manifest']['batch_checksums'][batch_id]
            if old_receipt != import_reviews.sha256_file(self.root / 'inbox' / filename): raise Rejected('reimport_payload_changed')
            return self.receipt('publication', {'status': 'success', 'outcome': 'already_imported', 'batch_id': batch_id,
                'dataset_version': base['manifest']['dataset_version'], 'new_records': 0, 'updated_records': 0, 'validation': 'previously_validated'})
        published = self.records()
        incoming = self.validate(batch, payload, published)
        merged = {**published, **{r['review_id']: r for r in incoming}}
        stable_identities = [(r['source'], r['source_review_id']) for r in merged.values() if r['source_review_id']]
        if len(set(stable_identities)) != len(stable_identities): raise Rejected('duplicate_source_identity')
        # No text duplicates introduced by merging new/update classifications.
        normalized_hashes = [sha(normalized(r['review_text'])) for r in merged.values()]
        if len(set(normalized_hashes)) != len(merged): raise Rejected('duplicate_normalized_text')
        version = 'uc-p6-' + datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S') + '-' + uuid.uuid4().hex[:10]
        directory = self.root / 'snapshots' / version
        directory.mkdir(mode=0o700)
        stage = self.root / 'staging' / version
        stage.mkdir(mode=0o700)
        for name in ('classification_schema.json',): shutil.copyfile(PACK / name, stage / name)
        if any(r['classification_method'] in ('gemini_semantic','ollama_semantic') for r in merged.values()):
            from scripts.classification_contract import extended
            write(stage / 'classification_schema.json',extended(SCHEMA))
        records = list(merged.values())
        for name in ('raw_reviews.jsonl', 'classified_reviews.jsonl'):
            with (stage / name).open('w') as f:
                for r in records: f.write(json.dumps(r, ensure_ascii=False) + '\n')
        sources = dict(Counter(r['source'] for r in records))
        contract = {'dataset_version': version, 'classification_version': CODEBOOK['codebook_version'],
            'raw_export_sha256': import_reviews.sha256_file(stage / 'raw_reviews.jsonl'),
            'classified_jsonl_sha256': import_reviews.sha256_file(stage / 'classified_reviews.jsonl'),
            'unique_review_ids': len(records), 'missing_review_ids': [], 'sources': sources,
            'exact_excerpt_checks_passed': sum(1 + len(r['evidence']) for r in records),
            'hypothesis_excerpt_checks_passed': sum(len(r['hypothesis_evidence']) for r in records)}
        write(stage / 'classification_manifest.json', contract)
        # Reuse ALL original schema, identity/hash/excerpt, reconciliation and SQL checks.
        p = subprocess.run([sys.executable, str(ROOT / 'scripts/import_reviews.py'), '--pack', str(stage),
            '--db', str(directory / 'reviews.sqlite'), '--report', str(directory / 'validation.json')],
            capture_output=True, text=True, timeout=120)
        if p.returncode: raise Rejected('staged_import_validation_failed')
        with contextlib.closing(sqlite3.connect(directory / 'reviews.sqlite')) as c:
            c.execute('CREATE TABLE publication_metadata(version TEXT NOT NULL)')
            c.execute('INSERT INTO publication_metadata VALUES(?)', (version,)); c.commit()
            if c.execute('PRAGMA integrity_check').fetchone()[0] != 'ok' or c.execute('PRAGMA foreign_key_check').fetchall():
                raise Rejected('staged_database_integrity_failed')
        shutil.copyfile(stage / 'classified_reviews.jsonl', directory / 'classified_reviews.jsonl')
        shutil.copyfile(self.root / 'inbox' / filename, directory / 'imported_batch.json')
        added = sum(r['change'] == 'new' for r in batch['records'])
        manifest = {'dataset_version': version, 'publication_timestamp': now(), 'previous_version': base['manifest']['dataset_version'],
            'previous_snapshot': base['manifest'].get('snapshot'), 'snapshot': version,
            'total_review_records': len(records), 'new_records_added': added, 'existing_records_updated': len(incoming) - added,
            'duplicate_records_excluded': batch['collection_counts']['duplicates'], 'source_distribution': sources,
            'previous_database_checksum': import_reviews.sha256_file(base['db']),
            'validation_results': {'schema': 'passed', 'identity_hash_text': 'passed', 'excerpts': 'passed',
                'codebook': 'passed', 'database': 'passed', 'human_label_validation': 'not_performed'},
            'database_checksum': import_reviews.sha256_file(directory / 'reviews.sqlite'),
            'imported_batches': base['manifest'].get('imported_batches', []) + [batch_id],
            'batch_checksums': {**base['manifest'].get('batch_checksums', {}), batch_id: import_reviews.sha256_file(self.root / 'inbox' / filename)},
            'classification_provenance': payload['provenance'], 'test_data': self.demo}
        write(directory / 'manifest.json', manifest)
        # Flush immutable payloads BEFORE committing the pointer. No reader sees staging.
        for path in directory.iterdir():
            with path.open('rb') as f: os.fsync(f.fileno())
            path.chmod(0o400)
        write(self.root / 'active.json', {'snapshot': version})
        outcome = {'status': 'success', 'outcome': 'published', 'batch_id': batch_id,
            'dataset_version': version, 'new_records': added, 'updated_records': len(incoming) - added, 'validation': 'passed', 'test_data': self.demo}
        try: return self.receipt('publication', outcome)
        except OSError:
            # The publication already committed. Never misreport it as a failed import.
            return {**outcome, 'warning':'snapshot_committed_operational_receipt_unavailable'}

    def rollback(self):
        with self.lock():
            base = self.current()['manifest']
            target = base.get('previous_snapshot')
            if not target:
                # First publication returns to the original immutable pack-backed database.
                if not base.get('previous_version'): raise Rejected('no_previous_snapshot')
                original = Path(os.environ.get('UC_BASE_DB', ROOT / 'data/uc_intelligence.sqlite'))
                if import_reviews.sha256_file(original) != base['previous_database_checksum']:
                    raise Rejected('rollback_checksum_failed')
                (self.root / 'active.json').unlink()
            else:
                path = self.root / 'snapshots' / target
                manifest = read(path / 'manifest.json')
                if import_reviews.sha256_file(path / 'reviews.sqlite') != manifest['database_checksum']:
                    raise Rejected('rollback_checksum_failed')
                write(self.root / 'active.json', {'snapshot': target})
            return self.receipt('publication', {'status': 'success', 'outcome': 'rolled_back',
                'dataset_version': self.current()['manifest']['dataset_version'], 'validation': 'checksum_verified'})

    def status(self):
        base = self.current()['manifest']
        collection = read(self.root / 'last_collection.json') if (self.root / 'last_collection.json').exists() else None
        publication = read(self.root / 'last_publication.json') if (self.root / 'last_publication.json').exists() else None
        validation = read(self.root / 'last_validation.json') if (self.root / 'last_validation.json').exists() else None
        pending = []
        published = self.records()
        observed = read(self.root / 'observed.json') if (self.root / 'observed.json').exists() else {}
        superseded = 0
        retired = read(self.root / 'retired_batches.json') if (self.root / 'retired_batches.json').exists() else []
        for path in (self.root / 'pending').glob('batch-*.json'):
            if path.name.endswith('.privacy.json'): continue
            b = read(path)
            if b['batch_id'] not in base.get('imported_batches', []) and b['batch_id'] not in retired:
                current_records = [r for r in b['records'] if observed.get(r['review_id']) == r['content_hash']]
                superseded_count = len(b['records']) - len(current_records)
                remaining = [r for r in current_records if published.get(r['review_id'],{}).get('content_hash') != r['content_hash']]
                state_path = self.root/'ai'/(b['batch_id']+'.state.json')
                classified = read(state_path).get('records',{}) if state_path.exists() else {}
                unclassified = sum(r['review_id'] not in classified for r in remaining)
                superseded += superseded_count
                pending.append({'batch_id': b['batch_id'], 'records': len(remaining), 'unclassified_records': unclassified,
                                'ready_to_publish': len(remaining)-unclassified, 'superseded_records': superseded_count, 'test_data': b['test_data'],
                                'privacy_review': (path.parent / (b['batch_id'] + '.privacy.json')).exists()})
        classification=read(self.root/'last_classification.json')if(self.root/'last_classification.json').exists()else None
        return {'dataset_version': base['dataset_version'], 'last_collection': collection,
            'classification':classification,'next_scheduled_run':None,'schedule_enabled':False,
            'last_execution': max([e for e in (publication, collection, validation, classification) if e], key=lambda e:e['timestamp'], default=None),
            'last_publication_attempt': publication, 'last_successful_publication': base.get('publication_timestamp'),
            'last_validation': validation,
            'new_review_count': (collection or {}).get('counts', {}).get('new'),
            'duplicate_count': (collection or {}).get('counts', {}).get('duplicates'),
            'pending_classification_count': sum(b['unclassified_records'] for b in pending),
            'pending_publication_count': sum(b['ready_to_publish'] for b in pending), 'pending_batches': pending,
            'superseded_pending_records': superseded,
            'validation_outcome': max([e for e in (publication, validation) if e], key=lambda e:e['timestamp'], default={}).get('validation', 'not_yet_executed'),
            'test_data': base.get('test_data', False), 'schedule': 'inactive; opt-in after acceptance',
            'sources': list(SOURCES), 'manual_stages': ['AI-input privacy approval', 'exception review', 'independent semantic QA', 'public-release privacy approval'],
            'automated_stages': ['collection', 'normalization', 'deduplication', 'privacy triage (not approval)', 'batched AI classification', 'batch validation', 'staged SQLite build', 'atomic private publication']}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, default=snapshots.pipeline_root())
    p.add_argument('--demo', action='store_true')
    p.add_argument('action', choices=['collect', 'import', 'rollback', 'status', 'approve-privacy', 'rebase-pending'])
    p.add_argument('--batch-id'); p.add_argument('--file'); p.add_argument('--reviewer'); p.add_argument('--note')
    a = p.parse_args(); pipe = Pipeline(a.root, demo=a.demo)
    try:
        if a.action == 'collect': result = pipe.collect_live()
        elif a.action == 'import': result = pipe.publish(a.batch_id, a.file)
        elif a.action == 'rollback': result = pipe.rollback()
        elif a.action == 'rebase-pending': result = pipe.rebase_pending()
        elif a.action == 'approve-privacy': result = pipe.approve_privacy(a.batch_id, a.reviewer or '', a.note or '')
        else: result = pipe.status()
        print(json.dumps(result, indent=2))
    except Exception as e:
        print(json.dumps({'status': 'failed', 'error': str(e) if isinstance(e, Rejected) else type(e).__name__}))
        return 1
    return 0


if __name__ == '__main__': sys.exit(main())
