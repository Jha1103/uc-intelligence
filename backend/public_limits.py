"""Public budgets: shared enforcement on serverless; locked files on durable hosts."""
import contextlib
from contextvars import ContextVar
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import threading
import time

SESSION=ContextVar('public_session',default='internal')
_slots=threading.BoundedSemaphore(int(os.environ.get('UC_GEMINI_CONCURRENCY','2')))


def session(cookie):
    secret=os.environ.get('UC_SESSION_SECRET','')
    if len(secret)<32:raise RuntimeError('UC_SESSION_SECRET_required')
    if cookie and '.'in cookie:
        value,signature=cookie.rsplit('.',1)
        if len(value)==32 and hmac.compare_digest(signature,hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest()):return cookie
    value=secrets.token_hex(16)
    return value+'.'+hmac.new(secret.encode(),value.encode(),hashlib.sha256).hexdigest()


def consume(bucket,limit,seconds,identity='global',*,path=None):
    from . import shared_limits
    if shared_limits.enabled():
        return shared_limits.consume(bucket,limit,seconds,identity)
    path=Path(path or os.environ.get('UC_BUDGET_FILE','data/public_budget.json'));path.parent.mkdir(parents=True,exist_ok=True)
    lockpath=path.with_suffix('.lock')
    with lockpath.open('a')as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data=json.loads(path.read_text())if path.exists()else{}
        clock=time.time();data={k:v for k,v in data.items()if v['until']>clock}
        key=bucket+':'+hashlib.sha256(identity.encode()).hexdigest()
        if key not in data and len(data)>=4096:return False
        row=data.setdefault(key,{'count':0,'until':clock+seconds})
        if row['count']>=limit:return False
        row['count']+=1
        from .public_release import atomic
        atomic(path,data)
    return True


@contextlib.contextmanager
def gemini_call():
    from .gemini_client import GeminiQuotaError
    from . import public_release
    from . import shared_limits
    if shared_limits.enabled():
        lease=None
        try:
            if public_release.manifest()['approved_text_records']==0:
                raise GeminiQuotaError('no_approved_public_evidence')
            if shared_limits.cooling_down():raise GeminiQuotaError('provider_quota_cooldown')
            lease=shared_limits.acquire(int(os.environ.get('UC_GEMINI_CONCURRENCY','2')))
            if not consume('gemini_day',int(os.environ.get('UC_GEMINI_DAILY_BUDGET','80')),86400) or not consume('gemini_session',int(os.environ.get('UC_GEMINI_SESSION_BUDGET','12')),3600,SESSION.get()):
                if shared_limits.LAST_STATUS.get()=='redis_unavailable':raise GeminiQuotaError('shared_budget_unavailable')
                raise GeminiQuotaError('application_request_budget_exhausted')
        except GeminiQuotaError:
            if lease:shared_limits.release(lease)
            raise
        except RuntimeError as error:
            if lease:shared_limits.release(lease)
            reason='shared_concurrency_limit'if str(error)=='shared_concurrency_limit'else'shared_budget_unavailable'
            raise GeminiQuotaError(reason) from None
        try:yield
        finally:shared_limits.release(lease)
        return
    cooldown=Path(os.environ.get('UC_BUDGET_FILE','data/public_budget.json')).with_suffix('.quota')
    if cooldown.exists()and float(cooldown.read_text())>time.time():raise GeminiQuotaError('provider_quota_cooldown')
    if public_release.manifest()['approved_text_records']==0:
        raise GeminiQuotaError('no_approved_public_evidence')
    if not _slots.acquire(blocking=False):raise GeminiQuotaError('application_concurrency_limit')
    try:
        if not consume('gemini_day',int(os.environ.get('UC_GEMINI_DAILY_BUDGET','80')),86400) or not consume('gemini_session',int(os.environ.get('UC_GEMINI_SESSION_BUDGET','12')),3600,SESSION.get()):
            raise GeminiQuotaError('application_request_budget_exhausted')
        yield
    finally:_slots.release()


def quota_exhausted():
    from . import shared_limits
    if shared_limits.enabled():
        try:shared_limits.cooldown(int(os.environ.get('UC_GEMINI_QUOTA_COOLDOWN','3600')))
        except RuntimeError:pass
        return
    path=Path(os.environ.get('UC_BUDGET_FILE','data/public_budget.json')).with_suffix('.quota')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(str(time.time()+int(os.environ.get('UC_GEMINI_QUOTA_COOLDOWN','3600'))))
