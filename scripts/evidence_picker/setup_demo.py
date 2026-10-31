"""One large, explicitly synthetic source for C0 browser checks; no authority confirmation."""
import hashlib,json,os,sys,uuid,zipfile
from pathlib import Path
from xml.sax.saxutils import escape
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='demo';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from backend.core.models import CaseCluster,ContractVersion,SourceOccurrence,SourceGrant,Evidence
from backend.ingestion.registry import import_batch
from backend.ingestion.parsers.service import parse_occurrence
from backend.ingestion.storage import LocalStorage
from backend.workbench.services import evidence_order
from scripts.authority_service.state import capture,legacy_unchanged

assert settings.WORKBENCH_ROOT.resolve()==(ROOT/'runtime/workbench-demo').resolve()
baseline=json.loads((ROOT/'docs/evidence-picker/baseline.json').read_text(encoding='utf8'))
originals=settings.WORKBENCH_ROOT/'picker-originals';originals.mkdir(exist_ok=True)
path=originals/'DEMOPICK-C0.docx'
if not path.exists():
    paragraphs=[f'合成依据序号{i:03d}，第{i}段。仅用于筛选演示，不是真实合同，不证明业务事实。' for i in range(1,141)]
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        archive.writestr('word/document.xml','<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'+''.join('<w:p><w:r><w:t>'+escape(v)+'</w:t></w:r></w:p>' for v in paragraphs)+'</w:body></w:document>')
raw=path.read_bytes();storage=LocalStorage(settings.WORKBENCH_ROOT/'evidence');loader=User.objects.get(username='demo-private-loader')
import_batch(records=[{'id':'DEMOPICK-C0','path':path.name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw),'extension':'.docx'}],
    namespace='T10-C0-synthetic-picker',idempotency_key=uuid.uuid5(uuid.NAMESPACE_URL,'T10-C0-synthetic-picker-import'),actor=loader,source_root=originals,storage=storage)
source=SourceOccurrence.objects.get(registry_namespace='T10-C0-synthetic-picker',registry_id='DEMOPICK-C0')
snapshot=parse_occurrence(source.id,actor=loader,storage=storage);assert snapshot.state=='parsed'
proofs=sorted(Evidence.objects.filter(occurrence=source,extraction_method='source_preserving_parser').select_related('occurrence__asset'),key=evidence_order)
assert len(proofs)==140
for name,review in [('demo-reviewer',True),('demo-reader',False)]:
    SourceGrant.objects.get_or_create(user=User.objects.get(username=name),occurrence=source,defaults={'can_review':review})
cluster,_=CaseCluster.objects.get_or_create(key='T10-C0-synthetic-picker',defaults={'name':'合成大包 · 证据选择演示','kind':'project'})
version,_=ContractVersion.objects.get_or_create(cluster=cluster,version=1,defaults={'name':'合成大包 · 不用于价格批准',
    'primary_evidence':proofs[0],'snapshot':{'fixture_only':True,'blockers':['synthetic_only_unreviewed']}})
now=capture('demo');assert legacy_unchanged(baseline['demo'],now)
for key in ['profiles','permissions','groups']:assert now[key]==baseline['demo'][key]
assert capture('registry')==baseline['registry']
report={'task':'T10-C0','source_id':str(source.id),'specific_proof_count':140,'version_id':str(version.id),
    'proof_120_id':str(proofs[119].id),'source_sha256':source.asset.sha256,
    'url':'http://127.0.0.1:8767/contracts/'+str(version.id)+'/review/',
    'old_core_rows_unchanged':True,'real_core_and_roles_unchanged':True,'existing_profiles_roles_unchanged':True,
    'new_synthetic_sources':1,'new_synthetic_candidate_versions':1,'new_synthetic_grants':2,
    'new_authority_confirmations':0,'new_prices_or_price_drafts':0}
(ROOT/'docs/evidence-picker/demo-fixture.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps(report,ensure_ascii=False))
