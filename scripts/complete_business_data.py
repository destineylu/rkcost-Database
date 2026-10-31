"""Run frozen inventory incrementally, first against an explicit isolated copy."""
import os,sys,json,sqlite3,argparse,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');parser.add_argument('--repeat',action='store_true');args=parser.parse_args()
OUT=ROOT/'runtime/registry/data-completion';TMP=ROOT/'tmp/data-completion';TMP.mkdir(exist_ok=True)
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
if not args.apply:
    database=TMP/'rehearsal.sqlite3'
    if not database.exists():
        a=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');b=sqlite3.connect(database);a.backup(b);a.close();b.close()
    from django.conf import settings
    settings.DATABASES['default']['NAME']=database;settings.WORKBENCH_ROOT=TMP;settings.BUSINESS_SIMULATION_ONLY=True
import django;django.setup()
from django.conf import settings
from backend.ingestion.completion import execute,coverage
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,PricePublication,ReviewDecision,SettlementDraft,ContractVersion
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.suppliers.models import Supplier, SupplierContract
records=json.loads((OUT/'source-inventory.json').read_text(encoding='utf-8'))
roots=[ROOT/'融科/融科',ROOT/'融科/融科2025-2026合同成本']
def counts():return {m.__name__:m.objects.count() for m in [NativeExcelSource,NativeExcelPriceCandidate,NativeExcelPartialPriceEvidence,PricePublication,ReviewDecision,SettlementDraft,ContractVersion,QuoteDraft,QuoteLine,Supplier,SupplierContract]}
before=counts();started=time.monotonic();added,errors=execute(records,roots,progress=lambda x:print(json.dumps(x),flush=True));after=counts()
for key in ['PricePublication','ReviewDecision','SettlementDraft','ContractVersion','QuoteDraft','QuoteLine','Supplier','SupplierContract']:assert before[key]==after[key],key
rows=coverage(records);summary={'mode':'main_incremental' if args.apply else 'isolated_rehearsal','elapsed_seconds':round(time.monotonic()-started,3),
    'file_paths':len(records),'registered_paths':sum(r['registry_present'] for r in rows),'missing_paths':sum(not r['registry_present'] for r in rows),
    'excel_paths':sum(r.get('suffix') in ['.xls','.xlsx','.xlsm'] for r in rows),
    'before':before,'after':after,'additions':added,'errors':errors,'approval_changed':False,'ocr_run':False,'source_files_modified':False}
assert summary['missing_paths']==0
if args.repeat:
    second,second_errors=execute(records,roots)
    assert all(second.get(k,0)==0 for k in ['assets_added','occurrences_added','file_evidence_added','excel_paths_registered','new_complete_rows','new_partial_rows','framework_unit_rate_evidence_added'])
    assert not second_errors;summary['idempotent_repeat']=second
with sqlite3.connect(settings.DATABASES['default']['NAME']) as db:
    assert db.execute('pragma integrity_check').fetchone()[0]=='ok';assert not db.execute('pragma foreign_key_check').fetchall()
summary['integrity']='ok';summary['foreign_key_errors']=0
tag='main' if args.apply else 'rehearsal'
(OUT/(tag+'-summary.json')).write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
(OUT/(tag+'-coverage.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(summary,ensure_ascii=False),flush=True)
