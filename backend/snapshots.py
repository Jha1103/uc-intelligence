"""Immutable snapshots, atomically selected and pinned for each HTTP request."""
from contextvars import ContextVar
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PINNED = ContextVar('uc_snapshot', default=None)


def pipeline_root():
    return Path(os.environ.get('UC_PIPELINE_ROOT', ROOT / 'data/pipeline')).resolve()


def active():
    from . import public_release
    if public_release.enabled(): return public_release.active()
    pointer = pipeline_root() / 'active.json'
    if pointer.exists():
        value = json.loads(pointer.read_text())
        if not re.fullmatch(r'uc-p6-[a-z0-9-]+', value.get('snapshot', '')):
            raise RuntimeError('Invalid snapshot pointer')
        directory = pipeline_root() / 'snapshots' / value['snapshot']
        if directory.parent != pipeline_root() / 'snapshots':
            raise RuntimeError('Invalid snapshot pointer')
        return {'db': directory / 'reviews.sqlite', 'manifest': directory / 'manifest.json',
                'records': directory / 'classified_reviews.jsonl'}
    return {'db': Path(os.environ.get('UC_BASE_DB', ROOT / 'data/uc_intelligence.sqlite')),
            'manifest': None, 'records': ROOT / 'UC_Research_Pack/classified_reviews.jsonl'}


def current():
    return PINNED.get() or active()
