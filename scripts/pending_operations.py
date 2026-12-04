"""Bounded adapters over the existing classifier and validated private importer.

No source collector, classifier, privacy policy or publication engine lives here.
The regular n8n editor invokes these adapters without selecting batch IDs.
"""
import contextlib
import fcntl
import time
import os

from scripts.discovery_pipeline import Rejected, read, now


@contextlib.contextmanager
def operation(pipe):
    with (pipe.root / 'pending-operations.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Rejected('pending_operation_already_running') from None
        yield


def inventory(pipe):
    published = pipe.records()
    observed = read(pipe.root / 'observed.json') if (pipe.root / 'observed.json').exists() else {}
    manifest = pipe.current()['manifest']
    retired = read(pipe.root / 'retired_batches.json') if (pipe.root / 'retired_batches.json').exists() else []
    rows = []
    for path in (pipe.root / 'pending').glob('batch-*.json'):
        if path.name.endswith('.privacy.json'):
            continue
        batch = read(path)
        bid = batch['batch_id']
        if bid in manifest.get('imported_batches', []) or bid in retired:
            continue
        statefile = pipe.root / 'ai' / (bid + '.state.json')
        state = read(statefile) if statefile.exists() else {}
        ap = pipe.root / 'ai' / (bid + '.inputs.json')
        approval = read(ap).get('records', {}) if ap.exists() else None
        current = [r for r in batch['records']
                   if observed.get(r['review_id']) == r['content_hash']
                   and published.get(r['review_id'], {}).get('content_hash') != r['content_hash']]
        unclassified = [r for r in current if r['review_id'] not in state.get('records', {})]
        eligible = [r for r in unclassified if approval is not None and r['review_id'] in approval]
        fresh = [r for r in eligible if r['review_id'] not in state.get('exceptions', {})]
        rows.append({'batch_id': bid, 'collection_timestamp': batch['collection_timestamp'],
                     'remaining_records': len(current), 'unclassified_records': len(unclassified),
                     'eligible_unclassified': len(eligible), 'untried_eligible': len(fresh),
                     'needs_screening': approval is None and bool(unclassified),
                     'privacy_withheld': len(unclassified) - len(eligible) if approval is not None else 0,
                     'ready_to_publish': sum(r['review_id'] in state.get('records', {}) for r in current),
                     'quota_pause_until': state.get('quota_pause_until', 0),
                     'provider_retry_until': state.get('provider_retry_until', 0)})
    return sorted(rows, key=lambda r: (r['collection_timestamp'], r['batch_id']))


def _classify_once(pipe, batch_id=None, *, deadline=None):
    from scripts.ai_classifier import run, screen_automated
    with contextlib.nullcontext():
        rows = inventory(pipe)
        if batch_id:
            pipe.batch(batch_id)  # Reject an invalid explicit ID, never silently substitute.
            rows = [r for r in rows if r['batch_id'] == batch_id]
        if not any(r['unclassified_records'] for r in rows):
            return {'status': 'no_pending_records', 'model_requests': 0, 'file': None, 'timestamp': now()}
        # A physical provider's quota/backoff applies across parent batches, not just
        # to whichever batch happened to hit it. No counter or cooldown is reset.
        all_rows = inventory(pipe)
        quota = max((r['quota_pause_until'] for r in all_rows), default=0)
        backoff = max((r['provider_retry_until'] for r in all_rows), default=0)
        if max(quota, backoff) > time.time():
            return {'status': 'paused_quota' if quota > time.time() else 'paused_provider_backoff',
                    'retry_not_before': max(quota, backoff), 'model_requests': 0, 'file': None, 'timestamp': now()}
        screenings, blocked = [], []
        for row in rows:
            if row['needs_screening'] and not pipe.demo:
                try:
                    screenings.append({'batch_id': row['batch_id'], **screen_automated(pipe, row['batch_id'])})
                except Rejected as error:
                    blocked.append({'batch_id': row['batch_id'], 'reason': str(error)})
        rows = inventory(pipe)
        if batch_id:
            rows = [r for r in rows if r['batch_id'] == batch_id]
        # Fresh eligible work must not starve behind a privacy-only batch or records
        # whose previous model outputs failed validation. One bounded classifier run.
        candidates = [r for r in rows if r['untried_eligible']]
        candidates.sort(key=lambda r: (not bool(r['untried_eligible']), r['collection_timestamp'], r['batch_id']))
        if not candidates:
            return {'status': 'completed_with_exceptions', 'model_requests': 0, 'file': None,
                    'screenings': screenings, 'blocked_batches': blocked, 'timestamp': now()}
        bid = candidates[0]['batch_id']
        try:
            result = run(pipe, bid, skip_exceptions=True, deadline=deadline, microbatch=True)
        except Rejected as error:
            result = {'status': 'blocked', 'reason': str(error), 'batch_id': bid,
                      'model_requests': 0, 'file': None, 'timestamp': now()}
        return {**result, 'screenings': screenings, 'selection': 'automatic_eligible_pending',
                'blocked_batches': blocked, 'publication': 'separate_validated_private_step'}


def publish_pending(pipe, batch_id=None):
    with operation(pipe):return _publish_pending(pipe,batch_id)


def _publish_pending(pipe, batch_id=None):
    from scripts.publish_eligible import publish_eligible
    with contextlib.nullcontext():
        results, blocked = [], []
        if batch_id:
            pipe.batch(batch_id)
        for row in inventory(pipe):
            bid = row['batch_id']
            if batch_id and bid != batch_id or not row['ready_to_publish']:
                continue
            try:
                result = publish_eligible(pipe, bid)
                pipe.receipt('validation', {'status': 'success', 'validation': 'passed',
                                           'batch_id': bid, 'scope': 'completed eligible subset'})
                results.append(result)
            except Rejected as error:
                blocked.append({'batch_id': bid, 'reason': str(error)})
        # Also retain the original manually supplied inbox contract. Discover files
        # automatically, but never relax its full-batch validation or provenance.
        manifest = pipe.current()['manifest']
        for path in sorted((pipe.root / 'inbox').glob('*.json')):
            try:
                payload = read(path)
                if not isinstance(payload, dict):
                    raise Rejected('invalid_inbox_payload')
                bid = payload.get('batch_id')
                if not bid or bid in manifest.get('imported_batches', []) or batch_id and bid != batch_id:
                    continue
                # Automated state uses the lineage-bound adapter above. Never try a
                # stale whole-parent envelope against already imported child records.
                if (pipe.root / 'ai' / (bid + '.state.json')).exists():
                    continue
                result = pipe.publish(bid, path.name)
                results.append(result)
                manifest = pipe.current()['manifest']
            except (Rejected, ValueError, KeyError) as error:
                blocked.append({'file': path.name, 'reason': str(error) if isinstance(error, Rejected) else 'invalid_inbox_payload'})
        return {'status': 'partial' if blocked and results else 'blocked' if blocked else 'success',
                'outcome': 'published_eligible' if results else 'no_unpublished_eligible_records',
                'new_records': sum(r.get('new_records', 0) for r in results),
                'updated_records': sum(r.get('updated_records', 0) for r in results),
                'publications': results, 'blocked_batches': blocked,
                'dataset_version': pipe.current()['manifest']['dataset_version'],
                'public_deployment': 'unchanged_private_publication_only', 'timestamp': now()}


def processing_counts(pipe):
    rows=inventory(pipe)
    published=pipe.records()
    return {'published':len(published),
        'awaiting_classification':sum(r['unclassified_records']for r in rows),
        'eligible_records':sum(r['untried_eligible']for r in rows),
        'validation_exceptions':sum(r['eligible_unclassified']-r['untried_eligible']for r in rows),
        'privacy_exceptions':sum(r['privacy_withheld']for r in rows),
        'awaiting_screening':sum(r['unclassified_records']for r in rows if r['needs_screening']),
        'awaiting_publication':sum(r['ready_to_publish']for r in rows),
        'human_semantic_qa_pending':sum(not r.get('human_reviewed',False)for r in published.values())}


def classify_pending(pipe, batch_id=None):
    """One user action drains fresh eligible work within the unchanged daily budget.

    Each classifier invocation is ONE micro-batch; successes, failures and validated
    publication are durable before selecting the next parent. Permanent validation
    and privacy exceptions are never retried by this automatic processing action.
    """
    from scripts.discovery_pipeline import write
    with operation(pipe):
        start=time.monotonic()
        seconds=max(10,min(240,float(os.environ.get('UC_PROCESS_MAX_SECONDS','180'))))
        limit=max(1,min(20,int(os.environ.get('UC_PROCESS_MAX_MICROBATCHES','20'))))
        deadline=start+seconds
        before=processing_counts(pipe)
        result={'status':'running','started_at':now(),'timestamp':now(),'newly_classified':0,
            'previously_classified':before['published']+before['awaiting_publication'],
            'published_this_execution':0,'model_requests':0,'microbatches':0,'runs':[],
            'publications':[],'file':None,'before':before,'counts':before,
            'limits':{'seconds':seconds,'microbatches':limit,'daily_budget_unchanged':True}}
        def persist():
            result['timestamp']=now();result['counts']=processing_counts(pipe)
            result['ai_classified']=result['newly_classified']
            result['schema_validated']=result['newly_classified']
            result['current_execution']={'newly_classified':result['newly_classified'],
                'published':result['published_this_execution'],'model_requests':result['model_requests'],
                'microbatches':result['microbatches'],
                'new_validation_exceptions':max(0,result['counts']['validation_exceptions']-before['validation_exceptions'])}
            result['elapsed_seconds']=round(time.monotonic()-start,2)
            write(pipe.root/'processing_progress.json',result)
            write(pipe.root/'last_classification.json',result)
        def publish():
            pub=_publish_pending(pipe,batch_id)
            result['published_this_execution']+=pub['new_records']+pub['updated_records']
            result['publications'].extend(pub['publications'])
            if pub['blocked_batches']:result['publication_errors']=pub['blocked_batches']
        if batch_id:pipe.batch(batch_id)
        persist();publish();persist()
        for _ in range(limit):
            if time.monotonic()+5>=deadline:
                result['status']='paused_execution_limit';break
            old=processing_counts(pipe)
            step=_classify_once(pipe,batch_id,deadline=deadline)
            result['runs'].append(step)
            calls=step.get('model_requests',0)
            result['model_requests']+=calls
            result['microbatches']+=bool(calls)
            # Count durable successes rather than interpreting cumulative parent totals.
            after=processing_counts(pipe)
            newly=max(0,after['awaiting_publication']-old['awaiting_publication'])
            result['newly_classified']+=newly
            persist();publish();persist()
            state=step['status']
            if state.startswith('paused')or state in ('failed_provider','blocked'):
                result['status']='paused_provider'if state=='failed_provider'else state
                for key in ('reason','provider_error','retry_not_before'):
                    if key in step:result[key]=step[key]
                break
            remaining=result['counts']
            if not remaining['eligible_records']and not remaining['awaiting_screening']:
                result['status']='completed_with_exceptions'if remaining['awaiting_classification']else'completed'
                if not before['awaiting_classification']:result['status']='no_pending_records'
                break
            if not calls and not newly:
                result['status']='no_further_progress';break
        else:result['status']='paused_execution_limit'
        result['outcome']='partial_success'if result['newly_classified']and result['counts']['awaiting_classification']else'success'if result['newly_classified']else'full_failure'if result['status']in ('paused_provider','blocked')else'no_new_classifications'
        result['selection']='automatic_fresh_eligible_pending'
        result['public_deployment']='unchanged_private_publication_only'
        persist()
        return result
