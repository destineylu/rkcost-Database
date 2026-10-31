"""Same-package synthetic original DOCX/XLSX, reused by isolated tests and demo setup."""
import hashlib
import uuid
import zipfile
from xml.sax.saxutils import escape
from django.contrib.auth.models import User, Permission
from backend.core.models import CaseCluster, ContractVersion, SourceOccurrence, SourceGrant, Evidence
from backend.core.validation import canonical_digest
from backend.catalog.authority import save_authority, proof_manifest
from backend.catalog.authority_schema import FIELDS as AUTH_FIELDS
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.storage import LocalStorage
from backend.pricing.mapping import build_mapping, FIELDS
from backend.pricing.package import load_package, write_package

NAMESPACE='T10-workflow-synthetic'
CANDIDATE='DEMOWF-BOQ-r2'
VALUES={'name':'合成线槽安装','specification':'合成宽50mm，固定安装','unit_raw':'m',
    'quantity_raw':'2','unit_price_raw':'120.00','amount_raw':'240.00','zone_candidate':'合成机房',
    'tax_basis':'included','supply_mode':'contractor_supplied','business_date':'2026-06-01',
    'currency':'CNY','measurement_basis':'按清单描述的安装延米计量','stage':'contract_signed'}
AUTH_VALUES={'identity':'合成机房安装协议','business_number':'SYN-WF-ONLY',
    'execution_basis':'合成双方签署观察，仅用于工程演示','scope':'合成机房','pricing_mode':'unit_rate',
    'validity_from':'2026-01-01','validity_to':'2026-12-31','tax_basis':'included','supply_mode':'contractor_supplied'}


def grant_permissions(user,codes):
    user.user_permissions.add(*Permission.objects.filter(content_type__app_label='core',codename__in=codes))
    return User.objects.get(pk=user.pk)


