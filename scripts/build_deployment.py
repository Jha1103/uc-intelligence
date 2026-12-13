"""Allowlist-only portable build context. NEVER copy the workspace wholesale."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from backend.public_release import verify

BACKEND_FILES = ('__init__.py','api.py','queries.py','explorer.py','chatbot.py',
    'research.py','answer_quality.py','gemini_client.py','privacy.py','snapshots.py',
    'public_release.py','public_limits.py','shared_limits.py','evidence_coverage.py','deidentification.py','evaluator.py','pipeline_metadata.py','source_research.py','reference_evaluation.py','research_catalog.py','corpus_research.py','golden_explorer.py','home_assist.py','home_assist_catalogue.json')
FRONTEND_FILES = ('index.html','styles.css','app.js','explorer.js','pipeline.js','golden.js','home-assist.html','home-assist.css','home-assist.js')
HOME_ASSIST_ASSETS = ('ac.svg','deep-clean.svg','fan.svg','leaking-tap-example.jpg','pest.svg','sofa.svg','switch.svg','tap.svg')


def build(release, output, n8n_lock=None, supplement=None, evaluation=None, golden_set=None):
    release=Path(release);m=verify(release);out=Path(output)
    # Retain the accepted research by default for every publication path. A
    # missing payload is a hard error, never a silently downgraded public build.
    supplement = Path(supplement) if supplement else (release if (release/'supplement.sqlite').exists() else ROOT/'dist/github/uc-intelligence/release')
    evaluation = Path(evaluation) if evaluation else ROOT/'dist/github/uc-intelligence/resources/classification_evaluation.json'
    if not (supplement/'supplement_manifest.json').is_file() or not evaluation.is_file():
        raise ValueError('complete_research_payload_required')
    out.mkdir(parents=True,exist_ok=False)
    for directory,names in (('backend',BACKEND_FILES),('frontend',FRONTEND_FILES)):
        (out/directory).mkdir()
        for name in names:
            p=ROOT/directory/name
            if p.is_symlink():raise ValueError('deployment_symlink_rejected')
            shutil.copyfile(p,out/directory/name)
    (out/'frontend/assets').mkdir()
    for name in HOME_ASSIST_ASSETS:
        p=ROOT/'frontend/assets'/name
        if p.is_symlink():raise ValueError('deployment_symlink_rejected')
        shutil.copyfile(p,out/'frontend/assets'/name)
    (out/'scripts').mkdir()
    for name in ('import_reviews.py','discovery_pipeline.py','pipeline_service.py','pipeline_demo.py','evaluator_worker.py','ai_classifier.py','classification_contract.py','pending_operations.py','publish_eligible.py','release_source_research.py'):
        shutil.copyfile(ROOT/'scripts'/name,out/'scripts'/name)
    (out/'workflows').mkdir()
    for name in ('collection.json','publication.json','classification.json','discovery.json'):shutil.copyfile(ROOT/'workflows'/name,out/'workflows'/name)
    resources=out/'resources';resources.mkdir()
    for name in ('codebook.json','classification_schema.json'):shutil.copyfile(ROOT/'UC_Research_Pack'/name,resources/name)
    metadata={'dataset_version':m['dataset_version'],'codebook_version':json.loads((resources/'codebook.json').read_text())['codebook_version'],
        'count_unit':'Distinct classified review records, not unique customers.', 'limitations':m['limitations']}
    (resources/'metadata.json').write_text(json.dumps(metadata,indent=2)+'\n')
    # A release-bound projection is captured by the owner before the build, never
    # an unrelated historical collection or a live private operation journal.
    summary_path=release/'pipeline_summary.json'
    summary=json.loads(summary_path.read_text())if summary_path.exists()else{
        'format':'uc-pipeline-summary-v1','environment':'public','status_scope':'public_snapshot',
        'dataset_version':m['dataset_version'],'classified_record_count':m['total_review_records'],
        'public_snapshot_published_at':m['generated_at'],'metadata_available':False}
    if summary['dataset_version']!=m['dataset_version']:raise ValueError('pipeline_summary_release_mismatch')
    if summary_path.exists():
        from backend.pipeline_metadata import validate
        validate(summary,m)
    (resources/'workflow_evidence.json').write_text(json.dumps(summary,indent=2)+'\n')
    if evaluation:
        from backend.reference_evaluation import load as load_evaluation
        load_evaluation(evaluation)
        shutil.copyfile(evaluation,resources/'classification_evaluation.json')
    golden_set = Path(golden_set) if golden_set else ROOT/'dist/github/uc-intelligence/resources/golden_set.json'
    if golden_set.is_file():
        from backend.golden_explorer import load as load_golden
        load_golden(golden_set)
        shutil.copyfile(golden_set,resources/'golden_set.json')
    (out/'release').mkdir()
    for name in ('reviews.sqlite','manifest.json'):shutil.copyfile(release/name,out/'release'/name)
    if supplement:
        from scripts.release_source_research import verify as verify_supplement
        verify_supplement(supplement)
        for name in ('supplement.sqlite', 'supplement_manifest.json'):
            shutil.copyfile(Path(supplement)/name,out/'release'/name)
        (out/'release/supplement.sqlite').chmod(0o444)
    schema=json.loads((resources/'classification_schema.json').read_text());record={}
    for key,prop in schema['properties'].items():
        kind=prop.get('type')
        if 'enum'in prop:record[key]='unknown'if'unknown'in prop['enum']else prop['enum'][0]
        elif kind=='array':record[key]=[]
        elif kind=='boolean':record[key]=False
        elif kind=='integer':record[key]=0
        elif kind=='number':record[key]=1
        elif isinstance(kind,list)and'null'in kind:record[key]=None
        else:record[key]=''
    from hashlib import sha256
    text='SYNTHETIC TEST DATA: baseline fixture for the isolated discovery demonstration.'
    record.update(review_id='uc_'+sha256(b'synthetic-demo-seed').hexdigest()[:24],content_hash=sha256(text.encode()).hexdigest(),review_text=text,
        source='google_play',source_review_id='synthetic-seed',review_date='2026-12-01T00:00:00+00:00',collected_at='2026-12-01T00:00:00+00:00',rating=5,
        dataset_version='uc-demo-seed-v1',classification_version=metadata['codebook_version'],classification_method='chatgpt_semantic',classification_status='provisional',
        classification_reason='SYNTHETIC preclassified fixture; not live AI classification or human validation.',analysis_status='classified',source_analysis_status='synthetic_fixture',
        human_reviewed=False,requires_human_review=True,evidence_excerpt=text,evidence=[{'field':'other','label':'synthetic_fixture','excerpt':text,'method':'chatgpt_semantic'}])
    seed=resources/'demo_seed';seed.mkdir()
    for name in ('raw_reviews.jsonl','classified_reviews.jsonl'):(seed/name).write_text(json.dumps(record)+'\n')
    shutil.copyfile(resources/'classification_schema.json',seed/'classification_schema.json')
    from scripts.import_reviews import sha256_file
    contract={'dataset_version':'uc-demo-seed-v1','classification_version':metadata['codebook_version'],
        'raw_export_sha256':sha256_file(seed/'raw_reviews.jsonl'),'classified_jsonl_sha256':sha256_file(seed/'classified_reviews.jsonl'),
        'unique_review_ids':1,'missing_review_ids':[],'sources':{'google_play':1},'exact_excerpt_checks_passed':2,'hypothesis_excerpt_checks_passed':0}
    (seed/'classification_manifest.json').write_text(json.dumps(contract))
    p=subprocess.run([sys.executable,str(ROOT/'scripts/import_reviews.py'),'--pack',str(seed),'--db',str(seed/'reviews.sqlite'),'--report',str(seed/'validation.json')],capture_output=True,text=True)
    if p.returncode:raise RuntimeError('synthetic_seed_import_failed')
    (out/'deploy').mkdir()
    # Do not ship the suspended paid Render blueprint.
    for name in ('Dockerfile','serve.py','demo.html','demo.js','demo.css','vercel_app.py'):
        shutil.copyfile(ROOT/'deploy'/name,out/'deploy'/name)
    shutil.copyfile(ROOT/'deploy/vercel.json',out/'vercel.json')
    (out/'main.py').write_text('"""Vercel FastAPI entrypoint; generated allowlist package only."""\nfrom deploy.vercel_app import app\n')
    (out/'.python-version').write_text('3.14\n')
    shutil.copyfile(ROOT/'deploy/README.md',out/'README.md')
    (out/'.gitignore').write_text('*\n!*/\n!*.py\n!frontend/*.html\n!frontend/*.css\n!frontend/*.js\n!deploy/Dockerfile\n!deploy/demo.*\n!resources/*.json\n!resources/demo_seed/*\n!release/reviews.sqlite\n!release/manifest.json\n!workflows/*.json\n!n8n/package*.json\n!pyproject.toml\n!uv.lock\n!vercel.json\n!.python-version\n!.gitignore\n!.dockerignore\n!README.md\n!.vercelignore\n__pycache__/\n.venv/\n.env*\n*.env\nstate/\ndata/\nreports/\n.git/\n.vercel/\nnode_modules/\n')
    (out/'.dockerignore').write_text('*\n!backend/\n!backend/*.py\n!frontend/\n!frontend/*\n!frontend/assets/\n!frontend/assets/*\n!scripts/\n!scripts/*.py\n!resources/\n!resources/**\n!release/\n!release/*\n!deploy/\n!deploy/*\n!workflows/\n!workflows/*.json\n!n8n/\n!n8n/package*.json\n!pyproject.toml\n!uv.lock\n')
    (out/'.vercelignore').write_text('.git\n.venv\n__pycache__\nn8n\nworkflows\nstate\ndata\nreports\n.env*\n*.env\n')
    for name in ('pyproject.toml','uv.lock'):shutil.copyfile(ROOT/name,out/name)
    (out/'n8n').mkdir()
    if n8n_lock:
        p=Path(n8n_lock)
        for name in ('package.json','package-lock.json'):shutil.copyfile(p/name,out/'n8n'/name)
    else:raise ValueError('existing_n8n_lock_directory_required')
    # Audit before any git operation. No raw exports (even synthetic) are needed.
    for name in ('raw_reviews.jsonl','classification_manifest.json','validation.json'):
        (seed/name).unlink(missing_ok=True)
    paths=audit(out)
    (out/'.gitignore').write_text('# Generated exact deployment allowlist. Never git add the private workspace.\n*\n!*/\n'+'\n'.join('!/'+name for name in paths)+'\n')
    print(json.dumps({'package':str(out),'release_version':m['dataset_version'],'approved_text_records':m['approved_text_records'],'synthetic_demo_seed_records':1}))


def audit(out):
    import re
    out=Path(out);verify(out/'release')
    if not (out/'release/supplement_manifest.json').is_file() or not (out/'resources/classification_evaluation.json').is_file():
        raise ValueError('complete_research_payload_required')
    allowed={f'backend/{name}'for name in BACKEND_FILES}|{f'frontend/{name}'for name in FRONTEND_FILES}
    allowed|={f'frontend/assets/{name}'for name in HOME_ASSIST_ASSETS}
    allowed|={f'scripts/{name}'for name in ('import_reviews.py','discovery_pipeline.py','pipeline_service.py','pipeline_demo.py','evaluator_worker.py','ai_classifier.py','classification_contract.py','pending_operations.py','publish_eligible.py','release_source_research.py')}
    allowed|={f'workflows/{name}.json'for name in ('collection','publication','classification','discovery')}
    allowed|={f'deploy/{name}'for name in ('Dockerfile','serve.py','demo.html','demo.js','demo.css','vercel_app.py')}
    allowed|={f'resources/{name}.json'for name in ('codebook','classification_schema','metadata','workflow_evidence')}
    if (out/'resources/classification_evaluation.json').exists():
        from backend.reference_evaluation import load as load_evaluation
        load_evaluation(out/'resources/classification_evaluation.json')
        allowed.add('resources/classification_evaluation.json')
    if (out/'resources/golden_set.json').exists():
        from backend.golden_explorer import load as load_golden
        load_golden(out/'resources/golden_set.json')
        allowed.add('resources/golden_set.json')
    allowed|={f'resources/demo_seed/{name}'for name in ('classified_reviews.jsonl','classification_schema.json','reviews.sqlite')}
    allowed|={'release/reviews.sqlite','release/manifest.json','pyproject.toml','uv.lock','n8n/package.json','n8n/package-lock.json','main.py','vercel.json','.python-version','.gitignore','.dockerignore','.vercelignore','README.md'}
    if (out/'release/supplement.sqlite').exists() or (out/'release/supplement_manifest.json').exists():
        from scripts.release_source_research import verify as verify_supplement
        verify_supplement(out/'release')
        allowed|={'release/supplement.sqlite','release/supplement_manifest.json'}
    paths={str(p.relative_to(out))for p in out.rglob('*')if p.is_file()and '.git'not in p.relative_to(out).parts}
    if paths!=allowed:raise ValueError('deployment_allowlist_mismatch')
    secret=re.compile(rb'AIza[0-9A-Za-z_-]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')
    for name in paths:
        p=out/name
        if p.is_symlink()or secret.search(p.read_bytes()):raise ValueError('unsafe_deployment_file')
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(f'file:{out}/resources/demo_seed/reviews.sqlite?mode=ro',uri=True))as c:
        if c.execute("SELECT COUNT(*) FROM reviews WHERE review_text NOT LIKE 'SYNTHETIC TEST DATA:%'").fetchone()[0]:raise ValueError('unsafe_demo_seed')
    for line in (out/'resources/demo_seed/classified_reviews.jsonl').read_text().splitlines():
        if not json.loads(line)['review_text'].startswith('SYNTHETIC TEST DATA:'):raise ValueError('unsafe_demo_text')
    return sorted(paths)


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--release',type=Path,required=True);p.add_argument('--output',type=Path,required=True);p.add_argument('--n8n-lock',type=Path,required=True);p.add_argument('--supplement',type=Path);p.add_argument('--evaluation',type=Path);p.add_argument('--golden-set',type=Path)
    a=p.parse_args();build(a.release,a.output,a.n8n_lock,a.supplement,a.evaluation,a.golden_set)