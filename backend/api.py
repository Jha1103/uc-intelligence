"""FastAPI application — local research API (localhost only).

Endpoints:
  GET  /api/health              liveness + database/Gemini status (no secrets)
  GET  /api/dataset             dataset summary (SQL-computed)
  GET  /api/filters             allowlisted filter values
  GET  /api/reviews             paginated matching review IDs (+ allowlisted
                                filter query params, e.g. ?source=google_play)
  GET  /api/reviews/{id}        original review record with evidence
  POST /api/chat                natural-language research question

Numbers always come from backend.queries (SQL); Gemini only interprets and
explains. Run:  uv run python -m backend.api   (binds 127.0.0.1)
"""
from __future__ import annotations

import logging
import os
import socket
import hashlib
import hmac
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import queries, explorer, snapshots
from .chatbot import get_chatbot, redact

logging.basicConfig(
    level=os.environ.get("UC_LOG_LEVEL", "INFO"),
    format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("uc.api")

app = FastAPI(title="UC Intelligence Research API", version="3.0.0")


@app.middleware('http')
async def public_boundary(request: Request, call_next):
    from . import public_release, public_limits
    if not public_release.enabled(): return await call_next(request)
    cookie=public_limits.session(request.cookies.get('uc_session'))
    ip=request.client.host if request.client else 'unknown'
    if not public_limits.consume('http_global',int(os.environ.get('UC_HTTP_GLOBAL_PER_MINUTE','300')),60) or not public_limits.consume('http_client',90,60,ip):
        from . import shared_limits
        if shared_limits.enabled()and shared_limits.LAST_STATUS.get()=='redis_unavailable':
            return JSONResponse({'detail':'Shared request-limit service unavailable. Protections remain active.','diagnostic':'shared_budget_unavailable'},status_code=503)
        return JSONResponse({'detail':'Public request limit reached; retry later.'},status_code=429)
    if request.url.path.startswith('/api/') and request.method=='POST':
        # Photo requests contain Base64 (about 4/3 of the image) plus JSON keys.
        # Keep the exception narrowly scoped; every other POST retains 64 KiB.
        limit=24*1024*1024 if request.url.path=='/api/operator/releases' else 1_000_000 if request.url.path=='/api/home-assist/photo' else 65536
        body=bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>limit:return JSONResponse({'detail':'Request too large'},status_code=413)
        request._body=bytes(body)
    token=public_limits.SESSION.set(cookie)
    try:
        response=await call_next(request)
        response.set_cookie('uc_session',cookie,httponly=True,secure=os.environ.get('UC_COOKIE_SECURE','1')=='1',samesite='strict',max_age=3600)
        response.headers['X-Content-Type-Options']='nosniff'
        response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return response
    finally:public_limits.SESSION.reset(token)


@app.post('/api/operator/releases')
async def publish_public_release(request: Request):
    from . import public_release
    if os.environ.get('UC_IMMUTABLE_RELEASE')=='1':raise HTTPException(404,'Not found')
    secret=os.environ.get('UC_PUBLISH_TOKEN','');signing=os.environ.get('UC_RELEASE_SIGNING_KEY','')
    if not public_release.enabled() or len(secret)<32 or len(signing)<32: raise HTTPException(404,'Not found')
    if not hmac.compare_digest(request.headers.get('authorization',''),'Bearer '+secret):raise HTTPException(401,'Unauthorized')
    body=await request.body()
    if not hmac.compare_digest(request.headers.get('X-Release-Signature',''),hmac.new(signing.encode(),body,hashlib.sha256).hexdigest()):raise HTTPException(403,'Invalid release signature')
    try:return public_release.install(body)
    except Exception:raise HTTPException(422,'Release validation failed; previous snapshot retained')


@app.middleware('http')
async def dataset_snapshot(request: Request, call_next):
    if not request.url.path.startswith('/api/'):
        return await call_next(request)
    selected = snapshots.active()
    token = snapshots.PINNED.set(selected)
    try:
        version = queries.dataset_version()
        expected = request.headers.get('X-UC-Dataset-Version')
        if expected and expected != version:
            return JSONResponse({'detail': 'Dataset changed. Refresh to start a new version-consistent session.'}, status_code=409)
        response = await call_next(request)
        response.headers['X-UC-Dataset-Version'] = version
        response.headers['Cache-Control'] = 'no-store'
        return response
    finally:
        snapshots.PINNED.reset(token)


@app.get('/api/classification-evaluation')
def classification_evaluation():
    from . import reference_evaluation
    try:
        return reference_evaluation.load()
    except FileNotFoundError:
        raise HTTPException(404,'Classification evaluation has not been published for this build')


@app.get('/api/golden-set')
def golden_set():
    from . import golden_explorer
    try:
        return golden_explorer.load()
    except FileNotFoundError:
        raise HTTPException(404,'Golden Set Explorer has not been published for this build')


@app.get('/api/golden-set.csv')
def golden_set_csv():
    from . import golden_explorer
    from fastapi.responses import Response
    return Response(golden_explorer.csv_export(golden_set()),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="UC_Golden_Set_Sanitized.csv"'})


@app.get('/api/pipeline')
def pipeline_status():
    from . import public_release
    if public_release.enabled():
        m=public_release.manifest()
        summary=json.loads((Path(os.environ['UC_CONTRACTS_DIR'])/'workflow_evidence.json').read_text())
        if summary.get('format')!='uc-pipeline-summary-v1'or summary.get('dataset_version')!=m['dataset_version']:
            summary={'metadata_available':False}
        return {**summary,'environment':'public','status_scope':'public_snapshot',
            'dataset_version':m['dataset_version'],'classified_record_count':m['total_review_records'],
            'public_snapshot_published_at':m['generated_at'],'privacy':m,
            'evaluator_url':os.environ.get('UC_EVALUATOR_URL','')}
    from scripts.discovery_pipeline import Pipeline
    from scripts.pending_operations import processing_counts
    pipe=Pipeline(snapshots.pipeline_root())
    return {**pipe.status(),'environment':'private','status_scope':'private_live',
        'classified_record_count':pipe.current()['manifest']['total_review_records'],
        'privacy_policy':'uc-local-deid-v3','outstanding_at_snapshot':processing_counts(pipe)}

REVIEW_QUERY_PARAMS = set(queries.ALLOWED_FILTERS) | {"limit", "offset"}


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    context: dict | None = None


class LibraryRequest(BaseModel):
    model_config = {"extra": "forbid"}
    selection: dict = Field(default_factory=dict)
    sort: str = "newest"
    limit: int = Field(default=20, ge=1, le=50)
    offset: int = Field(default=0, ge=0)


class InsightsRequest(BaseModel):
    model_config = {"extra": "forbid"}
    filters: dict = Field(default_factory=dict)
    categories: list[str] = Field(default_factory=lambda: ["beauty_grooming", "cleaning"], min_length=2, max_length=2)


@app.get("/api/library/filters")
def library_filters():
    from . import source_research
    return {**explorer.filter_values(), 'evidence_frame': list(source_research.filter_values()),
            'source_filters': source_research.filter_values()}


@app.post("/api/library/search")
def library_search(req: LibraryRequest):
    try:
        if req.selection.get('evidence_frame') == 'customer_reviews':
            from .corpus_research import customer_library
            return customer_library(req.selection, req.limit, req.offset)
        if req.selection.get('evidence_frame'):
            from . import source_research
            return source_research.library(req.selection, req.limit, req.offset)
        return explorer.library(req.selection, sort=req.sort, limit=req.limit, offset=req.offset)
    except queries.InvalidFilterError:
        raise HTTPException(422, "Invalid evidence selection, filters or paging")


@app.get("/api/library/records/{review_id}")
def library_record(review_id: str, evidence_frame: str | None = None):
    try:
        if evidence_frame:
            if evidence_frame in ('app_reviews','google_play','apple_app_store'):
                return explorer.display_review(review_id)
            if evidence_frame == 'customer_reviews':
                from . import source_research
                if review_id not in source_research.count('trustpilot')['evidence_ids']:
                    return explorer.display_review(review_id)
                evidence_frame = 'trustpilot'
            from . import source_research
            rows = source_research.records(evidence_frame, [review_id])
            if not rows:
                raise queries.ReviewNotFoundError(review_id)
            return rows[0]
        return explorer.display_review(review_id)
    except queries.InvalidFilterError:
        raise HTTPException(422, 'Invalid evidence frame')
    except queries.ReviewNotFoundError:
        raise HTTPException(404, "Review not found")


@app.get("/api/insights/methodology")
def insights_methodology():
    from .research_catalog import catalog
    return {**explorer.methodology(), 'research_catalog': catalog()}


@app.get('/api/research/catalog')
def research_catalog():
    from .research_catalog import catalog
    return catalog()


class ResearchQueryRequest(BaseModel):
    model_config = {'extra': 'forbid'}
    operations: list[dict] = Field(min_length=1, max_length=4)


@app.post('/api/research/query')
def structured_research(req: ResearchQueryRequest):
    from .corpus_research import execute
    try:
        return {'results': [execute(operation) for operation in req.operations]}
    except queries.InvalidFilterError as error:
        raise HTTPException(422, str(error))


@app.post("/api/insights")
def insights_data(req: InsightsRequest):
    try:
        if req.filters.get('evidence_frame'):
            from . import source_research, corpus_research
            frame = req.filters['evidence_frame']
            filters = {k: v for k, v in req.filters.items() if k != 'evidence_frame'}
            if frame == 'overview':
                from .research_catalog import catalog
                return {'research_catalog': catalog()}
            result = corpus_research.insights(frame, filters)
            if frame in source_research.FRAMES:
                result.update(source_evidence=source_research.count(frame, filters), records=result['population']['records'])
            return result
        return explorer.insights(req.filters, req.categories)
    except queries.InvalidFilterError:
        raise HTTPException(422, "Invalid analytical scope")


@app.get("/api/insights/hypotheses")
def hypothesis_data():
    return explorer.hypotheses()


def _coerce(key: str, value: str):
    """Query-string values arrive as strings; rating must be numeric."""
    if key == "rating":
        try:
            return float(value)
        except ValueError:
            raise HTTPException(422, f"rating must be numeric, got {value!r}")
    return value


@app.get("/api/health")
def health() -> dict:
    try:
        reviews = queries.count_reviews()
        db_ok = True
    except Exception as e:                       # pragma: no cover
        reviews, db_ok = None, False
        log.warning("health: database unreachable: %s", type(e).__name__)
    bot = get_chatbot()
    result={
        "status": "ok" if db_ok else "degraded",
        "database": {"reachable": db_ok, "reviews": reviews},
        "gemini": {"configured": bot.client is not None,
                    "model": getattr(bot.client, "model", None),
                    'connectivity':'not_tested_by_health','request_timeout_seconds':getattr(bot.client,'timeout',None)},
    }
    from . import public_release
    if public_release.enabled():
        from .evidence_coverage import coverage
        from . import shared_limits
        result['evidence_coverage']=coverage()
        result['request_limits']=shared_limits.status()
        result['gemini']['privacy_gate']='blocked_no_approved_public_evidence'if not result['evidence_coverage']['approved_public_statements']else'approved_evidence_available'
        result['runtime']={'sqlite_fts5':'startup_verified'if os.environ.get('UC_IMMUTABLE_RELEASE')=='1'else'not_probed',
            'research_deadline_seconds':48,'vercel_function_limit_seconds':60 if os.environ.get('VERCEL')else None}
    return result


@app.get("/api/dataset")
def dataset() -> dict:
    result=queries.dataset_summary()
    result['application_revision']=hashlib.sha256(Path(__file__).read_bytes()+(Path(__file__).parent/'corpus_research.py').read_bytes()).hexdigest()
    result['deployment_commit']=os.environ.get('VERCEL_GIT_COMMIT_SHA')
    from .research_catalog import catalog
    result['research_catalog']=catalog()
    result['classification_evaluation']=result['research_catalog']['classification_evaluation']
    from .source_research import database as supplementary_database
    supplement_manifest=supplementary_database().parent/'supplement_manifest.json'
    if supplement_manifest.is_file():
        result['supplementary_sources']=json.loads(supplement_manifest.read_text())
    from . import public_release
    if public_release.enabled():result['public_release']=public_release.manifest()
    from .evidence_coverage import coverage
    if public_release.enabled():result['evidence_coverage']=coverage()
    return result


@app.get("/api/filters")
def filters() -> dict:
    return queries.available_filter_values()


@app.get("/api/reviews")
def reviews(request: Request, limit: int = 50, offset: int = 0) -> dict:
    params = dict(request.query_params)
    unknown = sorted(set(params) - REVIEW_QUERY_PARAMS)
    if unknown:
        raise HTTPException(
            422, f"unknown filter parameter(s): {unknown}; "
                 f"allowed: {sorted(REVIEW_QUERY_PARAMS)}")
    filter_params = {k: _coerce(k, v)
                     for k, v in params.items() if k in queries.ALLOWED_FILTERS}
    try:
        return queries.matching_reviews(filter_params, limit=limit,
                                        offset=offset)
    except queries.InvalidFilterError as e:
        raise HTTPException(422, str(e))


@app.get("/api/reviews/{review_id}")
def review_detail(review_id: str) -> dict:
    try:
        record = queries.get_review(review_id)
        # Only the evidence-display contract crosses the browser boundary.
        # Do not send source URLs/IDs or the unredacted database record and
        # rely on JavaScript to hide private text after it has arrived.
        fields = ("review_id", "source", "rating", "review_date",
                  "primary_barrier", "service_categories", "research_tags",
                  "classification_status", "classification_uncertainty",
                  "human_reviewed")
        display = {key: record.get(key) for key in fields}
        display["review_text"] = redact(record.get("review_text"))
        excerpt = record.get("evidence_excerpt") or next(
            (e.get("excerpt") for e in record.get("evidence", [])
             if e.get("excerpt")), "")
        display["evidence_excerpt"] = redact(excerpt)
        return display
    except queries.ReviewNotFoundError:
        raise HTTPException(404, f"review_id not found: {review_id}")


@app.post("/api/chat")
def chat(req: ChatRequest) -> JSONResponse:
    if not isinstance(req.context, (dict, type(None))):
        raise HTTPException(422, "context must be an object")
    from . import public_release
    if public_release.enabled():
        from .privacy import sanitize_question
        from . import public_limits
        if not public_limits.consume('chat_global',int(os.environ.get('UC_CHAT_GLOBAL_HOURLY','60')),3600) or not public_limits.consume('chat_session',int(os.environ.get('UC_CHAT_SESSION_HOURLY','12')),3600,public_limits.SESSION.get()):
            from . import shared_limits
            if shared_limits.enabled()and shared_limits.LAST_STATUS.get()=='redis_unavailable':
                raise HTTPException(503,'Shared request-budget service unavailable; privacy and limits remain enforced.')
            raise HTTPException(429,'Research request budget reached; retry later.')
        # Routing/SQL stay local and retain the current question. Sanitization is
        # applied at the model boundary, not before local source recognition.
        scope=(req.context or {}).get('library_scope')
        source_scope=(req.context or {}).get('source_scope')
        if isinstance(scope, dict) and scope.get('evidence_frame'):
            req.context={'source_scope':scope}
        elif isinstance(source_scope, dict):
            req.context={'source_scope':source_scope}
        else:
            req.context={'library_scope':{'review_ids':explorer.validate_ids(scope.get('review_ids'))}}if isinstance(scope,dict)and scope.get('review_ids')is not None else None
    try:
        from .corpus_research import answer as corpus_answer
        corpus = corpus_answer(get_chatbot(), req.question, req.context)
        if corpus is not None:
            result = corpus
        elif req.context and "library_scope" in req.context and not req.context['library_scope'].get('evidence_frame'):
            from .research import research_answer, clearly_unrelated, scope_response
            scope = explorer.population(req.context["library_scope"])
            bot = get_chatbot()
            result = scope_response(bot) if clearly_unrelated(req.question) else research_answer(
                bot, req.question, req.context, base_ids=scope["review_ids"])
            if result.get("status") != "out_of_scope":
                result["active_filters"]["library_scope"] = req.context["library_scope"]
        else:
            result = get_chatbot().answer(req.question, context=req.context)
    except queries.InvalidFilterError as e:
        raise HTTPException(422, str(e))
    if public_release.enabled():
        import copy
        result=copy.deepcopy(result)
        m=public_release.manifest()
        for field in ('supporting_reviews','contradictory_evidence'):
            result[field]=[r for r in result.get(field,[])if r.get('excerpt')or r.get('evidence_excerpt') or (r.get('frame') and r.get('text_release_status')=='derived_only_no_customer_text')]
        if not result.get('corpus_results') and not result.get('research_catalog') and not result.get('evaluation'):
            result.setdefault('important_limitations',[]).append(f"Privacy-screened app-review statements are available for {m['approved_text_records']} of {m['total_review_records']} records. Unresolved text exceptions are withheld; analytical denominators are unchanged.")
        result['public_release']={'approved_text_records':m['approved_text_records'],'withheld_text_records':m['withheld_text_records']}
        from .evidence_coverage import coverage
        result['evidence_coverage']=coverage()
        if not result.get('diagnostics'):
            result['diagnostics']={'outcome':result.get('gemini',{}).get('error')or result.get('response_mode'),
                'provider_execution_verified':result.get('gemini',{}).get('used',False)}
    return JSONResponse(result)


from .home_assist import router as home_assist_router
app.include_router(home_assist_router)

# --- static frontend (mounted last, so every /api/* route above wins) -------
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True),
              name="frontend")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT",os.environ.get("UC_API_PORT", "8000")))
    log.info("starting UC Intelligence API on http://127.0.0.1:%s", port)
    uvicorn.run(app, host=os.environ.get('UC_API_HOST','127.0.0.1'), port=port, access_log=False)
