"""Bounded fixed-workflow runner. Only synthetic inputs; actual n8n CLI required."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))


def run(root):
    from scripts.discovery_pipeline import Pipeline,write
    from scripts.pipeline_demo import fixture_rows
    from scripts.ai_classifier import approve_inputs
    from scripts.pipeline_service import create_app
    from backend import queries
    import socket
    import uvicorn
    root=Path(root);pipe=Pipeline(root/'dataset',demo=True);rows=fixture_rows()
    # Serving/evaluation must use a separate synthetic seed, never production data.
    import sqlite3
    with contextlib.closing(sqlite3.connect('file:'+os.environ['UC_BASE_DB']+'?mode=ro',uri=True))as db:
        if db.execute("SELECT COUNT(*) FROM reviews WHERE review_text NOT LIKE 'SYNTHETIC TEST DATA:%'").fetchone()[0]or db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0]>100:
            raise RuntimeError('isolated_synthetic_baseline_required')
    write(pipe.root/'demo_collection.json',{'test_data':True,'records':rows+[rows[0]]})
    token=secrets.token_urlsafe(40)
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(create_app(pipe.root,token,demo=True),log_level='error',access_log=False))
    thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
    deadline=time.monotonic()+10
    while not server.started:
        if time.monotonic()>deadline:raise RuntimeError('demo_control_unavailable')
        time.sleep(.02)
    env={k:v for k,v in os.environ.items()if k in ('PATH','UC_CONTRACTS_DIR','UC_BASE_DB','UC_BASE_RECORDS','UC_DEMO_TEMPLATE')}
    env.update(HOME=str(root),N8N_USER_FOLDER=str(root/'n8n'),N8N_ENCRYPTION_KEY=secrets.token_hex(32),
        N8N_DIAGNOSTICS_ENABLED='false',N8N_VERSION_NOTIFICATIONS_ENABLED='false',N8N_TEMPLATES_ENABLED='false',
        N8N_BLOCK_ENV_ACCESS_IN_NODE='false',N8N_RUNNERS_ENABLED='false',N8N_LOG_LEVEL='info',
        UC_PIPELINE_URL=f'http://127.0.0.1:{port}',UC_PIPELINE_TOKEN=token)
    with socket.socket()as broker:
        broker.bind(('127.0.0.1',0));env['N8N_RUNNERS_BROKER_PORT']=str(broker.getsockname()[1])
    binary=os.environ.get('N8N_BIN','/opt/n8n/node_modules/.bin/n8n')
    def cli(args,extra=None):
        p=subprocess.run([binary,*args],env={**env,**(extra or {})},capture_output=True,text=True,timeout=300)
        if p.returncode:raise RuntimeError('n8n_execution_failed')
        return p.stdout
    def execute(name,extra=None):
        raw=cli(['execute','--id='+name,'--rawOutput'],extra)
        decoder=json.JSONDecoder()
        for i,char in enumerate(raw):
            if char!='{':continue
            try:data,_=decoder.raw_decode(raw[i:])
            except json.JSONDecodeError:continue
            if isinstance(data,dict)and'data'in data:
                result=data['data'].get('resultData',{})
                if result.get('error'):raise RuntimeError('n8n_node_failed')
                nodes=list(result.get('runData',{}))
                if len(nodes)<3:raise RuntimeError('n8n_stages_not_executed')
                return nodes
        raise RuntimeError('n8n_execution_not_verified')
    try:
        version=cli(['--version']).strip()
        workflow_ids={name:json.loads((ROOT/'workflows'/name).read_text())['id']for name in ('collection.json','publication.json','classification.json','discovery.json')}
        for name in workflow_ids:cli(['import:workflow','--input='+str(ROOT/'workflows'/name)])
        nodes_a=execute(workflow_ids['collection.json']);collection=pipe.status()['last_collection'];bid=collection['batch_id']
        batch=pipe.batch(bid)
        entries=[{'review_id':r['review_id'],'content_hash':r['content_hash'],'approved_text':r['review_text'],
            'sensitive_review_completed':True,'unresolved_findings':[],'resolutions':{'possible_name':'false_positive'}}for r in batch['records']]
        approve_inputs(pipe,bid,entries,'Predefined synthetic fixture only; NOT customer privacy or label validation',synthetic=True)
        extra={'UC_BATCH_ID':bid}
        nodes_b=execute(workflow_ids['classification.json'],extra);publication=pipe.status()['last_publication_attempt']
        classification=json.loads((pipe.root/'last_classification.json').read_text())
        if classification['status']!='schema_validated':
            write(root/'result.json',{'status':'blocked','actual_n8n_execution':True,'actual_model_requests':classification.get('model_requests',0),
                'classification':classification,'synthetic_test_data':True,'input_records':rows+[rows[0]],'collection_counts':collection['counts'],
                'publication':'withheld_incomplete_classification','executed_nodes':nodes_b,'preclassified_substitution':False})
            return
        before=queries.dataset_version(os.environ['UC_BASE_DB']);after=queries.dataset_version(pipe.current()['db'])
        ids=queries.full_text_search('"Pipeline canary"',db_path=pipe.current()['db'])['review_ids']
        records=[queries.get_review(rid,pipe.current()['db'])for rid in ids]
        execute(workflow_ids['classification.json'],extra)
        repeated=json.loads((pipe.root/'last_classification.json').read_text()).get('model_requests')==0
        execute(workflow_ids['collection.json']);no_change=pipe.status()['last_collection']['outcome']=='no_change'
        if len(records)!=2 or not repeated or not no_change or before==after:raise RuntimeError('demo_acceptance_failed')
        result={'status':'success','synthetic_test_data':True,'actual_n8n_execution':True,'n8n_version':version,
            'input_records':rows+[rows[0]],'collection_counts':collection['counts'],'executed_nodes':{'collection':nodes_a,'publication':nodes_b},
            'manual_boundary':'Predefined synthetic inputs cleared for AI processing; labels come from the actual model, never a preclassified substitute. No actual human label validation. Public release remains separately gated.',
            'actual_model_requests':classification['model_requests'],'model':classification['model'],'provider':classification['provider'],'preclassified_substitution':False,
            'validation':'passed','previous_dataset_version':before,'dataset_version':after,
            'total_review_records':queries.count_reviews(db_path=pipe.current()['db']),'new_records':publication['new_records'],
            'retrieved_new_evidence':[{'public_test_id':r['review_id'],'text':r['review_text'],'source':r['source']}for r in records],
            'reimport_idempotent':repeated,'repeat_collection_no_change':no_change,'external_scraping_exposed':False}
        write(root/'result.json',result)
    finally:server.should_exit=True;thread.join(timeout=5);sock.close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--root',type=Path,required=True);a=p.parse_args()
    try:run(a.root)
    except Exception:
        # Never return subprocess output, paths, stack traces, headers or environment.
        (a.root/'result.json').write_text(json.dumps({'status':'failed','error':'controlled_n8n_execution_failed'}));sys.exit(1)
