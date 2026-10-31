"""Disposable actor-scoped text projection. No prices or business states stored.

The projection nominates revisions; callers revalidate them against the original
human-review and Evidence services before display and before quotation reference.
"""
import hashlib
import json
import os
import sqlite3
import tempfile
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.db import connection
from backend.core.models import (PriceDraftRevision,DocumentLinkRevision,ContractVersion,
                                 Evidence,ExtractionSnapshot,SourceOccurrence,SourceGrant)
from backend.catalog.policy import fresh_actor
from backend.ingestion.storage import IngestionError,reject_links
from backend.pricing.history_query import confirmed_records

SCHEMA='quotation-confirmed-text-v1'
LOCK=threading.RLock()
PAGE_SIZE=50

def state_token(actor):
    """Small SQL summaries of immutable business revisions, never all price text.

    Quotes and sessions are deliberately excluded: typing a quantity must not
    rebuild the historical index. Mutable per-user grants are read explicitly.
    """
    models=[PriceDraftRevision,DocumentLinkRevision,ContractVersion,Evidence,ExtractionSnapshot,SourceOccurrence]
    sql=' UNION ALL '.join(f'SELECT COUNT(*), COALESCE(MAX(rowid),0) FROM "{m._meta.db_table}"' for m in models)
    with connection.cursor() as cursor:
        cursor.execute(sql);revisions=cursor.fetchall()
    grants=list(SourceGrant.objects.filter(user=actor).order_by('occurrence_id').values_list('occurrence_id','revoked_at','can_review'))
    pointers=[]
    for name in ['price-candidates/active.json','price-review-batch/manifest.sha256']:
        path=settings.WORKBENCH_ROOT/name
        pointers.append(hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None)
    token={'schema':SCHEMA,'actor':actor.pk,'active':actor.is_active,'revisions':revisions,'grants':grants,'pointers':pointers}
    return hashlib.sha256(json.dumps(token,sort_keys=True,default=str).encode()).hexdigest()

def document(record,discipline,label,stage_label):
    fields={f['key']:f['value'] for f in record['prices']}
    name=fields['name'].casefold();spec=fields['specification'].casefold()
    profession=(record['profession']+' '+label).casefold()
    background=' '.join([record['project_name'],record['source_file'],record['stage'],stage_label]).casefold()
    return (record['revision_id'],record['snapshot_sha256'],record['candidate_id'],discipline,record['stage'],
            name,spec,profession,background,' '.join([name,spec,profession,background]))

def create_projection(path,documents,token):
    """Also used against exclusively temporary synthetic text in benchmarks."""
    with closing(sqlite3.connect(path)) as db:
        db.executescript('''
            CREATE TABLE metadata (value TEXT NOT NULL);
            CREATE TABLE documents (
                id INTEGER PRIMARY KEY, revision_id TEXT NOT NULL UNIQUE,
                snapshot_sha256 TEXT NOT NULL, candidate_id TEXT NOT NULL,
                discipline TEXT NOT NULL, stage TEXT NOT NULL,
                name TEXT NOT NULL, specification TEXT NOT NULL,
                profession TEXT NOT NULL, background TEXT NOT NULL, full_text TEXT NOT NULL);
            CREATE INDEX documents_filters ON documents(discipline,stage);
            CREATE VIRTUAL TABLE terms USING fts5(full_text,content='documents',content_rowid='id',tokenize='trigram case_sensitive 1');
        ''')
        db.executemany('INSERT INTO documents(revision_id,snapshot_sha256,candidate_id,discipline,stage,name,specification,profession,background,full_text) VALUES (?,?,?,?,?,?,?,?,?,?)',documents)
        db.execute("INSERT INTO terms(terms) VALUES ('rebuild')")
        db.execute("INSERT INTO terms(terms,rank) VALUES ('integrity-check',1)")
        meta={'schema':SCHEMA,'state_token':token,'rows':db.execute('SELECT COUNT(*) FROM documents').fetchone()[0],
              'built_at':datetime.now(timezone.utc).isoformat()}
        db.execute('INSERT INTO metadata VALUES (?)',(json.dumps(meta),));db.commit()
    return meta

