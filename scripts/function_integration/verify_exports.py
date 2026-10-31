import json,sqlite3,sys,hashlib
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from scripts.ingest_native_reorganized_excel import load_workbook
from openpyxl import load_workbook as read_book
OUT=ROOT/'runtime/registry/function-integration';db=sqlite3.connect(ROOT/'tmp/function-integration-acceptance/registry-test.sqlite3')
evidence=json.loads((OUT/'business-browser.json').read_text(encoding='utf8'));results=[]
for key,step,name in [('quote',next(s for s in evidence['steps'] if 'net' in s),'验收B-工程报价书.xlsx'),
                      ('boq',next(s for s in evidence['steps'] if 'boq' in s),'验收C-补价报价书.xlsx')]:
    qid=step[key].strip('/').split('/')[-1].replace('-','')
    lines=list(db.execute('select quantity,reference_snapshot from quotation_quoteline where quote_id=? order by created_at,id',(qid,)))
    net=sum((Decimal(qty)*Decimal(json.loads(snapshot)['unit_price'])).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) for qty,snapshot in lines)
    options=json.loads(db.execute('select pricing_options from quotation_quotedraft where id=?',(qid,)).fetchone()[0])
    base=net+Decimal(options['measures_amount']);tax=(base*Decimal(options['tax_rate'])/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if options['tax_basis']=='add' else Decimal(0)
    wb=read_book(OUT/name,data_only=False);ws=wb['工程报价书']
    values={r[0].value:r[7].value for r in ws if len(r)>7}
    assert Decimal(str(values['清单合计（数据库核算）']))==net
    assert Decimal(str(values['报价总价']))==base+tax
    for index,(qty,snapshot) in enumerate(lines,8):
        data=json.loads(snapshot);assert Decimal(str(ws[f'F{index}'].value))==Decimal(qty)
        assert Decimal(str(ws[f'G{index}'].value))==Decimal(data['unit_price'])
        assert ws[f'H{index}'].value==f'=ROUND(F{index}*G{index},2)'
        status=wb['来源参考记录'].cell(index-6,9).value
        assert status==data['status'] and status in ['USER_SELECTED_REFERENCE_UNAPPROVED','USER_ENTERED_UNVERIFIED','USER_UPLOADED_UNAPPROVED']
    assert wb['编辑后重算']['B7'].data_type=='f'
    if key=='boq':
        assert [ws[f'C{i}'].value for i in range(8,10)]==['合成第一项','合成第二项']
        assert [ws[f'D{i}'].value for i in range(8,10)]==['原始规格一','原始规格二']
        assert len(wb['来源参考记录']['M2'].value)==64
    results.append({'file':name,'net':str(net),'tax':str(tax),'total':str(base+tax),'line_formulas_checked':len(lines),'source_evidence':True,'editable_recalculation_sheet':True})
result={'passed':True,'workbooks':results,'note':'数据库核算快照逐项一致；编辑重算公式结构及输入已检查，未使用桌面Excel执行重算。'}
(OUT/'export-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False));db.close()
