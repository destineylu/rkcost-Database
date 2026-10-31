"""Check actual browser downloads against frozen isolated Registry snapshots."""
import sys,json,sqlite3
from pathlib import Path
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/business-phase'
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import load_workbook as read_book
browser=json.loads((OUT/'business-browser.json').read_text(encoding='utf8'));db=sqlite3.connect(ROOT/'tmp/business-phase-acceptance/registry-test.sqlite3')
draft_id=browser['settlement'].strip('/').split('/')[-1].replace('-','');snapshot,total=db.execute('select snapshot,total_value from core_settlementdraft where id=?',(draft_id,)).fetchone();data=json.loads(snapshot)
book=read_book(OUT/'D-模拟业务流程批准结算书.xlsx',data_only=False);ws=book['工单结算书']
values={r[0].value:r[9].value for r in ws if len(r)>9}
assert Decimal(str(values['结算总额']))==Decimal(data['total'])==Decimal('270.86')
assert '模拟业务流程验收' in ws['B2'].value
assert ws['D5'].value=='已批准并冻结'
for position,row in enumerate(data['rows'],7):
    for col,key in [('F','quantity'),('G','unit_price'),('H','rate_factor'),('I','adjusted_unit_price'),('J','amount')]:assert Decimal(str(ws[f'{col}{position}'].value))==Decimal(row[key])
assert book['审核及版本记录'].max_row>=7
assert book['来源与工程量依据']['G2'].value
quote=read_book(OUT/'C-原有人工参考报价书.xlsx',data_only=False)['工程报价书'];amounts={r[0].value:r[7].value for r in quote if len(r)>7}
assert Decimal(str(amounts['报价总价']))==Decimal('165000')
result={'passed':True,'settlement_net':data['net'],'settlement_tax':data['tax'],'settlement_total':data['total'],'quote_total':'165000.00',
    'state':'approved_simulation_only','source_evidence_and_review_history_verified':True,'original_measurement_and_price_values_verified':True,
    'excel_application_recalculation_performed':False,'note':'导出为数据库冻结金额，逐项核对；本轮未调用桌面Excel重算或打印签章。'}
(OUT/'export-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False));db.close()
