"""Build three candidate case packages; no real confirmation, price or authority."""
import csv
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
from django.core.management import call_command
from django.contrib.auth.models import User,Permission
from backend.core.models import (Evidence,SourceOccurrence,ExtractionSnapshot,CaseCluster,ContractVersion,
    DocumentLinkRevision,CatalogChange,PriceRevision,PricePublication,SourceGrant)
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,beneath,digest_stream
from backend.ingestion.parsers.service import _block_walk
from backend.ingestion.parsers import VERSION as NATIVE_VERSION
from backend.catalog.identity import observe_text_v1 as observe_text,filename_observations
from backend.catalog.proposals import propose
from backend.catalog.linking import propose_links

OUT=ROOT/'docs/catalog';DATA=ROOT/'data/catalog'
call_command('migrate',verbosity=0)
manifest=json.loads((DATA/'input-manifest.json').read_text(encoding='utf8'))
actor=User.objects.get(username='system-t07-private-parser')
assert not actor.has_usable_password() and not actor.is_staff and not actor.is_superuser
actor.user_permissions.add(Permission.objects.get(content_type__app_label='core',codename='add_catalogchange'))
actor=User.objects.get(pk=actor.pk)
assert not actor.has_perm('core.confirm_catalog_link') and not actor.has_perm('core.publish_price')
storage=LocalStorage(ROOT/'runtime/registry/evidence');originals={}
frozen_paths=['eval/candidates/price-records.json','eval/candidates/build-manifest.json',
    'data/gold/framework-086/price-facts.json','data/gold/framework-086/supplement-03/row-review.json',
    'data/parsers/native-row-evidence.json','docs/parsers/numeric-token-differences.json']
frozen={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in frozen_paths}
for r in manifest['records']:
    with beneath(ROOT,r['path']).open('rb') as f:pair=digest_stream(f)
    assert pair==(r['sha256'],r['bytes']);originals[r['id']]=pair

# Visually read after opening all three complete pages on 2026-10-04. These
# excerpts are assistant observations, not independent signed gold or authority.
visual_fields={1:[('contract_number','RK-F-GC-2026-086','approval_sheet'),
    ('project_title','融科资讯中心ABC座腐蚀管道更换工程','approval_sheet_project_context'),
    ('party_a','第一太平融科物业管理（北京）有限公司融科资讯中心分公司','approval_sheet'),
    ('party_b','北京方能机电有限公司','approval_sheet'),
    ('approval_sheet_amount','500,000.00','approval_sheet_nominal_amount_not_final_settlement'),
    ('date_mention','2026-09-01','合同有效期'),('date_mention','2027-08-31','合同有效期'),
    ('listed_attachment','ABC座腐蚀管道更换工程框架协议.docx','listed_filename_not_content_hash'),
    ('listed_attachment','ABC座腐蚀管道更换工程框架协议工程报价说明.docx','listed_filename_not_content_hash'),
    ('listed_attachment','ABC座腐蚀管道更换工程框架协议技术要求.doc','listed_filename_not_content_hash'),
    ('listed_attachment','报价单.pdf','listed_filename_not_content_hash')],
    3:[('contract_number',None,'empty_contract_body_number'),
       ('project_title','融科资讯中心 ABC 座腐蚀管道更换工程','body_visual_candidate'),
       ('party_a','第一太平融科物业管理（北京）有限公司融科资讯中心分公司','body_visual_candidate'),
       ('party_b','北京方能机电有限公司','body_visual_candidate'),
       ('date_mention','2026-09-01','合同有效期'),('date_mention','2027-08-31','合同有效期')]}