def make(root, *, loader, first, second, approver, reader, values=None, fixture_namespace=None, candidate_id=None):
    NAMESPACE = fixture_namespace or globals()['NAMESPACE']
    CANDIDATE = candidate_id or globals()['CANDIDATE']
    values={**VALUES,**(values or {})}
    originals=root/'workflow-originals';originals.mkdir(exist_ok=True)
    storage=LocalStorage(root/'evidence')
    source_dir = originals/'融科'/'ISOLATED_TEST_ONLY'
    if fixture_namespace:
        source_dir = source_dir / fixture_namespace
    source_dir.mkdir(parents=True, exist_ok=True)
    doc=source_dir/'DEMOWF-CONTRACT.docx'
    if not doc.exists():
        texts=['合成资料，仅用于价格复核工程验收，不是真实业务合同。']+[k+'：'+v for k,v in AUTH_VALUES.items()]
        with zipfile.ZipFile(doc,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+''.join('<w:p><w:r><w:t>'+escape(t)+'</w:t></w:r></w:p>' for t in texts)+'</w:body></w:document>')
    book=source_dir/'DEMOWF-BOQ.xlsx'
    columns=list(FIELDS)+['zone_candidate','tax_basis','supply_mode','business_date','currency','measurement_basis','stage']
    if not book.exists():
        s='http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        r='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
        rel='http://schemas.openxmlformats.org/package/2006/relationships'
        with zipfile.ZipFile(book,'w',compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/></Types>')
            z.writestr('_rels/.rels',f'<Relationships xmlns="{rel}"><Relationship Id="r1" Type="{r}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
            z.writestr('xl/workbook.xml',f'<workbook xmlns="{s}" xmlns:r="{r}"><sheets><sheet name="合成清单" sheetId="1" r:id="s1"/></sheets></workbook>')
            z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{rel}"><Relationship Id="s1" Type="{r}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
            rows=''.join('<row r="'+str(n)+'">'+''.join('<c r="'+chr(65+i)+str(n)+'"/>' if value is None else '<c r="'+chr(65+i)+str(n)+'" t="inlineStr"><is><t>'+escape(value)+'</t></is></c>' for i,value in enumerate(row_values))+'</row>' for n,row_values in [(1,columns),(2,[values[k] for k in columns])])
            z.writestr('xl/worksheets/sheet1.xml',f'<worksheet xmlns="{s}"><sheetData>{rows}</sheetData></worksheet>')
    sources={};snapshots={};proofs={}
    for sid,path in [('DEMOWF-CONTRACT',doc),('DEMOWF-BOQ',book)]:
        raw=path.read_bytes()
        # Keep the synthetic source inside the same explicit registry namespace
        # prefix required by history_query's source-authority boundary.
        source_path = path.relative_to(originals).as_posix()
        import_batch(records=[{'id':sid,'path':source_path,'sha256':hashlib.sha256(raw).hexdigest(),
            'bytes':len(raw),'extension':path.suffix}],namespace=NAMESPACE,idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,NAMESPACE+sid),
            actor=loader,source_root=originals,storage=storage)
        source=SourceOccurrence.objects.get(registry_namespace=NAMESPACE,registry_id=sid);sources[sid]=source
        snapshots[sid]=parse_occurrence(source.id,actor=loader,storage=storage)
        assert snapshots[sid].state=='parsed'
        proofs[sid]=list(Evidence.objects.filter(occurrence=source,extraction_method='source_preserving_parser').select_related('occurrence__asset').order_by('key'))
        for user,review in [(first,True),(second,True),(approver,True),(reader,False)]:
            SourceGrant.objects.get_or_create(user=user,occurrence=source,defaults={'can_review':review})
    contract_proofs=proofs['DEMOWF-CONTRACT']
    bytext={p.raw_text:p for p in contract_proofs}
    primary=bytext['identity：'+AUTH_VALUES['identity']]
    row=next(p for p in proofs['DEMOWF-BOQ'] if p.locator.get('row')==2 or p.locator.get('cell_range','').startswith('A2:'))
    cluster,_=CaseCluster.objects.get_or_create(key=NAMESPACE,defaults={'name':'合成价格闭环','kind':'project'})
    base,_=ContractVersion.objects.get_or_create(cluster=cluster,version=1,defaults={'name':'合成初始候选',
        'primary_evidence':primary,'snapshot':{'fixture_only':True,'blockers':['synthetic_signature_review']}})
    confirmed=ContractVersion.objects.filter(cluster=cluster,authority_state='confirmed',applicability_confirmed=True).order_by('-version').first()
    if not confirmed:
        source_items=[]
        for sid,items in [('DEMOWF-CONTRACT',contract_proofs),('DEMOWF-BOQ',[row])]:
            source_items.append({'occurrence_id':str(sources[sid].id),'expected_revision_id':None,
                'evidence_ids':[str(p.id) for p in items],'evidence_sha256':{str(p.id):canonical_digest(proof_manifest(p)) for p in items},
                'relation_kind':'contract_text' if sid.endswith('CONTRACT') else 'quote_attachment','resolutions':{}})
        payload={'expected_version_id':str(base.id),'operation':'applicability','primary_evidence_id':str(primary.id),
            'observations':{k:{'value':v,'evidence_id':str(bytext[k+'：'+v].id),'reason':'合成正文逐段观察，仅供工程验收'} for k,v in AUTH_VALUES.items()},
            'sources':source_items,'unresolved':['synthetic_signature_review'],
            'resolutions':{'synthetic_signature_review':{'reason':'合成签署观察，仅供隔离验收','evidence_id':str(primary.id)}},
            'reason':'同包合成资料权威与适用条件确认，非真实业务审批','idempotency_key':str(uuid.uuid5(uuid.NAMESPACE_URL,NAMESPACE+'-confirm'))}
        confirmed=save_authority(actor=first,cluster_id=cluster.id,payload=payload,storage=storage)
    from backend.pricing.mapping import pointer_value
    rowdata=pointer_value(snapshots['DEMOWF-BOQ'].payload,row.raw_observation['payload_pointer'])
    locators={k:rowdata['cells'][chr(65+i)+'2']['locator'] for i,k in enumerate(columns)}
    record={'id':CANDIDATE,'cluster_id':cluster.key,'zone':values['zone_candidate'],'stage':values['stage'],
        'text_kind':'original_saved_excel_cells','evidence':{'source_id':'DEMOWF-BOQ','sha256':sources['DEMOWF-BOQ'].asset.sha256},
        'business_approved':False,'publishable':False,**{k:values[k] for k in FIELDS}}
    mapping=build_mapping([record],[{'candidate_id':CANDIDATE,'source_id':'DEMOWF-BOQ','row_evidence_id':str(row.id),
        'snapshot_id':str(snapshots['DEMOWF-BOQ'].id),'field_locators':{k:locators[k] for k in FIELDS}}],[],[],{},namespace=NAMESPACE)
    package=load_package(root/'price-candidates')
    old=next((r for r in package['records'] if r['id']==CANDIDATE),None)
    if old: assert old==mapping['records'][0]
    else:
        package['records'].extend(mapping['records']);write_package(root/'price-candidates',package)
    fields={k:{'value':values[k],'evidence_id':str(row.id),'locator':locators[k]} for k in values}
    # Seven context values have separately labeled original cells, with the exact row retained as proof.
    return {'candidate_id':CANDIDATE,'contract_id':str(confirmed.id),'source_ids':[str(s.id) for s in sources.values()],
        'row_proof_id':str(row.id),'fields':fields,'original_context_cells':{k:locators[k] for k in columns if k not in FIELDS}}
