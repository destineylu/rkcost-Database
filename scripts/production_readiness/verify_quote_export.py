"""Verify real-file technical quote and preserve unresolved enterprise rules."""
import sys,os,json,sqlite3,hashlib
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/production-readiness'
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
from scripts.ingest_native_reorganized_excel import load_workbook
fixture=json.loads((OUT/'private-backups/.quote-credentials.json').read_text(encoding='utf8'));browser=json.loads((OUT/'real-quote-browser.json').read_text(encoding='utf8'))
book=load_workbook(OUT/'真实2025-018清单技术试算报价书.xlsx',data_only=False)
sheet=book['工程报价书'];source=book['来源参考记录'];expected=[]
for n,line in enumerate(browser['final_lines'],8):
    quantity=Decimal(line['quantity']);rate=Decimal(line['rate']);amount=(quantity*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP);expected.append(amount)
    assert Decimal(str(sheet.cell(n,6).value))==quantity and Decimal(str(sheet.cell(n,7).value))==rate
    assert sheet.cell(n,8).value==f'=ROUND(F{n}*G{n},2)'
    assert amount==Decimal(line['amount'])
    assert source.cell(n-6,7).value==fixture['source_sha256']
    assert source.cell(n-6,13).value==fixture['source_sha256']
    assert source.cell(n-6,15).value==fixture['checks'][n-8]['row']
values={row[0].value:row[7].value for row in sheet if len(row)>=8}
assert Decimal(str(values['清单合计（数据库核算）']))==sum(expected)==Decimal('67632.00')
assert not isinstance(values['报价总价'],(int,float))
assert hashlib.sha256(Path(fixture['source_file']).read_bytes()).hexdigest()==fixture['source_sha256']
db=sqlite3.connect(ROOT/'tmp/production-readiness/quote-acceptance.sqlite3');key=browser['quote_url'].rstrip('/').split('/')[-1].replace('-','')
quote=db.execute('select pricing_options from quotation_quotedraft where id=?',(key,)).fetchone();options=json.loads(quote[0]);assert options.get('tax_basis','unset')=='unset';db.close()
report={'passed':True,'real_source_sha256_unchanged':True,'detail_rows':3,'quantity_after_technical_change':['176','44','180'],'source_order_and_rows_preserved':True,'source_reference_and_boq_hashes_retained':True,'rates':['169.08']*3,'line_amounts':[str(x) for x in expected],'detail_total':'67632.00','tax_and_measures':'未明确，不填猜测税率或措施费；含费用总价保持待确认','export_has_generated_line_formulas':True,'desktop_excel_recalculation_verified':False,'enterprise_approved_template_provided':False,'enterprise_business_acceptance':False,'template_comparison':'与2025-018原始工程表核对名称/规格/单位/数量/单价/明细总价、来源和行序；其汇总表含措施费及其他费用口径，未获本次业务授权，不能直接套用；企业正式认可模板和签章格式仍待提供。'}
(OUT/'real-quote-export-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(report,ensure_ascii=False))
