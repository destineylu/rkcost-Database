"""Cross-check original Registry publication and exported simulated settlement."""
import sys,json,sqlite3,hashlib
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/framework-unit-rate-p0'
from scripts.ingest_native_reorganized_excel import load_workbook
result=json.loads((OUT/'browser-acceptance.json').read_text(encoding='utf8'));assert result['passed']
db=sqlite3.connect(ROOT/'tmp/framework-unit-rate-p0/acceptance.sqlite3');db.row_factory=sqlite3.Row
assert db.execute('select count(*) from core_pricepublication').fetchone()[0]==235
assert db.execute('select count(*) from core_reviewdecision').fetchone()[0]==470
prices=list(db.execute('select * from core_pricerevision'));assert len(prices)==235
for price in prices:
    assert all(price[k] is None for k in ['quantity_raw','quantity_value','amount_raw','amount_value'])
    assert price['quantity_basis_kind']=='unit_rate_without_work_quantity'
    fields=json.loads(price['field_evidence']);assert 'quantity' not in fields and 'amount' not in fields
    assert json.loads(price['components_raw'])['reference_quantity_not_work_measurement']
for pub in db.execute('select approved_scope from core_pricepublication'):assert json.loads(pub[0])['simulation_only'] is True
key=result['settlement'].rstrip('/').split('/')[-1].replace('-','');draft=db.execute('select * from core_settlementdraft where id=?',(key,)).fetchone();snapshot=json.loads(draft['snapshot'])
assert snapshot['simulated_business'] is True and snapshot['total']=='1033.93'
book=load_workbook(OUT/'模拟P0框架单位价结算书.xlsx',data_only=False);sheet=book['工单结算书'];assert '模拟业务流程验收' in sheet['B2'].value
for n,row in enumerate(snapshot['rows'],7):
    quantity=Decimal(row['quantity']);rate=Decimal(row['unit_price']);amount=(quantity*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    assert amount==Decimal(row['amount'])
    assert Decimal(str(sheet.cell(n,6).value))==quantity and Decimal(str(sheet.cell(n,7).value))==rate and Decimal(str(sheet.cell(n,10).value))==amount
values={row[0].value:row[9].value for row in sheet if len(row)>=10}
for label,field in [('清单合计','net'),('另计税费','tax'),('结算总额','total')]:assert Decimal(str(values[label]))==Decimal(snapshot[field])
assert db.execute('pragma integrity_check').fetchone()[0]=='ok';assert not list(db.execute('pragma foreign_key_check'))
report={'passed':True,'isolated_publications':235,'independent_review_decisions':470,'all_235_price_quantity_and_amount_fields_null':True,'original_table_unit_basis_not_work_measurement':True,'all_publications_marked_simulation':True,'settlement_rows':len(snapshot['rows']),'net':snapshot['net'],'tax':snapshot['tax'],'total':snapshot['total'],'export_matches_frozen_database':True,'unit_piece_kept_distinct':sum(p['unit_id']=='piece' for p in prices),'real_business_approval':False,'desktop_excel_recalculation_verified':False}
(OUT/'export-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=False));db.close()
