"""Isolated real-data performance and export verification; no business approval actions."""
import os,sys,json,time,io,hashlib
from decimal import Decimal,ROUND_HALF_UP
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/full-compliance';TMP=ROOT/'tmp/full-compliance'
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=TMP/'acceptance.sqlite3';settings.WORKBENCH_ROOT=TMP;settings.WORKBENCH_MODE='registry';settings.BUSINESS_SIMULATION_ONLY=True
import django;django.setup()
from django.contrib.auth import get_user_model
from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate,PricePublication,ReviewDecision,CostAnalysisReport,SettlementDraft
from backend.quotation import services as quotes
from backend.quotation.boq import import_rows
from backend.quotation.export import export_quote
from backend.analysis.quotation import suggest
from scripts.ingest_native_reorganized_excel import load_workbook
fixture=json.loads((OUT/'private-backups/.acceptance-credentials.json').read_text(encoding='utf-8'));actor=get_user_model().objects.get(pk=fixture['people']['operator']['id'])
before={'published':PricePublication.objects.count(),'reviews':ReviewDecision.objects.count()}
source=NativeExcelSource.objects.filter(relative_path__contains='2025-132',complete_price_rows=60).first() if any(f.name=='complete_price_rows' for f in NativeExcelSource._meta.fields) else None
if source is None:
    source=next(s for s in NativeExcelSource.objects.filter(relative_path__contains='2025-132') if NativeExcelPriceCandidate.objects.filter(source=s).count()==60)
native=list(NativeExcelPriceCandidate.objects.filter(source=source).order_by('worksheet','source_row'))
rows=[{'name':r.item_name,'unit':r.unit,'specification':r.specification,'quantity':r.quantity_raw,'unit_price':r.unit_price_raw,
    'sheet':r.worksheet,'row':r.source_row,'columns':r.source_columns} for r in native]
quote=quotes.create(actor,'模拟性能验收｜真实2025-132原始60条｜非业务报送',notes='原始60条清单字段技术性能试算，不代表企业采纳、真实报价或批准。税费未确认。')
t=time.monotonic();quote,count=import_rows(actor,quote.pk,quote.version,rows,sha256=source.source_sha256,original_name=source.relative_path,storage_path=str(Path(source.original_root)/source.relative_path));import_seconds=time.monotonic()-t
t=time.monotonic();quote,suggestions=suggest(actor,quote.pk,allowed_pdf=[]);match_seconds=time.monotonic()-t
t=time.monotonic();data=export_quote(quote);export_seconds=time.monotonic()-t;(OUT/'模拟性能验收-真实60条报价.xlsx').write_bytes(data)
expected=sum((Decimal(r['quantity'])*Decimal(r['unit_price'])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) for r in rows)
summary=quotes.summary(quote);assert Decimal(summary['total'])==expected
assert len(suggestions)==60 and count==60
after={'published':PricePublication.objects.count(),'reviews':ReviewDecision.objects.count()};assert after==before
performance={'scope':'隔离程序性能验收；真实60条原始字段；不是业务批准或人工采纳','source':source.relative_path,'source_sha256':source.source_sha256,
    'quote_id':str(quote.pk),'lines':count,'corpus':'约2万条可用原生/旧Excel，已建立本机语义缓存；PDF按本测试账号授权不参与',
    'import_seconds':round(import_seconds,3),'semantic_batch_seconds':round(match_seconds,3),'export_seconds':round(export_seconds,3),
    'with_matches':sum(bool(r['matches']) for r in suggestions),'missing_or_anomaly_flags':sum(bool(r['flags']) for r in suggestions),
    'total_line_amount':format(expected,'.2f'),'fees_confirmed':False,'approvals_before':before,'approvals_after':after,
    'matches_auto_adopted':False,'automatic_business_approval':False}
(OUT/'performance-60-real-lines.json').write_text(json.dumps(performance,ensure_ascii=False,indent=2),encoding='utf-8')
acceptance=json.loads((OUT/'scenario-ABCE-browser.json').read_text(encoding='utf-8'));report=CostAnalysisReport.objects.get(pk=acceptance['report'].strip('/').split('/')[-1]);book=load_workbook(OUT/'场景A-真实吊顶参考分析.xlsx',data_only=False);sheet=book['工程造价参考报告']
for index,row in enumerate(report.payload['rows'],10):
    assert sheet.cell(index,2).value==row['item'];assert sheet.cell(index,4).value==row['unit_value'];assert sheet.cell(index,5).value==row['rate'];assert sheet.cell(index,12).value==row['sha']
assert not any(c.data_type=='f' for ws in book for line in ws for c in line)
q=quotes.owned(actor,acceptance['quote'].strip('/').split('/')[-1]);qs=quotes.summary(q);assert qs['total']=='67632.00'
d=json.loads((OUT/'scenario-D-browser.json').read_text(encoding='utf-8'));draft=SettlementDraft.objects.get(pk=d['settlement'].strip('/').split('/')[-1]);assert draft.snapshot['total']=='1033.93'
settlement_book=load_workbook(OUT/'模拟P0框架单位价结算书.xlsx',data_only=True);values={r[0].value:r[9].value for r in settlement_book['工单结算书'] if len(r)>9};assert Decimal(str(values['结算总额']))==Decimal('1033.93')
verification={'analysis_rows_verified':len(report.payload['rows']),'analysis_literal_cells_only':True,'report_matches_original_price_and_sha':True,
    'quotation_total_verified':'67632.00','quotation_fees':'未设置，未推定企业费用规则','settlement_total_verified':'1033.93',
    'settlement_simulated':True,'real_business_approved':False,'performance':performance}
(OUT/'export-and-performance-verification.json').write_text(json.dumps(verification,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(performance,ensure_ascii=False),flush=True)
