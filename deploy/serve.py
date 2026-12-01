"""Portable entry point. No MacBook paths, source collectors, private pack or logs."""
import io
import json
import os
from pathlib import Path
import sys
import zipfile

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('UC_CONTRACTS_DIR',str(ROOT/'resources'))
os.environ.setdefault('UC_RESEARCH_METADATA',str(ROOT/'resources/metadata.json'))
role=os.environ.get('UC_SERVICE_ROLE','research')
os.environ['UC_PUBLIC_MODE']='1'
if len(os.environ.get('UC_SESSION_SECRET',''))<32:raise RuntimeError('Configure a server-side UC_SESSION_SECRET of at least 32 characters')
import uvicorn

if role=='research':
    from backend import public_release
    os.environ.setdefault('UC_RELEASE_ROOT',str(ROOT/'state/public'))
    if not(public_release.root()/'active.json').exists():
        buf=io.BytesIO()
        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED)as z:
            for name in ('reviews.sqlite','manifest.json'):z.write(ROOT/'release'/name,name)
        public_release.install(buf.getvalue())
    selected=public_release.active();public_release.verify(selected['db'].parent)
    from backend.api import app
elif role=='evaluator':
    seed=ROOT/'resources/demo_seed'
    os.environ['UC_BASE_DB']=str(seed/'reviews.sqlite')
    os.environ['UC_BASE_RECORDS']=str(seed/'classified_reviews.jsonl')
    os.environ['UC_DEMO_TEMPLATE']=str(seed/'classified_reviews.jsonl')
    from backend.evaluator import app
else:raise RuntimeError('Unknown service role')

uvicorn.run(app,host=os.environ.get('UC_API_HOST','0.0.0.0'),port=int(os.environ.get('PORT','8080')),workers=1,access_log=False,
             log_level='warning',proxy_headers=True,forwarded_allow_ips=os.environ.get('FORWARDED_ALLOW_IPS','127.0.0.1'))