def query_sql(terms,profession='',stage='',limit=None,offset=0):
    folded=list(dict.fromkeys(t.casefold() for t in terms))
    long=[t for t in folded if len(t)>=3]
    joins=' JOIN terms ON terms.rowid=d.id' if long else ''
    where=[];params=[]
    if long:
        where.append('terms MATCH ?')
        params.append(' AND '.join('"'+t.replace('"','""')+'"' for t in long))
    for term in folded:
        where.append('instr(d.full_text,?)>0');params.append(term)
    if profession:where.append('d.discipline=?');params.append(profession)
    if stage:where.append('d.stage=?');params.append(stage)
    # Name > specification > profession > project/file/stage, ties in source order.
    rank=[]
    for term in folded:
        rank.append('CASE WHEN instr(d.name,?)>0 THEN 0 WHEN instr(d.specification,?)>0 THEN 1 WHEN instr(d.profession,?)>0 THEN 2 ELSE 3 END')
        params.extend([term,term,term])
    sql='SELECT d.revision_id,d.snapshot_sha256 FROM documents d'+joins
    if where:sql+=' WHERE '+' AND '.join(where)
    sql+=' ORDER BY '+(' + '.join(rank)+', ' if rank else '')+'d.id'
    if limit is not None:sql+=' LIMIT ? OFFSET ?';params.extend([limit,offset])
    elif offset:sql+=' LIMIT -1 OFFSET ?';params.append(offset)
    return sql,params

def query_projection(db,terms,profession='',stage='',limit=None,offset=0):
    sql,params=query_sql(terms,profession,stage,limit,offset)
    return db.execute(sql,params).fetchall()

def read_projection(path):
    return sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro',uri=True,timeout=15)

def ensure_index(actor,force=False,*,actor_is_fresh=False):
    if settings.WORKBENCH_MODE!='registry':raise IngestionError('quotation:报价搜索只使用真实资料环境。')
    if not actor_is_fresh:actor=fresh_actor(actor)
    if not actor:raise IngestionError('quotation:请使用有效账号登录。')
    root=settings.WORKBENCH_ROOT/'quotation-search';reject_links(root);root.mkdir(exist_ok=True)
    path=root/f'actor-{actor.pk}.sqlite3';reject_links(path)
    try:
        with LOCK:
            token=state_token(actor)
            if path.exists() and not force:
                try:
                    with closing(read_projection(path)) as db:meta=json.loads(db.execute('SELECT value FROM metadata').fetchone()[0])
                    if meta['schema']==SCHEMA and meta['state_token']==token:return path,meta
                except (sqlite3.Error,ValueError,KeyError,TypeError,IndexError):pass
            from .services import discipline_for,LABELS,STAGES
            for _ in range(2):
                token=state_token(actor)
                records=confirmed_records(actor)
                documents=[document(r,discipline_for(r),LABELS[discipline_for(r)],STAGES.get(r['stage'],r['stage'])) for r in records]
                if state_token(actor)!=token:continue
                fd,temporary=tempfile.mkstemp(prefix='rebuild-',suffix='.sqlite3',dir=root);os.close(fd)
                try:
                    meta=create_projection(temporary,documents,token)
                    if state_token(actor)!=token:continue
                    os.replace(temporary,path);return path,meta
                finally:Path(temporary).unlink(missing_ok=True)
            raise IngestionError('quotation:历史资料正在变化，搜索索引尚未更新，请稍后重新搜索。')
    except (sqlite3.Error,OSError) as exc:
        raise IngestionError('quotation:历史搜索索引暂不可用，请重建索引后重试；不会使用待核价格。') from exc

def lookup(actor,terms,profession='',stage='',limit=None,offset=0,*,actor_is_fresh=False):
    path,_=ensure_index(actor,actor_is_fresh=actor_is_fresh)
    try:
        with closing(read_projection(path)) as db:
            rows=query_projection(db,terms,profession,stage,limit,offset)
        for revision_id,snapshot_sha256 in rows:
            uuid.UUID(revision_id)
            if len(snapshot_sha256)!=64 or any(c not in '0123456789abcdef' for c in snapshot_sha256):
                raise ValueError('invalid projection pointer')
        return rows
    except (sqlite3.Error,ValueError,TypeError,AttributeError) as exc:
        raise IngestionError('quotation:历史搜索索引读取失败，请重建后重试。') from exc
