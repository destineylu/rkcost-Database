"""Add three NEW synthetic sources only; never reset prior demo associations/edits."""
import hashlib,json,os,sys,uuid,zipfile
from pathlib import Path
from xml.sax.saxutils import escape
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth.models import User,Permission
from django.core.management import call_command
from PIL import Image,ImageDraw,ImageFont
from backend.core.models import SourceAsset,SourceOccurrence,Evidence,SourceGrant,ContractVersion,PriceDraftRevision,PricePublication
from backend.core.validation import canonical_digest
from backend.ingestion.storage import LocalStorage
from backend.ingestion.parsers.service import parse_occurrence
from backend.catalog.linking import propose_links,current_link
from backend.pricing.mapping import build_mapping,FIELDS
from backend.pricing.package import write_package
assert settings.WORKBENCH_ROOT.resolve()==(ROOT/'runtime/workbench-demo').resolve()
call_command('migrate','core','0005_price_draft_revision',verbosity=0)
root=settings.WORKBENCH_ROOT;originals=root/'originals';store=LocalStorage(root/'evidence')
actor=User.objects.get(username='demo-private-loader')
actor.user_permissions.add(Permission.objects.get(codename='add_extractionsnapshot',content_type__app_label='core'));actor=User.objects.get(pk=actor.pk)
reviewer=User.objects.get(username='demo-reviewer');reader=User.objects.get(username='demo-reader')
reviewer.user_permissions.add(Permission.objects.get(codename='add_pricedraftrevision',content_type__app_label='core'))
contract=ContractVersion.objects.get(cluster__key='demo-1',version=1)
sheet='合成价格核对'
values={8:['合成红外报警安装','合成样例，供字段更正走查','套','2','134.63999999999999','269.27999999999997'],
        9:['合成措施缺价行',None,'项',None,None,None]}