scan=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id='F2047')
rendered=json.loads((DATA/'rendered-identity-pages.json').read_text(encoding='utf8'))
visual_observations=[]
for page,fields in visual_fields.items():
    image=next(r['image'] for r in rendered if r['image']['page']==page)
    observation={'source_sha256':scan.asset.sha256,'page_image':image,'extraction_state':'partial',
        'method':'assistant_visual_reading_candidate','business_approved':False,'observed_fields':fields,
        'signature_or_seal_authenticity':'not_verified','full_text_reconciliation':'not_completed'}
    proof,created=Evidence.objects.get_or_create(occurrence=scan,key=f'T09:visual:identity:p{page}',extraction_version='T09-visual-v1',
        defaults={'locator':{'kind':'pdf','page':page},'locator_raw':f'PDF p{page} identity fields; not verbatim full text',
            'extraction_method':'assistant_visual_observation_candidate','raw_observation':observation})
    assert proof.raw_observation==observation
    visual_observations += [{'field':field,'value_raw':value,'basis':basis,'evidence_id':str(proof.id),
        'locator':proof.locator,'business_confirmed':False} for field,value,basis in fields]

sources=[]
for record in manifest['records']:
    sid=record['id'];occ=SourceOccurrence.objects.select_related('asset').get(registry_namespace='inventory-v1',registry_id=sid)
    assert occ.cluster_id is None
    with storage.open_verified(occ.asset.storage_key,occ.asset.sha256,occ.asset.size_bytes):pass
    registration=Evidence.objects.get(occurrence=occ,key='whole-original',extraction_version='T06-registration-v1')
    observations=filename_observations(record['path'],registration.id)
    snapshot=ExtractionSnapshot.objects.get(occurrence=occ,parser_version=NATIVE_VERSION)
    native_proofs={e.locator_raw:e for e in Evidence.objects.filter(occurrence=occ,extraction_version=NATIVE_VERSION)}
    for proof in native_proofs.values():
        if proof.raw_text:observations+=observe_text(proof.raw_text,proof.id,proof.locator)
    if sid=='F2047':observations+=visual_observations
    sources.append({'source_id':sid,'occurrence_id':str(occ.id),'source_sha256':occ.asset.sha256,'path':record['path'],
        'extension':record['extension'],'native_state':snapshot.state,'registration_evidence_id':str(registration.id),
        'worksheets':[s['name'] for s in snapshot.payload['data'].get('sheets',[])],'observations':observations})
byid={s['source_id']:s for s in sources};roots=[]
for key,sid,name,kind in [('A9-restoration','F2140','A9租区装修恢复合同候选','project'),
    ('A5-mixed-contract','F2214','A5装修改造及恢复合同候选（两个范围）','project'),
    ('framework-086','F2047','ABC座腐蚀管道更换框架协议候选','framework')]:
    source=byid[sid];cluster,created=CaseCluster.objects.get_or_create(key=key,defaults={'name':name,'kind':kind})
    assert cluster.identity_status=='candidate' and cluster.name==name and cluster.kind==kind
    title=next(o for o in source['observations'] if o['field']=='project_title')
    primary=Evidence.objects.get(pk=title['evidence_id'])
    number=next((o['value_raw'] for o in source['observations'] if o['field']=='contract_number' and o['value_raw']),None)
    snapshot={'schema_version':'T09-case-v1','candidate_title':title['value_raw'],'identity_observations':source['observations'],
        'business_number_confirmed':False,'authority_confirmed':False,'input_source_sha256':source['source_sha256'],
        'representations_are_not_proven_equal':True,'no_automatic_supersession':True}
    contract,created=ContractVersion.objects.get_or_create(cluster=cluster,version=1,defaults={'name':title['value_raw'],
        'business_number':number,'primary_evidence':primary,'snapshot':snapshot})
    assert contract.snapshot==snapshot and contract.authority_state=='candidate' and not contract.applicability_confirmed
    directories=[str(Path(source['path']).parent).replace('\\','/')]
    if key=='framework-086':directories=[str(Path(byid['F3526']['path']).parent).replace('\\','/')]
    roots.append({'cluster_key':key,'cluster_id':str(cluster.id),'contract_id':str(contract.id),
        'source_id':sid,'observations':source['observations'],'package_directories':directories,'primary_evidence_id':str(primary.id)})

