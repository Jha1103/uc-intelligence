"""Public bounded evaluator interface; n8n admin and control routes are NOT mounted."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import uuid

from fastapi import FastAPI,HTTPException,Request
from fastapi.responses import FileResponse,JSONResponse
from . import public_limits

ROOT=Path(__file__).resolve().parents[1]
app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)


def state_root():
    path=Path(os.environ.get('UC_DEMO_STATE','data/evaluator'));path.mkdir(parents=True,exist_ok=True);return path


@app.middleware('http')
async def limits(request,call_next):
    cookie=public_limits.session(request.cookies.get('uc_demo_session'))
    ip=request.client.host if request.client else 'unknown'
    if not public_limits.consume('demo_http',180,60,ip):return JSONResponse({'detail':'Request limit reached'},status_code=429)
    token=public_limits.SESSION.set(cookie)
    try:
        response=await call_next(request)
        response.set_cookie('uc_demo_session',cookie,secure=os.environ.get('UC_COOKIE_SECURE','1')=='1',httponly=True,samesite='strict',max_age=3600)
        response.headers.update({'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer',
            'Content-Security-Policy':"default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'"})
        return response
    finally:public_limits.SESSION.reset(token)


@app.get('/health')
def health():return {'status':'ok','mode':'isolated_synthetic_n8n_demo'}


@app.get('/')
def index():return FileResponse(ROOT/'deploy/demo.html')
@app.get('/demo.js')
def js():return FileResponse(ROOT/'deploy/demo.js')
@app.get('/demo.css')
def css():return FileResponse(ROOT/'deploy/demo.css')


def work(directory,lock):
    try:
        env={k:v for k,v in os.environ.items()if k in ('PATH','UC_CONTRACTS_DIR','UC_BASE_DB','UC_BASE_RECORDS','UC_DEMO_TEMPLATE','N8N_BIN','GEMINI_API_KEY','GEMINI_MODEL','UC_CLASSIFIER_PROVIDER','UC_CLASSIFIER_MODEL','UC_CLASSIFIER_TIMEOUT')}
        env['UC_PUBLIC_MODE']='0'
        env['UC_CLASSIFIER_MAX_CALLS']='1';env['UC_CLASSIFIER_MAX_RECORDS']='2';env['UC_CLASSIFIER_RETRIES']='0'
        process=subprocess.Popen([sys.executable,str(ROOT/'scripts/evaluator_worker.py'),'--root',str(directory)],env=env,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        try:process.wait(timeout=240)
        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait()
        if not(directory/'result.json').exists():(directory/'result.json').write_text(json.dumps({'status':'failed','error':'execution_timeout_or_unavailable'}))
    finally:fcntl.flock(lock,fcntl.LOCK_UN);lock.close()


@app.post('/demo/runs',status_code=202)
async def start(request:Request):
    if request.headers.get('X-Demo-Intent')!='execute':raise HTTPException(403,'Explicit execution intent required')
    origin=request.headers.get('origin')
    if origin:
        from urllib.parse import urlparse
        if urlparse(origin).netloc!=request.headers.get('host'):raise HTTPException(403,'Cross-origin execution blocked')
    body=await request.body()
    if body not in (b'',b'{}'):raise HTTPException(422,'This demonstration accepts no custom inputs or workflows')
    owner=public_limits.SESSION.get();ip=request.client.host if request.client else'unknown'
    if not public_limits.consume('demo_session',int(os.environ.get('UC_DEMO_SESSION_HOURLY','2')),3600,owner)or not public_limits.consume('demo_ip',3,3600,ip)or not public_limits.consume('demo_daily',int(os.environ.get('UC_DEMO_DAILY_BUDGET','6')),86400):
        raise HTTPException(429,'Demonstration budget reached; retry later')
    root=state_root();lock=(root/'execution.lock').open('a')
    try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:lock.close();raise HTTPException(409,'A controlled demonstration is already running')
    if len(list(root.glob('run-*')))>=30:lock.close();raise HTTPException(503,'Demonstration retention capacity reached; operator maintenance required')
    rid='run-'+uuid.uuid4().hex;d=root/rid;d.mkdir(mode=0o700)
    (d/'owner').write_text(hashlib.sha256(owner.encode()).hexdigest())
    threading.Thread(target=work,args=(d,lock),daemon=True).start()
    return {'run_id':rid,'status':'running','note':'Actual n8n execution. Poll for real results; no simulated progress.'}


@app.get('/demo/runs/{rid}')
def result(rid:str):
    if not re.fullmatch(r'run-[a-f0-9]{32}',rid):raise HTTPException(404,'Run not found')
    d=state_root()/rid
    if not(d/'owner').exists()or(d/'owner').read_text()!=hashlib.sha256(public_limits.SESSION.get().encode()).hexdigest():raise HTTPException(404,'Run not found')
    return json.loads((d/'result.json').read_text())if(d/'result.json').exists()else{'status':'running'}