path=originals/'DEMOPR01 合成价格清单.xlsx'
if not path.exists():
    ns='http://schemas.openxmlformats.org/spreadsheetml/2006/main';cells=[]
    for row,vals in values.items():
        line=[]
        for col,value in zip('CDEFGH',vals):
            ref=col+str(row)
            line.append(f'<c r="{ref}"/>' if value is None else f'<c r="{ref}"><v>{value}</v></c>' if col in 'FGH' else f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>')
        cells.append(f'<row r="{row}">'+''.join(line)+'</row>')
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as book:
        book.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
        book.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr('xl/workbook.xml',f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="{sheet}" sheetId="1" r:id="r1"/></sheets></workbook>')
        book.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        book.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{ns}"><sheetData>'+''.join(cells)+'</sheetData></worksheet>')
paths=[path]
for sid,label in [('DEMOPR02','合成扫描缺证'),('DEMOPR03','合成未知报价')]:
    p=originals/(sid+' '+label+'.pdf')
    if not p.exists():
        image=Image.new('RGB',(1000,1400),'white');draw=ImageDraw.Draw(image);font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',24)
        for n,text in enumerate(['合成价格候选 / DEMO ONLY',label,'本页为人工构造的操作样例，不是真实历史合同。','子目1.1  合成扫描项目  单位：项', '单价：仅作摘录候选，未逐字段核实' if sid=='DEMOPR02' else '单价：未知，不能填零','仅用于测试缺证问题和候选修订，不产生批准价。']):draw.text((70,100+70*n),text,font=font,fill='#245645')
        image.save(p,'PDF',resolution=110);image.close()
    paths.append(p)
sources=[];registrations=[]
for p in paths:
    sid=p.name.split(' ')[0];raw=p.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    key,ext=store.ingest(originals,{'path':p.name,'sha256':sha,'bytes':len(raw),'extension':p.suffix})
    asset,_=SourceAsset.objects.get_or_create(sha256=sha,defaults={'size_bytes':len(raw),'extension':ext,'storage_key':key,'verified_sha256':sha})
    source,created=SourceOccurrence.objects.get_or_create(registry_namespace='T10-B2-synthetic-pricing',registry_id=sid,defaults={'asset':asset,'original_path':p.name})
    assert source.asset_id==asset.id
    proof,_=Evidence.objects.get_or_create(occurrence=source,key='registration',extraction_version='T06-registration-v1',defaults={'locator':{'kind':'file'},'locator_raw':'Synthetic controlled file','extraction_method':'source_registration'})
    for person,review in [(reviewer,True),(reader,False)]:SourceGrant.objects.get_or_create(user=person,occurrence=source,defaults={'can_review':review})
    sources.append(source);registrations.append(proof)
entries=[{'occurrence_id':str(source.id),'expected_revision_id':None,'cluster_id':str(contract.cluster_id),'contract_id':str(contract.id),
    'relation_kind':'boq_detail' if n==0 else 'quote_attachment','state':'candidate','reasoning':{'blockers':['demo_binding_pending'],'synthetic_only':True},
    'evidence_ids':[str(registrations[n].id),str(contract.primary_evidence_id)]} for n,source in enumerate(sources)]
propose_links(entries=entries,actor=actor,reason='Synthetic T10-B2 fixture only, no approval',idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-B2-synthetic-pricing-v1'))
snapshot=parse_occurrence(sources[0].id,actor=actor,storage=store);assert snapshot.state=='parsed'
records=[];refs=[];diff=[];annotations=[]
for n,vals in values.items():
    cid='DEMOPR01-BOQ-r'+str(n);record={'id':cid,'cluster_id':contract.cluster.key,'zone':'合成示例乙','stage':'contract_attachment_candidate','text_kind':'original_saved_excel_cells',
        'evidence':{'source_id':'DEMOPR01','sha256':sources[0].asset.sha256},'business_approved':False,'publishable':False,**dict(zip(FIELDS,vals))}
    for key,column,candidate in [('unit_price_raw','G','134.64'),('amount_raw','H','269.28')]:
        if n==8:
            diff.append({'candidate_id':cid,'field':key,'source_id':'DEMOPR01','coordinate':column+str(n),'original_xml_token':record[key],'previous_candidate_reader_text':candidate});record[key]=candidate
    proof=Evidence.objects.get(occurrence=sources[0],locator__cell_range='C'+str(n)+':H'+str(n),extraction_version='T07-native-v2')
    refs.append({'candidate_id':cid,'source_id':'DEMOPR01','snapshot_id':str(snapshot.id),'row_evidence_id':str(proof.id),
        'field_locators':{key:{'kind':'excel','worksheet':sheet,'cell_range':column+str(n)} for key,column in zip(FIELDS,'CDEFGH')}});records.append(record)
for source,price in [(sources[1],'10.00'),(sources[2],None)]:
    code='1.1' if price is not None else '1.2'
    records.append({'id':source.registry_id+'-'+code,'cluster_id':contract.cluster.key,'zone':'合成示例乙','stage':'framework_quote_attachment','text_kind':'visual_summary_not_verbatim',
        'evidence':{'source_id':source.registry_id,'sha256':source.asset.sha256},'source_fact':{'code':code,'page':1},'business_approved':False,'publishable':False,
        'name':'合成扫描项目（摘要）','specification':'缺逐字段证据','unit_raw':'项','quantity_raw':None,'unit_price_raw':price,'amount_raw':None})
    annotations.append({'code':code,'versions':{source.registry_id:{'page':1,'source_sha256':source.asset.sha256}}})
package=build_mapping(records,refs,diff,annotations,{},namespace='T10-B2-synthetic-pricing')
sha=write_package(root/'price-candidates',package)
assert len(package['records'])==4 and not PricePublication.objects.exists()
out=ROOT/'docs/pricing-revisions';out.mkdir(parents=True,exist_ok=True)
report={'task':'T10-B2','synthetic_new_sources':3,'synthetic_total_sources':SourceOccurrence.objects.count(),'synthetic_candidates':4,
    'native_rows':2,'scan_rows':2,'unknown_prices':2,'mapping_sha256':sha,'prior_demo_records_preserved':True,'existing_draft_count':PriceDraftRevision.objects.count(),
    'demo_price_publications':0,'real_registry_accessed':False}
(out/'demo-setup-verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8');print(json.dumps(report))
