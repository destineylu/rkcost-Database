"""Synthetic PDF/account fixture only, isolated from all real source files."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import uuid
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth.models import User,Permission
from django.core.management import call_command
from django.db import transaction
from PIL import Image,ImageDraw,ImageFont
from backend.core.models import SourceAsset,SourceOccurrence,Evidence,SourceGrant,CaseCluster,ContractVersion,DocumentLinkRevision,CatalogChange,PricePublication
from backend.ingestion.storage import LocalStorage
from backend.catalog.linking import propose_links
from backend.catalog.identity import observe_text
call_command('migrate',verbosity=0)
root=settings.WORKBENCH_ROOT
assert root.resolve()==(ROOT/'runtime/workbench-demo').resolve()
credentials_path=root/'access.json'
if credentials_path.exists():
    credentials=json.loads(credentials_path.read_text(encoding='utf8'))
    for username,password in credentials['accounts'].items():assert User.objects.get(username=username).check_password(password)
else:
    accounts={name:secrets.token_urlsafe(16) for name in ['demo-reviewer','demo-reader','demo-empty']}
    with transaction.atomic():
        for name,password in accounts.items():User.objects.create_user(username=name,password=password)
    credentials={'url':'http://127.0.0.1:8767/','accounts':accounts,'synthetic_only':True}
    with credentials_path.open('x',encoding='utf8') as stream:json.dump(credentials,stream,ensure_ascii=False,indent=2)
actor,created=User.objects.get_or_create(username='demo-private-loader')
if created:actor.set_unusable_password();actor.save()
actor.user_permissions.add(Permission.objects.get(codename='add_catalogchange',content_type__app_label='core'))
reviewer=User.objects.get(username='demo-reviewer');reader=User.objects.get(username='demo-reader')
reviewer.user_permissions.add(*Permission.objects.filter(codename__in=['add_catalogchange','confirm_catalog_link'],content_type__app_label='core'))
originals=root/'originals';originals.mkdir(exist_ok=True);store=LocalStorage(root/'evidence')
font_path=Path('C:/Windows/Fonts/msyh.ttc')
font=ImageFont.truetype(str(font_path),23);small=ImageFont.truetype(str(font_path),18)
specs=[('示例甲合同正文',0,'contract_text'),('示例乙合同正文',1,'contract_text'),('示例丙框架正文',2,'contract_text'),
    ('示例甲报价附件',0,'quote_attachment'),('示例甲报价说明',0,'pricing_explanation'),('示例甲技术要求',0,'technical_requirement'),
    ('示例乙报价附件',1,'quote_attachment'),('示例乙明细清单',1,'boq_detail'),('示例乙汇总附件',1,'summary_attachment'),
    ('示例丙报价附件',2,'quote_attachment'),('示例丙技术要求待补',2,'technical_requirement'),('尚未确定归属的示例资料',None,'unclassified')]
case_names=['示例甲 · 租区恢复','示例乙 · 装修改造','示例丙 · 维修框架']
proofs=[];occurrences=[];texts=[]
for n,(name,case,role) in enumerate(specs):
    sid=f'DEMO{n+1:02}';filename=sid+' '+name+'.pdf';path=originals/filename
    text='合成操作样例，不是真实合同或报价。\n'+f'资料：{name}\n'+f'工程名称：{case_names[case] if case is not None else "尚未核实"}\n甲方：示例物业单位（合成）\n乙方：示例施工单位（合成）\n'
    text+='此资料未提供业务价格、实际工程量、签署日期或权威结论。\n'
    if n==10:text+='示例疑点：技术范围尚未补齐，需要进一步核对。\n'
    if not path.exists():
        image=Image.new('RGB',(1000,1400),'white');draw=ImageDraw.Draw(image)
        draw.rectangle((55,55,945,1345),outline='#d9dfd2',width=2)
        draw.text((88,98),'原文核对 / SYNTHETIC SOURCE',font=font,fill='#245645')
        draw.line((88,165,910,165),fill='#d9dfd2',width=2)
        for line_no,line in enumerate(text.splitlines()):draw.text((88,220+line_no*54),line,font=small,fill='#3c4c3b')
        draw.text((88,1250),sid+' / DEMO ONLY',font=small,fill='#879376');image.save(path,'PDF',resolution=110);image.close()
    raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    key,ext=store.ingest(originals,{'path':filename,'sha256':sha,'bytes':len(raw),'extension':'.pdf'})
    asset,_=SourceAsset.objects.get_or_create(sha256=sha,defaults={'size_bytes':len(raw),'extension':ext,'storage_key':key,'verified_sha256':sha})
    occurrence,_=SourceOccurrence.objects.get_or_create(registry_namespace='T10-synthetic-demo',registry_id=sid,
        defaults={'asset':asset,'original_path':filename})
    proof,_=Evidence.objects.get_or_create(occurrence=occurrence,key='demo-page-1',extraction_version='T10-synthetic-v1',
        defaults={'locator_raw':'Synthetic PDF p1, not real business evidence','locator':{'kind':'pdf','page':1},
            'extraction_method':'synthetic_demo_fixture','raw_text':text,'raw_observation':{'extraction_state':'partial','synthetic_only':True,'business_approved':False}})
    for person,can_review in [(reviewer,True),(reader,False)]:SourceGrant.objects.get_or_create(user=person,occurrence=occurrence,defaults={'can_review':can_review})
    occurrences.append(occurrence);proofs.append(proof);texts.append(text)
contracts=[]
for n,name in enumerate(case_names):
    cluster,_=CaseCluster.objects.get_or_create(key='demo-'+str(n),defaults={'name':name,'kind':'framework' if n==2 else 'project'})
    contract,_=ContractVersion.objects.get_or_create(cluster=cluster,version=1,
        defaults={'name':name,'primary_evidence':proofs[n],'snapshot':{'synthetic_only':True,'business_approved':False}})
    contracts.append(contract)
entries=[]
for n,(name,case,role) in enumerate(specs):
    contract=contracts[case] if case is not None else None
    observations=[]
    for line in texts[n].splitlines():observations+=observe_text(line,proofs[n].id,proofs[n].locator)
    blockers=['demo_binding_pending'] if contract else ['outside_current_case_scope']
    if n==10:blockers+=['demo_scope_pending']
    entries.append({'occurrence_id':str(occurrences[n].id),'expected_revision_id':None,
        'cluster_id':str(contract.cluster_id) if contract else None,'contract_id':str(contract.id) if contract else None,
        'relation_kind':role,'state':'conflicted' if n==10 else 'candidate' if contract else 'unknown',
        'reasoning':{'reasons':['demo_source_package'],'blockers':blockers,'observations':observations,'synthetic_only':True,'authority_confirmed':False},
        'evidence_ids':sorted({str(proofs[n].id),str(contract.primary_evidence_id)}) if contract else [str(proofs[n].id)]})
key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-synthetic-demo-v1')
# Do not reset user changes. The fixed initial proposal replays its original receipt.
change=propose_links(entries=entries,actor=actor,reason='T10 isolated synthetic fixture, not a real approval',idempotency_key=key)
assert SourceOccurrence.objects.filter(registry_namespace='T10-synthetic-demo').count()==12 and not PricePublication.objects.exists()
print(json.dumps({'demo_sources':12,'demo_cases':3,'initial_change_id':str(change.id),
    'credentials_file':'runtime/workbench-demo/access.json','real_registry_accessed':False,'business_approval':False},ensure_ascii=False))

