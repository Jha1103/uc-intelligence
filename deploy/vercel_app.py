"""Vercel ASGI adapter. Immutable approved snapshot; no persistent local writes.

Only deploy the generated allowlisted repository, never this private workspace.
The owner must configure shared-budget secrets before a deployment can serve.
"""
import os
from contextlib import closing
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
os.environ['UC_PUBLIC_MODE'] = '1'
os.environ['UC_IMMUTABLE_RELEASE'] = '1'
os.environ['UC_SHARED_LIMITS_REQUIRED'] = '1'
os.environ['UC_RELEASE_ROOT'] = str(ROOT / 'release')
os.environ['UC_CONTRACTS_DIR'] = str(ROOT / 'resources')
os.environ['UC_RESEARCH_METADATA'] = str(ROOT / 'resources/metadata.json')
os.environ['UC_COOKIE_SECURE'] = '1'
if len(os.environ.get('UC_SESSION_SECRET', '')) < 32:
    raise RuntimeError('server_side_session_secret_required')

from backend import public_release, shared_limits
shared_limits.configuration()  # No file-counter fallback, even during cold starts.
public_release.verify(ROOT / 'release')
if (ROOT / 'release/supplement.sqlite').exists():
    from scripts.release_source_research import verify as verify_supplement
    verify_supplement(ROOT / 'release')
with closing(sqlite3.connect(':memory:')) as connection:
    connection.execute('CREATE VIRTUAL TABLE runtime_fts_check USING fts5(text)')
    connection.execute("INSERT INTO runtime_fts_check VALUES ('runtime check')")
    if connection.execute("SELECT count(*) FROM runtime_fts_check WHERE text MATCH 'runtime'").fetchone()[0] != 1:
        raise RuntimeError('fts5_runtime_required')

from backend.api import app
