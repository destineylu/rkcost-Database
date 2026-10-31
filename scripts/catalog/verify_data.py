"""Reopen originals/copies and verify all T09 pointers and preserved snapshots."""
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_registry'
import django
django.setup()
from django.apps import apps
from django.contrib.auth.models import User
from django.db.migrations.recorder import MigrationRecorder
from backend.core.models import (SourceAsset,SourceOccurrence,Evidence,ExtractionSnapshot,ContractVersion,
    CatalogChange,DocumentLinkRevision,SourceGrant,PriceRevision,PricePublication,AuditEvent)
from backend.core.validation import canonical_digest
from backend.catalog.identity import observe_text,filename_observations
from backend.catalog.linking import current_link,propose_links
from backend.ingestion.storage import LocalStorage,beneath,digest_stream
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.parsers import VERSION

DATA=ROOT/'data/catalog';OUT=ROOT/'docs/catalog'
read=lambda p:json.loads((ROOT/p).read_text(encoding='utf8'))
checks=[]
def check(name,condition):
    checks.append({'name':name,'passed':bool(condition)})
    if not condition:raise AssertionError(name)
storage=LocalStorage(ROOT/'runtime/registry/evidence')
manifest=read('data/catalog/input-manifest.json');sources=read('data/catalog/identity-observations-v2.json')
rows=read('data/catalog/link-candidates-v4.json');initial=read('data/catalog/link-candidates.json')
check('fixed 27 unique inputs',len(manifest['records'])==27==len({r['id'] for r in manifest['records']}))
actor=User.objects.get(username='system-t07-private-parser')
check('technical actor cannot confirm or publish',not actor.has_perm('core.confirm_catalog_link') and not actor.has_perm('core.publish_price') and not actor.has_usable_password() and not actor.is_staff and not actor.is_superuser)
for record in manifest['records']:
    with beneath(ROOT,record['path']).open('rb') as f:check('original SHA+size '+record['id'],digest_stream(f)==(record['sha256'],record['bytes']))
    occ=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id=record['id'])
    check('occurrence original identity '+record['id'],occ.original_path==record['path'] and occ.asset.sha256==record['sha256'] and occ.cluster_id is None)
    with storage.open_verified(occ.asset.storage_key,occ.asset.sha256,occ.asset.size_bytes):check('controlled copy '+record['id'],True)
for snapshot in ExtractionSnapshot.objects.all():
    check('snapshot digest '+str(snapshot.id),snapshot.payload_sha256==canonical_digest(snapshot.payload) and snapshot.input_sha256==snapshot.occurrence.asset.sha256)
baseline_count=ExtractionSnapshot.objects.count()
for old in read('docs/catalog/input-verification.json')['new_parses']:
    occ=SourceOccurrence.objects.get(registry_namespace='inventory-v1',registry_id=old['source_id'])
    snapshot=parse_occurrence(occ.id,actor=actor,storage=storage)
    check('new parse replay '+old['source_id'],str(snapshot.id)==old['snapshot_id'] and snapshot.payload_sha256==old['payload_sha256'] and snapshot.state==old['state'])
check('parse replay adds no snapshots',ExtractionSnapshot.objects.count()==baseline_count)
for source in sources:
    occ=SourceOccurrence.objects.get(pk=source['occurrence_id'])
    check('identity source SHA '+source['source_id'],occ.asset.sha256==source['source_sha256'])
    expected=filename_observations(source['path'],source['registration_evidence_id'])
    for proof in Evidence.objects.filter(occurrence=occ,extraction_version=VERSION):
        if proof.raw_text:expected+=observe_text(proof.raw_text,proof.id,proof.locator)
    actual=[o for o in source['observations'] if Evidence.objects.get(pk=o['evidence_id']).extraction_version!='T09-visual-v1']
    check('identity excerpt replay '+source['source_id'],sorted(expected,key=canonical_digest)==sorted(actual,key=canonical_digest))
    for observation in source['observations']:
        proof=Evidence.objects.get(pk=observation['evidence_id'])
        check('identity proof '+source['source_id']+' '+observation['field'],proof.occurrence_id==occ.id and proof.locator==observation['locator'] and observation['business_confirmed'] is False)
for render in read('data/catalog/rendered-identity-pages.json'):
    image=render['image'];path=beneath(ROOT/'runtime/registry/ocr-images',image['key'])
    with path.open('rb') as f:check('identity image p'+str(image['page']),digest_stream(f)==(image['sha256'],image['bytes']))
    check('identity image source '+str(image['page']),SourceAsset.objects.filter(sha256=render['source_sha256']).exists())
