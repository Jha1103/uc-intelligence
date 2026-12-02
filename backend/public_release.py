"""Strict public snapshot store; no fallback to private files, authenticated updates."""
import contextlib
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import zipfile


def enabled(): return os.environ.get('UC_PUBLIC_MODE')=='1'
def root(): return Path(os.environ.get('UC_RELEASE_ROOT','public_release')).resolve()
def checksum(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def verify(directory):
    directory=Path(directory);m=json.loads((directory/'manifest.json').read_text());db=directory/'reviews.sqlite'
    if m.get('format')!='uc-public-release-v1' or not re.fullmatch(r'uc-public-[a-z0-9-]+',m.get('dataset_version','')):
        raise ValueError('invalid_public_release_manifest')
    if checksum(db)!=m['database_checksum']:raise ValueError('release_checksum_mismatch')
    with contextlib.closing(sqlite3.connect(f'file:{db}?mode=ro',uri=True))as c:
        # Reject extra tables, hidden columns, views or triggers in operator uploads.
        from scripts import import_reviews
        with contextlib.closing(sqlite3.connect(':memory:'))as reference:
            for statement in import_reviews.DDL:reference.execute(statement)
            reference.execute('CREATE TABLE publication_metadata(version TEXT NOT NULL)')
            reference.execute('CREATE TABLE release_approvals(review_id TEXT PRIMARY KEY,text_sha256 TEXT NOT NULL,reviewed_at TEXT NOT NULL)')
            if m.get('privacy_status')=='automated_risk_screened_exceptions_withheld':
                reference.execute('CREATE TABLE release_screenings(review_id TEXT PRIMARY KEY,method TEXT NOT NULL,policy_version TEXT NOT NULL,ner_model TEXT NOT NULL,text_sha256 TEXT NOT NULL,screened_at TEXT NOT NULL)')
            def schema(conn):return [(t,n,' '.join(s.lower().split()))for t,n,s in conn.execute("SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type,name")]
            if schema(c)!=schema(reference):raise ValueError('unexpected_release_schema')
        if c.execute('PRAGMA integrity_check').fetchone()[0]!='ok':raise ValueError('invalid_release_database')
        if c.execute('SELECT version FROM publication_metadata').fetchone()[0]!=m['dataset_version']:raise ValueError('release_version_mismatch')
        if c.execute('SELECT COUNT(*) FROM reviews').fetchone()[0]!=m['total_review_records']:raise ValueError('release_count_mismatch')
        if dict(c.execute('SELECT source,COUNT(*) FROM reviews GROUP BY source'))!=m['source_distribution']:raise ValueError('release_source_mismatch')
        if c.execute("SELECT COUNT(*) FROM reviews WHERE source_review_id!='' OR source_url IS NOT NULL OR app_version IS NOT NULL OR language IS NOT NULL").fetchone()[0]:raise ValueError('private_metadata_in_release')
        approved=dict(c.execute('SELECT review_id,text_sha256 FROM release_approvals'))
        if m.get('privacy_status')=='automated_risk_screened_exceptions_withheld':
            policy=m.get('screening_policy',{})
            if (policy.get('version')not in ('uc-local-deid-v1','uc-local-deid-v2','uc-local-deid-v3')or policy.get('human_approval')is not False or
                policy.get('guaranteed_anonymization')is not False or policy.get('second_pass_required')is not True or
                m.get('human_approved_text_records')!=0 or m.get('automatically_released_text_records')!=len(approved)):
                raise ValueError('invalid_automated_release_policy')
            screened={rid:sha for rid,method,version,model,sha,at in c.execute('SELECT * FROM release_screenings')
                if method=='automated_local_deidentification'and version==policy['version']and model==policy['ner_model']and at}
            if screened!=approved:raise ValueError('automated_release_provenance_mismatch')
        texts=dict(c.execute('SELECT review_id,review_text FROM reviews'))
        if c.execute("SELECT COUNT(*) FROM reviews WHERE classification_reason != ? OR source_analysis_status != 'classified' OR dataset_version != ?",
                     ('Original provisional analytical classification retained; public text release is separately reviewed.',m['dataset_version'])).fetchone()[0]:raise ValueError('uncontrolled_release_metadata')
        if len(approved)!=m['approved_text_records'] or len(texts)-len(approved)!=m['withheld_text_records']:raise ValueError('release_approval_coverage_mismatch')
        for rid,text in texts.items():
            if text and (rid not in approved or hashlib.sha256(text.encode()).hexdigest()!=approved[rid]):raise ValueError('unapproved_release_text')
        fts=dict(c.execute('SELECT review_id,review_text FROM reviews_fts'))
        if set(fts)!=set(approved) or any(fts[rid]!=texts[rid]for rid in fts):raise ValueError('unapproved_fts_content')
        for table,col in [('reviews','evidence_excerpt'),('evidence','excerpt'),('hypothesis_evidence','evidence_excerpt')]:
            for rid,text in c.execute(f'SELECT review_id,{col} FROM {table}'):
                if text and (rid not in approved or text not in texts[rid]):raise ValueError('unapproved_evidence_excerpt')
    return m


def active():
    if os.environ.get('UC_IMMUTABLE_RELEASE')=='1':
        directory=root()
        return {'db':directory/'reviews.sqlite','manifest':directory/'manifest.json','records':None}
    r=root();pointer=json.loads((r/'active.json').read_text());version=pointer['version']
    if not re.fullmatch(r'uc-public-[a-z0-9-]+',version):raise RuntimeError('invalid_release_pointer')
    d=r/'releases'/version
    return {'db':d/'reviews.sqlite','manifest':d/'manifest.json','records':None}


def manifest():
    from . import snapshots
    selected=snapshots.PINNED.get()or active()
    return json.loads(selected['manifest'].read_text())


def atomic(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.release-')
    try:
        with os.fdopen(fd,'w')as f:json.dump(data,f);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def install(blob,store=None):
    if os.environ.get('UC_IMMUTABLE_RELEASE')=='1':raise RuntimeError('immutable_release_redeploy_required')
    r=Path(store or root());r.mkdir(parents=True,exist_ok=True)
    with (r/'publication.lock').open('a')as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        with tempfile.TemporaryDirectory(dir=r,prefix='.stage-')as tmp:
            d=Path(tmp)
            with zipfile.ZipFile(io.BytesIO(blob))as z:
                if sorted(z.namelist())!=['manifest.json','reviews.sqlite'] or sum(i.file_size for i in z.infolist())>24*1024*1024:
                    raise ValueError('invalid_release_archive')
                for name in z.namelist():(d/name).write_bytes(z.read(name))
            m=verify(d);target=r/'releases'/m['dataset_version'];target.parent.mkdir(exist_ok=True)
            previous=json.loads((r/'active.json').read_text())['version']if(r/'active.json').exists()else None
            if target.exists():
                if checksum(target/'reviews.sqlite')!=m['database_checksum']:raise ValueError('release_version_collision')
            else:
                target.mkdir()
                for name in ('reviews.sqlite','manifest.json'):
                    os.replace(d/name,target/name);(target/name).chmod(0o400)
            atomic(r/'active.json',{'version':m['dataset_version'],'previous_version':previous if previous!=m['dataset_version']else json.loads((r/'active.json').read_text()).get('previous_version')})
            return {'dataset_version':m['dataset_version'],'status':'published'}


def rollback():
    if os.environ.get('UC_IMMUTABLE_RELEASE')=='1':raise RuntimeError('immutable_release_redeploy_required')
    r=root()
    with (r/'publication.lock').open('a')as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        p=json.loads((r/'active.json').read_text());previous=p.get('previous_version')
        if not previous:raise ValueError('no_previous_public_release')
        verify(r/'releases'/previous);atomic(r/'active.json',{'version':previous,'previous_version':p['version']})
        return {'dataset_version':previous,'status':'rolled_back'}
