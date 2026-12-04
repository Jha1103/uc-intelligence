"""Local authenticated control plane for n8n; never mounted in the research API."""
import argparse
import hmac
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict
import uvicorn
from scripts.discovery_pipeline import Pipeline, Rejected, read


class ImportRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    batch_id: str
    file: str

class ClassificationRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    batch_id: str | None = None

class CollectionRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',strict=True)
    sources:list[str]|None=None
    max_reviews:int=100


def create_app(root, token, *, demo=False):
    if len(token) < 32: raise ValueError('A private token of at least 32 characters is required')
    pipe = Pipeline(root, demo=demo)
    app = FastAPI(title='Private UC n8n control plane', docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware('http')
    async def authenticate(request: Request, call_next):
        if not hmac.compare_digest(request.headers.get('Authorization', ''), 'Bearer ' + token):
            from fastapi.responses import JSONResponse
            return JSONResponse({'detail': 'Unauthorized'}, status_code=401)
        return await call_next(request)

    @app.post('/collection/start')
    def collect(body:CollectionRequest=CollectionRequest()):
        try:
            if demo:
                rows = read(pipe.root / 'demo_collection.json')['records']
                if any(not r.get('synthetic') for r in rows): raise Rejected('demo_fixture_must_be_labelled')
                return pipe.collect(rows, source_outcomes=[{'source': s, 'status': 'success', 'mode': 'synthetic_fixture'} for s in ('google_play', 'apple_app_store')])
            return pipe.collect_live(body.sources,body.max_reviews)
        except Exception as e:
            error = str(e) if isinstance(e, Rejected) else type(e).__name__
            pipe.receipt('collection', {'status': 'failed', 'error': error, 'outcome': 'no_publication'})
            raise HTTPException(422, error)

    @app.get('/pipeline/status')
    def status(): return pipe.status()

    @app.get('/pipeline/runtime')
    def runtime():
        from importlib.metadata import version,PackageNotFoundError
        from backend.deidentification import Engine,POLICY
        packages={}
        for name in ('spacy','wordfreq','en-core-web-sm'):
            try:packages[name]=version(name)
            except PackageNotFoundError:packages[name]=None
        try:engine=Engine();ready=True;model=engine.model
        except RuntimeError:ready=False;model=None
        return {'control_revision':'final-pipeline-v5','pipeline_root':str(pipe.root),
            'python':sys.version.split()[0],'executable':sys.executable,'packages':packages,
            'privacy_ready':ready,'policy':POLICY,'model':model}

    @app.post('/publication/validate')
    def validate(req: ImportRequest):
        try:
            with pipe.lock():
                if Path(req.file).name != req.file: raise Rejected('invalid_inbox_filename')
                batch = pipe.batch(req.batch_id)
                current = pipe.current()['manifest']
                if req.batch_id in current.get('imported_batches', []):
                    from scripts.import_reviews import sha256_file
                    if sha256_file(pipe.root / 'inbox' / req.file) != current['batch_checksums'][req.batch_id]:
                        raise Rejected('reimport_payload_changed')
                    result = 'already_imported'
                else:
                    pipe.validate(batch, read(pipe.root / 'inbox' / req.file), pipe.records())
                    result = 'passed'
                return pipe.receipt('validation', {'status': 'success', 'validation': result, 'batch_id': req.batch_id})
        except Exception as e:
            error = str(e) if isinstance(e, Rejected) else 'invalid_import'
            pipe.receipt('validation', {'status': 'failed', 'validation': 'rejected', 'error': error})
            raise HTTPException(422, error)

    @app.post('/publication/import')
    def publish(req: ImportRequest):
        try: return pipe.publish(req.batch_id, req.file)
        except Exception as e: raise HTTPException(422, str(e) if isinstance(e, Rejected) else 'publication_failed')

    @app.post('/classification/start')
    def classify(body: ClassificationRequest=ClassificationRequest()):
        from scripts.pending_operations import classify_pending
        try:result=classify_pending(pipe,body.batch_id)
        except Rejected as error:
            result={'status':'blocked','batch_id':body.batch_id,'file':None,'model_requests':0,'reason':str(error)}
        # Even no-op and paused runs need a fresh accurate operational receipt.
        # This never rewrites parent classifications, approval bindings or budgets.
        from scripts.discovery_pipeline import now
        return pipe.receipt('classification',{**result,'timestamp':now()})

    @app.post('/discovery/publish')
    def publish_automated(body: ClassificationRequest=ClassificationRequest()):
        from scripts.pending_operations import publish_pending
        try:return publish_pending(pipe,body.batch_id)
        except Rejected as error:return {'status':'blocked','reason':str(error),'new_records':0,'updated_records':0}

    @app.get('/pipeline/pending')
    def pending():
        from scripts.pending_operations import inventory
        return {'pending_batches':inventory(pipe)}

    return app


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--root', type=Path, default=ROOT / 'data/pipeline')
    p.add_argument('--port', type=int, default=8787)
    p.add_argument('--demo', action='store_true')
    args = p.parse_args()
    uvicorn.run(create_app(args.root, os.environ.get('UC_PIPELINE_TOKEN', ''), demo=args.demo), host='127.0.0.1', port=args.port,
                log_level='warning', access_log=False)
