"""Strict aggregate-only projection for release-bound public pipeline metadata.

No original texts, canonical IDs, batch IDs, private paths, headers or raw provider
errors are accepted into this projection. Public status is never called live.
"""
import re


def number(value):
    return value if type(value) is int and value >= 0 else 0


def code(value):
    return value if isinstance(value,str) and re.fullmatch(r'[a-z0-9_]{1,80}',value) else None


def timestamp(value):
    from datetime import datetime
    try:
        datetime.fromisoformat(value)
        return value
    except (ValueError,TypeError):return None


def project(pipe, manifest):
    from scripts.pending_operations import processing_counts
    from scripts.discovery_pipeline import read, now
    def receipt(name):
        path=pipe.root/('last_'+name+'.json')
        return read(path)if path.exists()else{}
    raw=receipt('collection')
    collection={'status':code(raw.get('status')),'outcome':code(raw.get('outcome')),
        'timestamp':timestamp(raw.get('timestamp')),
        'counts':{k:number(raw.get('counts',{}).get(k))for k in
            ('received','new','updated','duplicates','unchanged','already_pending','conflicts','rejected')},
        'source_outcomes':[{'source':r['source'],'status':code(r.get('status')),'received':number(r.get('received'))}
            for r in raw.get('source_outcomes',[])if r.get('source')in ('google_play','apple_app_store')]}
    raw=receipt('classification')
    classification={'status':code(raw.get('status')),'outcome':code(raw.get('outcome')),
        'timestamp':timestamp(raw.get('timestamp')),
        **{k:number(raw.get(k))for k in ('newly_classified','previously_classified','published_this_execution','model_requests','microbatches')},
        'human_validated':False}
    raw=receipt('publication')
    publication={'status':code(raw.get('status')),'outcome':code(raw.get('outcome')),
        'timestamp':timestamp(raw.get('timestamp')),'new_records':number(raw.get('new_records')),
        'updated_records':number(raw.get('updated_records')),'scope':'private_snapshot'}
    return {'format':'uc-pipeline-summary-v1','environment':'public','status_scope':'public_snapshot',
        'metadata_as_of':now(),'dataset_version':manifest['dataset_version'],
        'classified_record_count':manifest['total_review_records'],
        'source_private_version':pipe.current()['manifest']['dataset_version'],
        'public_snapshot_published_at':manifest['generated_at'],
        'privacy_policy':'uc-local-deid-v3','privacy_method':'automated_local_deidentification',
        'human_approval_claimed':False,'classification':classification,'last_collection':collection,
        'last_publication_attempt':publication,'outstanding_at_snapshot':processing_counts(pipe),
        'new_review_count':collection['counts']['new'],'duplicate_count':collection['counts']['duplicates'],
        'pending_classification_count':processing_counts(pipe)['awaiting_classification'],
        'pending_batches':[],'last_successful_publication':manifest['generated_at'],
        'validation_outcome':'sanitized_release_integrity_checked','test_data':False,
        'schedule':'Local owner-triggered collection; no cloud collection',
        'sources':['google_play','apple_app_store']}


def validate(summary, manifest):
    """Fail closed if a candidate projection gains a raw operational field."""
    fields={'format','environment','status_scope','metadata_as_of','dataset_version','classified_record_count',
        'source_private_version','public_snapshot_published_at','privacy_policy','privacy_method','human_approval_claimed',
        'classification','last_collection','last_publication_attempt','outstanding_at_snapshot','new_review_count',
        'duplicate_count','pending_classification_count','pending_batches','last_successful_publication',
        'validation_outcome','test_data','schedule','sources'}
    if set(summary)!=fields:raise ValueError('unsafe_pipeline_metadata_fields')
    if summary['dataset_version']!=manifest['dataset_version']or summary['classified_record_count']!=manifest['total_review_records']:
        raise ValueError('pipeline_summary_release_mismatch')
    fixed={'format':'uc-pipeline-summary-v1','environment':'public','status_scope':'public_snapshot',
        'privacy_policy':'uc-local-deid-v3','privacy_method':'automated_local_deidentification',
        'human_approval_claimed':False,'test_data':False,'pending_batches':[],
        'validation_outcome':'sanitized_release_integrity_checked',
        'schedule':'Local owner-triggered collection; no cloud collection','sources':['google_play','apple_app_store']}
    if any(summary[k]!=v for k,v in fixed.items()):raise ValueError('unsafe_pipeline_metadata_values')
    for k in ('metadata_as_of','public_snapshot_published_at','last_successful_publication'):
        if not timestamp(summary[k]):raise ValueError('invalid_pipeline_metadata_timestamp')
    if not re.fullmatch(r'uc-p6-[a-z0-9-]+',summary['source_private_version']):raise ValueError('invalid_pipeline_source_version')
    def counts(obj,keys):
        if set(obj)!=set(keys)or any(type(v)is not int or v<0 for v in obj.values()):raise ValueError('invalid_pipeline_metadata_counts')
    counts(summary['outstanding_at_snapshot'],('published','awaiting_classification','eligible_records','validation_exceptions',
        'privacy_exceptions','awaiting_screening','awaiting_publication','human_semantic_qa_pending'))
    for k in ('new_review_count','duplicate_count','pending_classification_count'):
        if type(summary[k])is not int or summary[k]<0:raise ValueError('invalid_pipeline_metadata_counts')
    def receipt(obj,numeric,extras=()):
        if set(obj)!=set(('status','outcome','timestamp',*numeric,*extras)):raise ValueError('unsafe_pipeline_metadata_receipt')
        for k in ('status','outcome'):
            if obj[k]is not None and code(obj[k])!=obj[k]:raise ValueError('unsafe_pipeline_metadata_status')
        if obj['timestamp']is not None and not timestamp(obj['timestamp']):raise ValueError('invalid_pipeline_metadata_timestamp')
        counts({k:obj[k]for k in numeric},numeric)
    receipt(summary['classification'],('newly_classified','previously_classified','published_this_execution','model_requests','microbatches'),('human_validated',))
    if summary['classification']['human_validated']is not False:raise ValueError('invalid_human_validation_claim')
    receipt(summary['last_publication_attempt'],('new_records','updated_records'),('scope',))
    if summary['last_publication_attempt']['scope']!='private_snapshot':raise ValueError('invalid_publication_scope')
    coll=summary['last_collection'];receipt(coll,(),('counts','source_outcomes'))
    counts(coll['counts'],('received','new','updated','duplicates','unchanged','already_pending','conflicts','rejected'))
    for row in coll['source_outcomes']:
        if set(row)!={'source','status','received'}or row['source']not in fixed['sources']or code(row['status'])!=row['status']:
            raise ValueError('invalid_pipeline_source_summary')
        counts({'received':row['received']},('received',))
    return summary
