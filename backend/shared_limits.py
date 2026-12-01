"""Atomic shared budgets for ephemeral/multi-instance hosting (Redis REST).

Only hashed identities, counters and expiring leases leave the process. No review
text, model prompts, IPs or session cookies are sent to this service. Never fall
back to instance-local counters when shared enforcement is configured/required.
"""
import hashlib
import json
import os
import re
import secrets
import urllib.request
from urllib.parse import urlsplit


CONSUME = """
local count = tonumber(redis.call('GET', KEYS[1]) or '0')
if count >= tonumber(ARGV[1]) then return 0 end
local next = redis.call('INCR', KEYS[1])
if next == 1 then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
return 1
"""
ACQUIRE = """
local clock = redis.call('TIME')
local now = tonumber(clock[1])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then return 0 end
redis.call('ZADD', KEYS[1], now + tonumber(ARGV[2]), ARGV[3])
redis.call('EXPIRE', KEYS[1], ARGV[2])
return 1
"""


def required():
    return os.environ.get('UC_SHARED_LIMITS_REQUIRED') == '1' or os.environ.get('VERCEL') == '1'


def enabled():
    return required() or bool(os.environ.get('UC_LIMITS_REDIS_URL'))


def configuration():
    url = os.environ.get('UC_LIMITS_REDIS_URL', '')
    token = os.environ.get('UC_LIMITS_REDIS_TOKEN', '')
    namespace = os.environ.get('UC_LIMITS_NAMESPACE', '')
    parsed = urlsplit(url)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or
            parsed.password or parsed.query or parsed.fragment or not token or
            not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', namespace)):
        raise RuntimeError('shared_budget_configuration_required')
    return url.rstrip('/'), token, namespace


def command(*args):
    try:
        url, token, _ = configuration()
        request = urllib.request.Request(url, data=json.dumps(list(args)).encode(),
            headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}, method='POST')
        with urllib.request.urlopen(request, timeout=4) as response:
            data = json.loads(response.read(65537))
        if 'error' in data or 'result' not in data:
            raise ValueError('invalid_budget_response')
        return data['result']
    except Exception:
        # Do not expose URLs, response bodies or authorization headers.
        raise RuntimeError('shared_budget_unavailable') from None


def key(bucket, identity='global'):
    _, _, namespace = configuration()
    digest = hashlib.sha256((bucket + ':' + identity).encode()).hexdigest()
    return f'uc:{namespace}:{digest}'


def consume(bucket, limit, seconds, identity='global'):
    try:
        return command('EVAL', CONSUME, 1, key(bucket, identity), int(limit), int(seconds)) == 1
    except Exception:
        return False


def acquire(limit, seconds=120):
    lease = secrets.token_hex(16)
    if command('EVAL', ACQUIRE, 1, key('gemini_slots'), int(limit), seconds, lease) != 1:
        raise RuntimeError('shared_concurrency_limit')
    return lease


def release(lease):
    try:
        command('ZREM', key('gemini_slots'), lease)
    except RuntimeError:
        pass  # Lease expires; never open an unbounded fallback.


def cooling_down():
    return command('EXISTS', key('gemini_cooldown')) == 1


def cooldown(seconds):
    command('SET', key('gemini_cooldown'), '1', 'EX', int(seconds))
