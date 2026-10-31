"""Idempotent authority service walkthrough on three new controlled synthetic DOCX sources."""
import hashlib,json,os,sys,uuid,zipfile
from pathlib import Path
from xml.sax.saxutils import escape
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.core.management import call_command
from django.contrib.auth.models import User,Permission
from backend.core.models import (CaseCluster,ContractVersion,SourceOccurrence,SourceGrant,Evidence,
    PriceDraftRevision,PriceLine,PriceRevision,PricePublication,ReviewDecision,AuditEvent)
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage,IngestionError
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence
from backend.catalog.authority import save_authority,proof_manifest
from backend.catalog.authority_schema import FIELDS,normalize_request,confirmation_blockers

call_command('migrate',verbosity=0)
root=settings.WORKBENCH_ROOT;assert root.resolve()==(ROOT/'runtime/workbench-demo').resolve()
reviewer=User.objects.get(username='demo-reviewer');reader=User.objects.get(username='demo-reader')
loader=User.objects.get(username='demo-private-loader')
reviewer.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=[
    'propose_contract_authority','confirm_contract_authority']))
loader.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=['add_sourceasset','add_extractionsnapshot']))
reviewer=User.objects.get(pk=reviewer.pk);loader=User.objects.get(pk=loader.pk)
originals=root/'authority-originals';originals.mkdir(exist_ok=True);storage=LocalStorage(root/'evidence')
values={'identity':'合成机房维修协议','business_number':'SYN-AUTH32-A','execution_basis':'合成双方签署观察，仅作工程演示',
    'scope':'合成机房维修','pricing_mode':'unit_rate','validity_from':'2026-01-01','validity_to':'2026-12-31',
    'tax_basis':'included','supply_mode':'contractor_supplied'}
texts={'DEMOAUTH32-A':'合成资料，仅用于工程演示，不是真实合同。\n'+ '\n'.join(k+'：'+v for k,v in values.items()),
    'DEMOAUTH32-B':'合成缺有效期协议；合成双方签署观察，仅作工程演示；未说明有效期，不确认价格适用性。',
    'DEMOAUTH32-X':'合成机房维修协议的补充附件；供材由施工方承担，税已含；仅作工程演示。'}
proofs={};source_items={}
for sid,text in texts.items():
    path=originals/(sid+'.docx')
    if not path.exists():
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'+escape(text)+'</w:t></w:r></w:p></w:body></w:document>')
    raw=path.read_bytes()
    import_batch(records=[{'id':sid,'path':path.name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'extension':'.docx'}],
        namespace='T10-B3.2-synthetic-authority',idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-B3.2-import:'+sid),
        actor=loader,source_root=originals,storage=storage)
    source=SourceOccurrence.objects.get(registry_namespace='T10-B3.2-synthetic-authority',registry_id=sid)
    snap=parse_occurrence(source.id,actor=loader,storage=storage);assert snap.state=='parsed'
    proof=Evidence.objects.get(occurrence=source,extraction_method='source_preserving_parser');proofs[sid]=proof
    for person,review in [(reviewer,True),(reader,False)]:SourceGrant.objects.get_or_create(user=person,occurrence=source,defaults={'can_review':review})
    source_items[sid]={'occurrence_id':str(source.id),'expected_revision_id':None,'evidence_ids':[str(proof.id)],
        'evidence_sha256':{str(proof.id):canonical_digest(proof_manifest(proof))},
        'relation_kind':'contract_text' if sid!='DEMOAUTH32-X' else 'quote_attachment','resolutions':{}}

results=[];failures=[];missing_blockers=[]
for label in ['A','B']:
    sid='DEMOAUTH32-'+label;proof=proofs[sid]
    cluster,_=CaseCluster.objects.get_or_create(key='T10-B3.2-authority-'+label,defaults={'name':'合成权威协议'+label,'kind':'project'})
    base,_=ContractVersion.objects.get_or_create(cluster=cluster,version=1,defaults={'name':'合成初始协议'+label,'primary_evidence':proof,
        'snapshot':{'fixture_only':True,'blockers':['synthetic_signature_review']}})
    observed={f:{'value':values[f],'evidence_id':str(proof.id),'reason':'合成原生正文观察，仅作工程验收'} for f in FIELDS}
    if label=='B':
        for f in FIELDS:
            if f not in ['identity','execution_basis']:observed[f]={'value':None,'evidence_id':None,'reason':None}
        observed['identity']['value']='合成缺有效期协议'
    sources=[source_items[sid]]+([source_items['DEMOAUTH32-X']] if label=='A' else [])
    payload={'expected_version_id':str(base.id),'operation':'candidate','primary_evidence_id':str(proof.id),
        'observations':observed,'sources':sources,'unresolved':['synthetic_signature_review'],'resolutions':{},
        'reason':'合成权威候选服务走查，不批准价格','idempotency_key':str(uuid.uuid5(uuid.NAMESPACE_URL,'T10-B3.2-candidate-'+label))}
    candidate=save_authority(actor=reviewer,cluster_id=cluster.id,payload=payload,storage=storage)
    confirm={**payload,'expected_version_id':str(candidate.id),'operation':'applicability' if label=='A' else 'identity',
        'resolutions':{'synthetic_signature_review':{'reason':'合成签署观察已说明，非真实审批','evidence_id':str(proof.id)}},
        'reason':'合成权威确认服务走查；身份与适用性分别记录，不批准价格',
        'idempotency_key':str(uuid.uuid5(uuid.NAMESPACE_URL,'T10-B3.2-confirm-'+label))}
    if label=='B':
        missing={**confirm,'operation':'applicability','idempotency_key':str(uuid.uuid5(uuid.NAMESPACE_URL,'T10-B3.2-missing-date-rejected'))}
        normalized,_=normalize_request(missing);missing_blockers=confirmation_blockers(normalized)
        try:save_authority(actor=reviewer,cluster_id=cluster.id,payload=missing,storage=storage)
        except IngestionError as exc:
            # On replay the candidate has a successor; either missing-date or stale remains refused.
            assert exc.code in ['authority_observation_required:scope','authority_stale_version'];failures.append(exc.code)
        else:raise AssertionError('Missing date/scope was allowed')
    final=save_authority(actor=reviewer,cluster_id=cluster.id,payload=confirm,storage=storage)
    assert final.authority_state=='confirmed' and final.applicability_confirmed==(label=='A')
    results.append({'case':label,'candidate_id':str(candidate.id),'confirmed_id':str(final.id),'applicability_confirmed':final.applicability_confirmed})
assert PriceDraftRevision.objects.count()==5
assert not any(m.objects.exists() for m in [PriceLine,PriceRevision,PricePublication,ReviewDecision])
out=ROOT/'docs/authority-service';out.mkdir(exist_ok=True)
report={'task':'T10-B3.2','synthetic_sources_added':3,'demo_sources':SourceOccurrence.objects.count(),
    'synthetic_authority_versions':ContractVersion.objects.filter(cluster__key__startswith='T10-B3.2-authority-').count(),
    'service_authority_events':AuditEvent.objects.filter(operation__startswith='contract.authority.').count(),
    'results':results,'rejected_missing_scope_dates':failures,'missing_applicability_blockers':missing_blockers,
    'prior_price_drafts_preserved':5,'formal_prices_and_publications':0,
    'real_registry_accessed':False,'business_approval':False}
(out/'demo-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='results'},ensure_ascii=False))
