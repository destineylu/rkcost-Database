"""Preserve v1; append v2 proposals after discovering title-level differences."""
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
from backend.core.models import CatalogChange,DocumentLinkRevision,PricePublication,PriceRevision,SourceGrant
from backend.core.validation import canonical_digest
from backend.catalog.proposals import propose
from backend.catalog.linking import propose_links
DATA=ROOT/'data/catalog';OUT=ROOT/'docs/catalog'
read=lambda name:json.loads((DATA/name).read_text(encoding='utf8'))
sources=read('identity-observations.json');roots=read('case-roots.json');before={r['source_id']:r for r in read('link-candidates.json')}
entries=[];candidates=[]
for source in sources:
    old=before[source['source_id']];result=propose(source,roots,policy_version='T09-proposals-v2')
    root=next((r for r in roots if r['cluster_key']==result['cluster_key']),None)
    reasoning={**old['reasoning'],**result['reasoning']}
    entries.append({'occurrence_id':source['occurrence_id'],'expected_revision_id':old['revision_id'],
        'cluster_id':root['cluster_id'] if root else None,'contract_id':result['contract_id'],
        'relation_kind':result['relation_kind'],'state':result['state'],'reasoning':reasoning,'evidence_ids':old['evidence_ids']})
    candidates.append({**old,**result,'reasoning':reasoning})
key=uuid.uuid5(uuid.NAMESPACE_URL,'T09-pilot-v2:'+canonical_digest(entries))
actor=User.objects.get(username='system-t07-private-parser')
kwargs={'entries':entries,'actor':actor,'reason':'T09 v2: distinguish unit-engineering labels from contract titles; preserve v1', 'idempotency_key':key}
change=propose_links(**kwargs)
counts=(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
assert propose_links(**kwargs).id==change.id and counts==(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
for row in candidates:
    revision=DocumentLinkRevision.objects.get(change=change,occurrence__registry_id=row['source_id'])
    assert revision.revision==2 and str(revision.supersedes_id)==before[row['source_id']]['revision_id']
    row['revision_id']=str(revision.id);row['change_id']=str(change.id)
path=DATA/'link-candidates-v2.json'
if path.exists():assert read(path.name)==candidates,'Use a new packet version'
else:path.write_text(json.dumps(candidates,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
path=DATA/'association-review-v2.csv'
if not path.exists():
    rows=[{'source_id':r['source_id'],'candidate_case':r['cluster_key'],'document_role':r['relation_kind'],'state':r['state'],
        'revision_id':r['revision_id'],'reasons':' | '.join(r['reasoning']['reasons']),'blockers':' | '.join(r['reasoning']['blockers']),
        'reviewer':'','decision':'','corrected_case':'','corrected_version':'','reason':'','resolution_evidence':'','reviewed_at':''} for r in candidates]
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
assert SourceGrant.objects.count()==PriceRevision.objects.count()==PricePublication.objects.count()==0
result={'task':'T09-v2','sources':len(candidates),'catalog_changes':counts[0],'document_link_revisions':counts[1],
    'state_counts':{s:sum(r['state']==s for r in candidates) for s in ['candidate','conflicted','unknown','confirmed']},
    'title_level_review_count':sum('title_granularity_requires_review' in r['reasoning']['blockers'] for r in candidates),
    'initial_revisions_preserved':True,'replay_added_facts':0,'change_id':str(change.id),'request_sha256':change.request_sha256,
    'source_grants':0,'price_publications':0,'contract_authority_confirmed':False,'HTTP_verified':False}
(OUT/'refinement-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(result,ensure_ascii=False,indent=2))
