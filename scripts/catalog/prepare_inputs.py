"""Register only the three missing 086 documents; originals stay read only."""
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from django.contrib.auth.models import User
from backend.core.models import SourceOccurrence,ExtractionSnapshot,SourceGrant,PriceRevision,PricePublication
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,beneath,digest_stream
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence

OUT=ROOT/'docs/catalog';OUT.mkdir(parents=True,exist_ok=True)
DATA=ROOT/'data/catalog';DATA.mkdir(parents=True,exist_ok=True)
inventory={r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))}
old=json.loads((ROOT/'data/parsers/pilot-manifest.json').read_text(encoding='utf8'))['records']
records=old+[inventory[s] for s in ['F3526','F3527','F3528']]
manifest={'version':'T09-input-v1','records':records,'business_approved':False}
path=DATA/'input-manifest.json'
if path.exists() and json.loads(path.read_text(encoding='utf8'))!=manifest:raise RuntimeError('New input version required')
path.write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
actor=User.objects.get(username='system-t07-private-parser')
assert not actor.is_staff and not actor.is_superuser and not actor.has_usable_password()
storage=LocalStorage(ROOT/'runtime/registry/evidence')
before={}
for r in records:
    with beneath(ROOT,r['path']).open('rb') as f:pair=digest_stream(f)
    assert pair==(r['sha256'],r['bytes']);before[r['id']]=pair
batch=import_batch(records=records[-3:],namespace='inventory-v1',idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T09-input:'+canonical_digest(manifest)),actor=actor,source_root=ROOT,storage=storage)
assert batch.state=='complete'
results=[]
for r in records[-3:]:
    occurrence=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id=r['id'])
    snap=parse_occurrence(occurrence.id,actor=actor,storage=storage)
    results.append({'source_id':r['id'],'snapshot_id':str(snap.id),'payload_sha256':snap.payload_sha256,
        'state':snap.state,'parser_version':snap.parser_version,'warnings':snap.payload['data']['warnings']})
    print(json.dumps(results[-1],ensure_ascii=False),flush=True)
for r in records:
    with beneath(ROOT,r['path']).open('rb') as f:assert digest_stream(f)==before[r['id']]
assert SourceGrant.objects.count()==PriceRevision.objects.count()==PricePublication.objects.count()==0
(OUT/'input-verification.json').write_text(json.dumps({'task':'T09-input','source_count':len(records),
    'new_source_count':3,'source_originals_unchanged':True,'business_approved':False,'new_parses':results},ensure_ascii=False,indent=2)+'\n',encoding='utf8')
