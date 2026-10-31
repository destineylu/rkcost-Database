"""Private content-addressed mapping packages, separate for registry and demo."""
import hashlib
import json
import os
import re
from pathlib import Path
import tempfile
from backend.ingestion.storage import IngestionError,beneath,reject_links
from .mapping import SCHEMA,FIELDS

MAX_BYTES=8*1024*1024

def validate(package):
    if not isinstance(package,dict) or package.get('schema')!=SCHEMA or package.get('business_approved') is not False or package.get('publishable') is not False:
        raise IngestionError('price_mapping_invalid')
    rows=package.get('records')
    if not isinstance(rows,list) or len(rows)>1000 or len({r.get('id') for r in rows if isinstance(r,dict)})!=len(rows):raise IngestionError('price_mapping_invalid')
    for r in rows:
        required={'id','source_id','occurrence_id','source_sha256','filename','association','stage','text_kind',
            'name_candidate','specification_candidate','unit_candidate','unit_price_candidate','zone_candidate',
            'source_evidence_id','ocr_evidence_id','row_locator','extraction_snapshot_id','extraction_payload_sha256',
            'fields','gaps','numeric_difference_count','precision_issue_count'}
        fields=r.get('fields');association=r.get('association');locator=r.get('row_locator')
        if not required.issubset(r) or not isinstance(r.get('id'),str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,200}',r['id']):
            raise IngestionError('price_mapping_invalid')
        if not isinstance(association,dict) or not {'revision_id','contract_id','cluster_key'}.issubset(association) or not isinstance(locator,dict):
            raise IngestionError('price_mapping_invalid')
        if r['text_kind'] not in ['original_saved_excel_cells','visual_summary_not_verbatim'] or locator.get('kind') not in ['excel','pdf']:
            raise IngestionError('price_mapping_invalid')
        if not isinstance(r['gaps'],list) or any(not isinstance(g,str) for g in r['gaps']) or not isinstance(fields,list) or any(not isinstance(f,dict) for f in fields):
            raise IngestionError('price_mapping_invalid')
        if r.get('business_approved') is not False or r.get('publishable') is not False or set(f.get('key') for f in fields)!=set(FIELDS) or len(fields)!=6:
            raise IngestionError('price_mapping_invalid')
        for f in fields:
            if not {'key','label','candidate_text','source_text','locator','evidence_id','issues'}.issubset(f) or not isinstance(f['locator'],dict) or not isinstance(f['issues'],list):
                raise IngestionError('price_mapping_invalid')
            if any(value is not None and not isinstance(value,str) for value in [f['candidate_text'],f['source_text']]):raise IngestionError('price_mapping_invalid')
    return package

def write_package(root,package):
    validate(package);root=Path(root);reject_links(root);root.mkdir(parents=True,exist_ok=True)
    raw=json.dumps(package,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode('utf8')
    if len(raw)>MAX_BYTES:raise IngestionError('price_mapping_too_large')
    sha=hashlib.sha256(raw).hexdigest();target=beneath(root,sha+'.json')
    try:
        with target.open('xb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
    except FileExistsError:
        if target.read_bytes()!=raw:raise IngestionError('price_mapping_corrupt')
    pointer=json.dumps({'sha256':sha,'schema':SCHEMA},sort_keys=True).encode('utf8');active=beneath(root,'active.json')
    if not active.exists() or active.read_bytes()!=pointer:
        with tempfile.NamedTemporaryFile(dir=root,delete=False) as stream:
            staged=Path(stream.name);stream.write(pointer);stream.flush();os.fsync(stream.fileno())
        try:os.replace(staged,active)
        finally:staged.unlink(missing_ok=True)
    return sha

def load_package(root):
    try:
        active=beneath(root,'active.json')
        if not active.exists():return {'schema':SCHEMA,'records':[],'business_approved':False,'publishable':False}
        if active.stat().st_size>512:raise ValueError
        pointer=json.loads(active.read_text(encoding='utf8'));sha=pointer['sha256']
        if set(pointer)!={'sha256','schema'} or pointer['schema']!=SCHEMA or not isinstance(sha,str) or not re.fullmatch('[0-9a-f]{64}',sha):raise ValueError
        path=beneath(root,sha+'.json')
        if path.stat().st_size>MAX_BYTES:raise ValueError
        raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=sha:raise ValueError
        return validate(json.loads(raw))
    except (OSError,ValueError,KeyError,TypeError,AttributeError):raise IngestionError('price_mapping_unavailable') from None
