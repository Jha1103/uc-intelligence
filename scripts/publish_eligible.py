"""Create a lineage-bound child handoff for completed eligible records only.

An adapter to existing checksum, schema, excerpt, provenance and atomic importer
gates, not a partial-validation bypass. Unfinished parent records/receipts remain
untouched. No model calls, collection, relabeling or public deployment here.
"""
import argparse
import copy
import fcntl
import json
from pathlib import Path
import sys
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from scripts.discovery_pipeline import Pipeline,read,write,Rejected,now
from scripts.ai_classifier import approved_inputs,approval_path,PROMPT_VERSION
from scripts.import_reviews import sha256_file


def publish_eligible(pipe,bid):
    # Classifier and publisher must not observe a half-written parent state, nor
    # create duplicate children from simultaneous eligible-publication requests.
    with (pipe.root/'ai-classifier.lock').open('a')as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise Rejected('classification_or_publication_already_running')from None
        return _publish_eligible(pipe,bid)


def _publish_eligible(pipe,bid):
    parent=pipe.batch(bid);state=read(pipe.root/'ai'/(bid+'.state.json'))
    approval=approved_inputs(pipe,parent);published=pipe.records()
    originals={r['review_id']:r for r in parent['records']}
    observed=read(pipe.root/'observed.json')
    records=[r for rid,r in state['records'].items()if published.get(rid)!=r
        and published.get(rid,{}).get('content_hash')!=r['content_hash']
        and observed.get(rid)==r['content_hash']]
    if not records:return {'status':'success','outcome':'no_unpublished_eligible_records','parent_batch_id':bid,'new_records':0,'updated_records':0}
    ids={r['review_id']for r in records}
    if any(rid not in approval['records']for rid in ids):raise Rejected('eligible_records_require_bound_privacy_inputs')
    prov={'method':'automated_batched_ai','classified_at':state['last_run']['timestamp'],'human_validated':False,
        'test_fixture':pipe.demo,'provider':state['last_run']['provider'],'model':state['last_run']['model'],
        'prompt_version':PROMPT_VERSION,'codebook_version':parent['codebook_version'],
        'input_approval_sha256':state['input_approval_sha256'],
        'record_provenance':{rid:state['record_provenance'][rid]for rid in ids}}
    payload={'batch_id':bid,'schema_version':parent['schema_version'],'codebook_version':parent['codebook_version'],
        'records':records,'provenance':prov}
    with pipe.lock():
        # Validate every selected record AGAINST ITS ORIGINAL parent-bound receipts.
        pipe.validate({**parent,'records':[originals[rid]for rid in ids]},payload,published)
        child_id='batch-'+uuid.uuid4().hex
        child={**copy.deepcopy(parent),'batch_id':child_id,'records':[originals[r['review_id']]for r in records],
            'parent_batch_id':bid,'parent_batch_sha256':sha256_file(pipe.root/'pending'/(bid+'.json')),
            'parent_state_sha256':sha256_file(pipe.root/'ai'/(bid+'.state.json')),'eligible_handoff_at':now(),
            'scope':'Only completed validated records. All remaining parent records remain private and resumable.'}
        write(pipe.root/'pending'/(child_id+'.json'),child)
        child_hash=sha256_file(pipe.root/'pending'/(child_id+'.json'))
        child_approval={**approval,'batch_id':child_id,'batch_sha256':child_hash,
            'records':{rid:approval['records'][rid]for rid in ids},'parent_batch_id':bid,
            'parent_input_approval_sha256':sha256_file(approval_path(pipe,bid))}
        write(approval_path(pipe,child_id),child_approval)
        privacy=read(pipe.root/'pending'/(bid+'.privacy.json'))
        write(pipe.root/'pending'/(child_id+'.privacy.json'),{**privacy,'batch_id':child_id,'batch_sha256':child_hash,'parent_batch_id':bid})
        payload['batch_id']=child_id
        payload['provenance']={**prov,'input_approval_sha256':sha256_file(approval_path(pipe,child_id)),
            'parent_batch_id':bid,'parent_input_approval_sha256':state['input_approval_sha256'],
            'scope':'Original successful classifications preserved byte-for-byte; subset envelope only.'}
        pipe.validate(child,payload,published)
        filename=child_id+'.ai.classified.json';write(pipe.root/'inbox'/filename,payload)
    result=pipe.publish(child_id,filename)
    return {**result,'parent_batch_id':bid,'eligible_records':len(records),
        'parent_remaining':len(parent['records'])-len(state['records']),'public_deployment':'unchanged_until_separate_sanitized_publish'}


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path);p.add_argument('--batch-id',required=True);args=p.parse_args()
    print(json.dumps(publish_eligible(Pipeline(args.root),args.batch_id)))