for old in initial:
    revision=DocumentLinkRevision.objects.get(pk=old['revision_id'])
    check('initial association preserved '+old['source_id'],revision.state==old['state'] and revision.reasoning==old['reasoning'] and revision.revision==1)
for row in rows:
    revision=DocumentLinkRevision.objects.select_related('occurrence','change').get(pk=row['revision_id'])
    check('current association '+row['source_id'],current_link(revision.occurrence_id).id==revision.id and revision.revision==4 and revision.reasoning==row['reasoning'] and revision.state==row['state'] and str(revision.contract_id) == str(row['contract_id']))
    check('association proof list '+row['source_id'],revision.evidence_ids==row['evidence_ids'] and Evidence.objects.filter(pk__in=row['evidence_ids']).count()==len(row['evidence_ids']))
    check('no automatic authority '+row['source_id'],row['business_approved'] is False and row['reasoning']['authority_confirmed'] is False)
for change in CatalogChange.objects.all():
    check('association request hash '+str(change.id),canonical_digest(change.request)==change.request_sha256)
    check('association atomic receipt '+str(change.id),change.revisions.count()==len(change.request['entries'])==27 and AuditEvent.objects.filter(operation='catalog.propose',entity_id=change.id,idempotency_key=change.idempotency_key).count()==1)
    counts=(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
    replay=propose_links(entries=change.request['entries'],actor=change.actor,reason=change.request['reason'],idempotency_key=change.idempotency_key)
    check('all proposal receipts replay '+str(change.id),replay.id==change.id and counts==(CatalogChange.objects.count(),DocumentLinkRevision.objects.count()))
for packet in ['link-candidates-v2.json','link-candidates-v3.json']:
    for old in read('data/catalog/'+packet):
        revision=DocumentLinkRevision.objects.get(pk=old['revision_id'])
        check('intermediate packet preserved '+packet+' '+old['source_id'],revision.reasoning==old['reasoning'] and revision.state==old['state'] and revision.relation_kind==old['relation_kind'])
for packet in ['association-review.csv','association-review-v2.csv','association-review-v3.csv','association-review-v4.csv']:
    with (DATA/packet).open(encoding='utf-8-sig',newline='') as f:review=list(csv.DictReader(f))
    check('review packet source set '+packet,len(review)==27 and {r['source_id'] for r in review}=={r['source_id'] for r in rows})
    check('no invented human decisions '+packet,all(not r[k] for r in review for k in ['reviewer','decision','reviewed_at']))
for path,digest in read('docs/catalog/pilot-verification.json')['frozen_input_sha256'].items():
    check('frozen input '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest)
check('only candidate contracts',ContractVersion.objects.count()==3 and not ContractVersion.objects.exclude(authority_state='candidate',applicability_confirmed=False,validity_from=None,validity_to=None).exists())
check('no real grant or published/revised price',SourceGrant.objects.count()==PricePublication.objects.count()==PriceRevision.objects.count()==0)
check('association history size',CatalogChange.objects.count()==4 and DocumentLinkRevision.objects.count()==108 and DocumentLinkRevision.objects.filter(next_revision__isnull=True).count()==27)
check('migration 0004 applied',MigrationRecorder.Migration.objects.filter(app='core',name='0004_catalog_links').exists())
with (OUT/'schema-fields.csv').open(encoding='utf-8-sig',newline='') as f:fields=list(csv.DictReader(f))
models=list(apps.get_app_config('core').get_models())
check('22 models / 250 documented fields',len(models)==22 and len(fields)==250 and {f['entity'] for f in fields}=={m.__name__ for m in models})
result={'task':'T09','checks_passed':len(checks),'checks':checks,'scope':'27 selected originals; not the full archive',
    'persistent_counts':{'assets':SourceAsset.objects.count(),'occurrences':SourceOccurrence.objects.count(),
        'extraction_snapshots':ExtractionSnapshot.objects.count(),'evidence':Evidence.objects.count(),
        'contracts':ContractVersion.objects.count(),'catalog_changes':CatalogChange.objects.count(),'document_link_revisions':DocumentLinkRevision.objects.count(),
        'current_document_links':27,'confirmed_document_links':0,'source_grants':0,'price_revisions':0,'price_publications':0},
    'formal_matching_accuracy':None,'independent_gold_count':0,'business_gate_G1_passed':False,'HTTP_verified':False,'PostgreSQL_executed':False}
(OUT/'data-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False,indent=2))