entries=[];candidates=[]
for source in sources:
    result=propose(source,roots,compare_excel_title_as_project=True)
    root=next((r for r in roots if r['cluster_key']==result['cluster_key']),None)
    proof_ids={o['evidence_id'] for o in source['observations']}|{source['registration_evidence_id']}
    if root:proof_ids.add(root['primary_evidence_id'])
    reasoning={**result['reasoning'],'observations':source['observations'],'native_state':source['native_state'],
        'input_sha256':source['source_sha256'],'identity_extractor':'T09-identity-v1'}
    entries.append({'occurrence_id':source['occurrence_id'],'expected_revision_id':None,
        'cluster_id':root['cluster_id'] if root else None,'contract_id':result['contract_id'],
        'relation_kind':result['relation_kind'],'state':result['state'],'reasoning':reasoning,'evidence_ids':sorted(proof_ids)})
    candidates.append({'source_id':source['source_id'],'path':source['path'],'source_sha256':source['source_sha256'],
        'cluster_key':result['cluster_key'],'contract_id':result['contract_id'],'relation_kind':result['relation_kind'],
        'state':result['state'],'reasoning':reasoning,'evidence_ids':sorted(proof_ids),'business_approved':False})

key=uuid.uuid5(uuid.NAMESPACE_URL,'T09-pilot:'+canonical_digest({'manifest':manifest,'entries':entries}))
change=propose_links(entries=entries,actor=actor,reason='T09 fixed small pilot: candidate associations, no business confirmation',idempotency_key=key)
counts=(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
assert propose_links(entries=entries,actor=actor,reason='T09 fixed small pilot: candidate associations, no business confirmation',idempotency_key=key).id==change.id
assert counts==(CatalogChange.objects.count(),DocumentLinkRevision.objects.count())
for source in candidates:
    link=DocumentLinkRevision.objects.get(change=change,occurrence__registry_id=source['source_id'])
    source['revision_id']=str(link.id);source['change_id']=str(change.id)
assert not DocumentLinkRevision.objects.filter(state='confirmed').exists()
assert SourceGrant.objects.count()==PriceRevision.objects.count()==PricePublication.objects.count()==0
assert all(o.cluster_id is None for o in SourceOccurrence.objects.all())
for record in manifest['records']:
    with beneath(ROOT,record['path']).open('rb') as f:assert digest_stream(f)==originals[record['id']]
assert frozen=={p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in frozen_paths}
for name,value in [('identity-observations.json',sources),('case-roots.json',roots),('link-candidates.json',candidates)]:
    path=DATA/name
    if path.exists() and json.loads(path.read_text(encoding='utf8'))!=value:raise RuntimeError('Candidate artifact changed: choose a new packet version')
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
review_path=DATA/'association-review.csv'
if not review_path.exists():
    rows=[{'source_id':r['source_id'],'candidate_case':r['cluster_key'],'document_role':r['relation_kind'],'state':r['state'],
        'revision_id':r['revision_id'],'reasons':' | '.join(r['reasoning']['reasons']),'blockers':' | '.join(r['reasoning']['blockers']),
        'reviewer':'','decision':'','corrected_case':'','corrected_version':'','reason':'','resolution_evidence':'','reviewed_at':''} for r in candidates]
    with review_path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
result={'task':'T09','source_count':len(sources),'case_clusters':len(roots),'contract_versions':ContractVersion.objects.count(),
    'catalog_changes':counts[0],'document_link_revisions':counts[1],'replay_added_facts':0,
    'state_counts':{state:sum(r['state']==state for r in candidates) for state in ['candidate','conflicted','unknown','confirmed']},
    'change_id':str(change.id),'request_sha256':change.request_sha256,'source_identity_not_overwritten':True,
    'originals_and_frozen_inputs_unchanged':True,'frozen_input_sha256':frozen,
    'price_revisions':0,'price_publications':0,'source_grants':0,'contract_authority_confirmed':False,'HTTP_verified':False}
(OUT/'pilot-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='frozen_input_sha256'},ensure_ascii=False,indent=2))
