"""T07 real source parsing in the explicit local registry. No business approval."""
import hashlib
import json
import os
from pathlib import Path
import sys
import uuid
from collections import Counter

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT)); sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_registry'
import django
django.setup()
from django.core.management import call_command
from django.contrib.auth.models import User, Permission
from backend.core.models import (SourceOccurrence, SourceAsset, Evidence, ExtractionSnapshot,
                                 PricePublication, PriceRevision, SourceGrant)
from backend.core.validation import canonical_digest
from backend.ingestion.registry import import_batch, receipt
from backend.ingestion.storage import LocalStorage, beneath, digest_stream
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.parsers import VERSION, REJECTED_VERSIONS

(ROOT/'docs/parsers').mkdir(parents=True, exist_ok=True)
(ROOT/'data/parsers').mkdir(parents=True, exist_ok=True)
(ROOT/'runtime/registry').mkdir(parents=True, exist_ok=True)
call_command('migrate', verbosity=0)
inventory = json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf8'))
index = {r['id']: r for r in inventory}
t04 = json.loads((ROOT/'eval/candidates/build-manifest.json').read_text(encoding='utf8'))
records = list(t04['source_originals'].values()) + [index[sid] for sid in ['F2147','F0040','F0568','F0002']]
manifest = {'version': 'T07-pilot-v1', 'scope': '20 T06 originals plus 4 explicit coverage samples',
            'records': records, 'business_approved': False}
manifest_file = ROOT/'data/parsers/pilot-manifest.json'
if manifest_file.exists() and json.loads(manifest_file.read_text(encoding='utf8')) != manifest:
    raise RuntimeError('Pilot manifest changed; preserve old version and choose a new manifest version')
manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2)+'\n', encoding='utf8')
storage = LocalStorage(ROOT/'runtime/registry/evidence')
actor, created = User.objects.get_or_create(username='system-t07-private-parser', defaults={'is_staff':False})
if created: actor.set_unusable_password(); actor.save()
if actor.has_usable_password() or actor.is_staff or actor.is_superuser:
    raise RuntimeError('Do not silently reuse a changed technical account')
actor.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=['add_sourceasset','add_extractionsnapshot']))
actor = User.objects.get(pk=actor.pk)


def original_hashes():
    result = {}
    for r in records:
        with beneath(ROOT,r['path']).open('rb') as stream:
            pair = digest_stream(stream)
        assert pair == (r['sha256'],r['bytes']),r['id']
        result[r['id']] = pair
    return result


before = original_hashes()
batch = import_batch(records=records,namespace='inventory-v1',idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T07-register:'+canonical_digest(manifest)),actor=actor,source_root=ROOT,storage=storage)
assert batch.state == 'complete',receipt(batch)
source_reports = []
for r in records:
    occurrence = SourceOccurrence.objects.get(registry_namespace='inventory-v1',registry_id=r['id'])
    snapshot = parse_occurrence(occurrence.id,actor=actor,storage=storage)
    data = snapshot.payload['data']
    source_reports.append({'source_id':r['id'],'original_path':r['path'],'input_sha256':r['sha256'],
        'occurrence_id':str(occurrence.id),'snapshot_id':str(snapshot.id),'parser_version':snapshot.parser_version,
        'payload_sha256':snapshot.payload_sha256,'state':snapshot.state,'warnings':data['warnings'],
        'worksheet_count':len(data.get('sheets',[])),'physical_cell_count':data.get('physical_cell_count',0),
        'body_block_count':len(data.get('body',[])),'evidence_count':Evidence.objects.filter(
            occurrence=occurrence,extraction_version=snapshot.parser_version).count()})
    print(json.dumps({k:source_reports[-1][k] for k in ['source_id','state','worksheet_count','evidence_count']},ensure_ascii=False),flush=True)
counts_before = {'snapshots':ExtractionSnapshot.objects.count(),'evidence':Evidence.objects.count()}
for r in records:
    occurrence = SourceOccurrence.objects.get(registry_namespace='inventory-v1',registry_id=r['id'])
    parse_occurrence(occurrence.id,actor=actor,storage=storage)
assert counts_before == {'snapshots':ExtractionSnapshot.objects.count(),'evidence':Evidence.objects.count()}
after = original_hashes(); assert before == after
assert PricePublication.objects.count() == PriceRevision.objects.count() == SourceGrant.objects.count() == 0
result = {'task':'T07','environment':'explicit local SQLite registry, not a production deployment',
    'source_count':len(records),'state_counts':dict(Counter(s['state'] for s in source_reports)),
    'original_and_controlled_sources_verified':len(records),'originals_unchanged':True,
    'repeat_added_snapshots_or_evidence':0,'controlled_assets':SourceAsset.objects.count(),
    'snapshots':ExtractionSnapshot.objects.count(),'new_parser_evidence_count':sum(s['evidence_count'] for s in source_reports),
    'current_parser_version':VERSION,'current_version_snapshots':ExtractionSnapshot.objects.filter(parser_version=VERSION).count(),
    'rejected_parser_versions':REJECTED_VERSIONS,
    'real_business_approved_prices':0,'source_grants':0,'sources':source_reports}
(ROOT/'docs/parsers/pilot-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='sources'},ensure_ascii=False))
