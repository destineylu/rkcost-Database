"""Local BGE embeddings. A disposable vector cache contains no approval states."""
import hashlib
import json
import sqlite3
import threading
import urllib.request
from pathlib import Path
from django.conf import settings
from django.core.exceptions import ValidationError
from backend.ingestion.storage import reject_links
from .model_runtime import NoRedirect, auth_headers

LOCK = threading.RLock()
MODEL = 'bge-small-zh-v1.5-q8_0'

def embed(texts):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    req = urllib.request.Request(getattr(settings, 'EMBEDDING_ENDPOINT', 'http://127.0.0.1:8891/v1/embeddings'),
        json.dumps({'model': MODEL, 'input': texts}, ensure_ascii=False).encode(), auth_headers())
    try:
        with opener.open(req, timeout=90) as response: data = json.loads(response.read(8000000))
        vectors = [x['embedding'] for x in sorted(data['data'], key=lambda x: x['index'])]
        if len(vectors) != len(texts) or any(len(v) != 512 for v in vectors): raise ValueError('shape')
        return vectors
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValidationError('语义向量服务未就绪，请联系管理员检查独立语义服务') from exc

def scores(actor, texts, query):
    import numpy as np
    root = Path(settings.WORKBENCH_ROOT)/'analysis-vectors'; reject_links(root); root.mkdir(exist_ok=True)
    path = root/f'actor-{actor.pk}.sqlite3'; reject_links(path)
    keys = [hashlib.sha256((MODEL+'|'+text).encode()).hexdigest() for text in texts]
    with LOCK, sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, vector BLOB NOT NULL)')
        cached = dict(db.execute('SELECT key,vector FROM vectors'))
        missing = list(dict.fromkeys(k for k in keys if k not in cached))
        by_key = dict(zip(keys, texts))
        for start in range(0,len(missing),16):
            batch=missing[start:start+16]; vectors=embed([by_key[k] for k in batch])
            for key,vector in zip(batch,vectors):
                raw=np.asarray(vector,dtype='<f4').tobytes();cached[key]=raw
                db.execute('INSERT OR REPLACE INTO vectors VALUES (?,?)',(key,raw))
            db.commit()
    if not keys:return []
    matrix=np.stack([np.frombuffer(cached[k],dtype='<f4') for k in keys])
    query_vector=np.asarray(embed(['为这个句子生成表示以用于检索相关文章：'+query[:500]])[0],dtype='float32')
    norms=np.linalg.norm(matrix,axis=1)*np.linalg.norm(query_vector)
    values=np.divide(matrix@query_vector,norms,out=np.zeros(len(keys)),where=norms!=0)
    if not np.isfinite(values).all():raise ValidationError('语义向量包含非法数值')
    return [round(float(x),6) for x in values]
