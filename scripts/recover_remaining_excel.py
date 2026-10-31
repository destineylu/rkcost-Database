"""Frozen 224-source targeted recovery; original models, evidence-only profile."""
import os,sys,json,sqlite3,argparse,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/data-completion-continued'
parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--repeat',action='store_true');args=parser.parse_args()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
if not args.apply:
    tmp=ROOT/'tmp/data-completion-continued';tmp.mkdir(exist_ok=True);db=tmp/'rehearsal.sqlite3'
    if not db.exists():
        a=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');b=sqlite3.connect(db);a.backup(b);a.close();b.close()
    from django.conf import settings
    settings.DATABASES['default']['NAME']=db;settings.WORKBENCH_ROOT=tmp
import django;django.setup()
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,PricePublication,ReviewDecision,SettlementDraft
from backend.ingestion.native_excel_integration import ingest_source,VERSION
from backend.ingestion.completion import coverage
def counts():return {m.__name__:m.objects.count() for m in [NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,PricePublication,ReviewDecision,SettlementDraft]}
records=json.loads((OUT/'remaining-deep-probe.json').read_text(encoding='utf-8'));before=counts();results=[];started=time.monotonic()
for index,record in enumerate(records,1):
    source=NativeExcelSource.objects.filter(source_sha256=record['sha256']).order_by('created_at').first()
    run=ingest_source(source,allow_summary_unit_rates=True,force_review_evidence=True)
    results.append({'path':record['path'],'sha256':record['sha256'],'source_id':str(source.pk),'status':run.status,
        'full_added':run.complete_rows,'partial_added':run.partial_rows,'sheets':run.findings.get('sheets',[]),'error':run.findings.get('error')})
    if index%40==0:print('recovered',index,'partial',sum(x['partial_added'] for x in results),flush=True)
after=counts()
for key in ['PricePublication','ReviewDecision','SettlementDraft']:assert before[key]==after[key]
assert before['NativeExcelPriceCandidate']==after['NativeExcelPriceCandidate'],'context-only parser must never write inferred full BOQ'
result={'before':before,'after':after,'new_partial_rows':after['NativeExcelPartialPriceEvidence']-before['NativeExcelPartialPriceEvidence'],
    'parser_version':VERSION,'elapsed_seconds':round(time.monotonic()-started,3),'records':results,'errors':[r for r in results if r['status']=='ERROR'],
    'evidence_only':True,'approval_changed':False,'ocr_run':False,'formula_evaluation_performed':False}
tag='main' if args.apply else 'rehearsal';(OUT/(tag+('-repeat' if args.repeat else '')+'-recovery.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
if args.repeat:assert result['new_partial_rows']==0,'repeat ingestion must not duplicate prices'
assert not result['errors']
if args.apply and not args.repeat:
    rows=coverage(json.loads((ROOT/'runtime/registry/data-completion/source-inventory.json').read_text(encoding='utf-8')))
    (ROOT/'runtime/registry/data-completion/main-coverage.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in result.items() if k!='records'},ensure_ascii=False),flush=True)
