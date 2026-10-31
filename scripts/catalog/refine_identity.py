"""Append corrected identity projection and associations; retain all old packets."""
import csv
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
from backend.core.models import Evidence,CatalogChange,DocumentLinkRevision,SourceGrant,PriceRevision,PricePublication
from backend.core.validation import canonical_digest
from backend.ingestion.parsers import VERSION as NATIVE_VERSION
from backend.catalog.identity import observe_text,filename_observations,VERSION
from backend.catalog.proposals import propose
from backend.catalog.linking import propose_links
DATA=ROOT/'data/catalog';OUT=ROOT/'docs/catalog'
read=lambda name:json.loads((DATA/name).read_text(encoding='utf8'))
sources=[]
for old in read('identity-observations.json'):
    observations=filename_observations(old['path'],old['registration_evidence_id'])
    for proof in Evidence.objects.filter(occurrence_id=old['occurrence_id'],extraction_version=NATIVE_VERSION):
        if proof.raw_text:observations+=observe_text(proof.raw_text,proof.id,proof.locator)
    observations+=[o for o in old['observations'] if Evidence.objects.get(pk=o['evidence_id']).extraction_version=='T09-visual-v1']
    sources.append({**old,'identity_extractor':VERSION,'observations':observations})
byid={r['source_id']:r for r in sources}
roots=[{**r,'identity_extractor':VERSION,'observations':byid[r['source_id']]['observations']} for r in read('case-roots.json')]
previous={r['source_id']:r for r in read('link-candidates-v2.json')};entries=[];candidates=[]
for source in sources:
    old=previous[source['source_id']];result=propose(source,roots,policy_version='T09-proposals-v3')
    root=next((r for r in roots if r['cluster_key']==result['cluster_key']),None)
    proof_ids={o['evidence_id'] for o in source['observations']}|{source['registration_evidence_id']}
    if root:proof_ids.add(root['primary_evidence_id'])
    reasoning={**old['reasoning'],**result['reasoning'],'observations':source['observations'],'identity_extractor':VERSION}
    entries.append({'occurrence_id':source['occurrence_id'],'expected_revision_id':old['revision_id'],
        'cluster_id':root['cluster_id'] if root else None,'contract_id':result['contract_id'],
        'relation_kind':result['relation_kind'],'state':result['state'],'reasoning':reasoning,'evidence_ids':sorted(proof_ids)})
    candidates.append({**old,**result,'reasoning':reasoning,'evidence_ids':sorted(proof_ids)})
key=uuid.uuid5(uuid.NAMESPACE_URL,'T09-pilot-v3:'+canonical_digest(entries));actor=User.objects.get(username='system-t07-private-parser')
kwargs={'entries':entries,'actor':actor,'reason':'T09 v3: preserve party punctuation and isolate signature-form fragments; retain v1/v2','idempotency_key':key}
change=propose_links(**kwargs);counts=(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
assert propose_links(**kwargs).id==change.id and counts==(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
for row in candidates:
    revision=DocumentLinkRevision.objects.get(change=change,occurrence__registry_id=row['source_id'])
    assert revision.revision==3 and str(revision.supersedes_id)==previous[row['source_id']]['revision_id']
    row.update(revision_id=str(revision.id),change_id=str(change.id))
for name,value in [('identity-observations-v2.json',sources),('case-roots-v2.json',roots),('link-candidates-v3.json',candidates)]:
    path=DATA/name
    if path.exists():assert read(name)==value,'Use a new packet version'
    else:path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
path=DATA/'association-review-v3.csv'
if not path.exists():
    rows=[{'source_id':r['source_id'],'candidate_case':r['cluster_key'],'document_role':r['relation_kind'],'state':r['state'],
        'revision_id':r['revision_id'],'reasons':' | '.join(r['reasoning']['reasons']),'blockers':' | '.join(r['reasoning']['blockers']),
        'reviewer':'','decision':'','corrected_case':'','corrected_version':'','reason':'','resolution_evidence':'','reviewed_at':''} for r in candidates]
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
assert SourceGrant.objects.count()==PriceRevision.objects.count()==PricePublication.objects.count()==0
result={'task':'T09-v3','sources':len(candidates),'catalog_changes':counts[0],'document_link_revisions':counts[1],
    'state_counts':{s:sum(r['state']==s for r in candidates) for s in ['candidate','conflicted','unknown','confirmed']},
    'title_level_review_count':sum('title_granularity_requires_review' in r['reasoning']['blockers'] for r in candidates),
    'signature_form_lines_kept_separate':sum(o['field']=='party_form_line' for r in sources for o in r['observations']),
    'old_packets_preserved':True,'replay_added_facts':0,'change_id':str(change.id),'request_sha256':change.request_sha256,
    'source_grants':0,'price_publications':0,'contract_authority_confirmed':False,'HTTP_verified':False}
(OUT/'identity-refinement-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(result,ensure_ascii=False,indent=2))
