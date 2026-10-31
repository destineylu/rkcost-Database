"""Target only explicit numeric-rate clues, preserve comparison stages and missing units."""
import os,sys,json,sqlite3,argparse
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/data-completion'
parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
if not args.apply:
    from django.conf import settings
    settings.DATABASES['default']['NAME']=ROOT/'tmp/data-completion/rehearsal.sqlite3';settings.WORKBENCH_ROOT=ROOT/'tmp/data-completion'
import django;django.setup()
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,PricePublication,ReviewDecision
from backend.ingestion.native_excel_integration import ingest_source,VERSION
from backend.ingestion.completion import coverage
def counts():return {'complete':NativeExcelPriceCandidate.objects.count(),'partial':NativeExcelPartialPriceEvidence.objects.count(),'publications':PricePublication.objects.count(),'reviews':ReviewDecision.objects.count()}
before=counts();report=[]
inventory=json.loads((OUT/'pending-structure-classification.json').read_text(encoding='utf-8'))
for record in inventory['records']:
    if record['classification']!='EXPLICIT_RATE_NUMERIC_CLUES_NEED_STRUCTURE_REVIEW':continue
    source=NativeExcelSource.objects.filter(source_sha256=record['sha256']).order_by('created_at').first()
    run=ingest_source(source)
    report.append({'source_id':str(source.pk),'sha256':source.source_sha256,'path':record['path'],'status':run.status,
        'complete_rows_added':run.complete_rows,'partial_rows_added':run.partial_rows,'errors':run.findings.get('error')})
after=counts();assert before['reviews']==after['reviews'] and before['publications']==after['publications'];assert not any(r['status']=='ERROR' for r in report)
result={'before':before,'after':after,'parser_version':VERSION,'records':report,'new_complete_rows':after['complete']-before['complete'],
    'new_partial_rows':after['partial']-before['partial'],'approval_changed':False}
tag='main' if args.apply else 'rehearsal'
(OUT/(tag+'-residual-recovery.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
if args.apply:
    rows=coverage(json.loads((OUT/'source-inventory.json').read_text(encoding='utf-8')))
    (OUT/'main-coverage.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False),flush=True)
