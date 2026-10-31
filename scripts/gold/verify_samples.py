"""Independent check: reopen originals and compare the delivered T01 records."""
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

import openpyxl

sys.stdout.reconfigure(encoding='utf-8')
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'data/gold'
read=lambda name:json.loads((OUT/name).read_text(encoding='utf-8'))
manifests=read('restoration/source-manifest.json')+read('framework-086/source-manifest.json')
paths={r['source_id']:ROOT/r['path'] for r in manifests}
checks=[]

def check(name, condition):
    checks.append({'check':name,'passed':bool(condition)})
    if not condition:raise AssertionError(name)

for source in manifests:
    check('original hash '+source['source_id'],hashlib.sha256(paths[source['source_id']].read_bytes()).hexdigest()==source['sha256'])

prices=read('restoration/price-facts.json')
for source in ('F2141','F2142','F2143','F2145','F2146'):
    workbook=openpyxl.load_workbook(paths[source],read_only=True,data_only=True)
    rows=[r for r in prices if r['source_id']==source]
    sheet=workbook[rows[0]['worksheet']]
    eligible=[]
    for cells in sheet.iter_rows():
        if len(cells)<8 or not cells[1].value or not cells[4].value or cells[5].value is None:
            continue
        try: numeric=Decimal(str(cells[5].value)).is_finite()
        except Exception:numeric=False
        if numeric: eligible.append(cells[1].row)
    check(source+' complete primary BOQ rows',sorted(eligible)==sorted(r['row'] for r in rows))
    for fact in rows:
        number=fact['row']
        for field,column in [('code_raw',2),('name_raw',3),('specification_raw',4),('unit_raw',5),('quantity_raw',6),('unit_price_raw',7),('amount_raw',8)]:
            value=sheet.cell(number,column).value
            if field=='specification_raw':value=value or ''
            elif field not in ('name_raw',):value=None if value is None else str(value)
            check(fact['fact_id']+' '+field,fact[field]==value)
        check(fact['fact_id']+' declared amount retained',fact['raw_cells'][f'H{number}']['cached_value']==sheet.cell(number,8).value)
        check(fact['fact_id']+' evidence exists',fact['evidence']['sha256']==next(s['sha256'] for s in manifests if s['source_id']==source))
    # Independent control: sum primary line amounts, never subtotal + lines.
    control_sheet=next(s for s in workbook if s.title.startswith('4.6 '))
    check(source+' leaf amount versus discipline control',sum(Decimal(r['amount_raw']) for r in rows)==Decimal(str(control_sheet['C6'].value)))
    workbook.close()

for control in read('restoration/control-facts.json'):
    workbook=openpyxl.load_workbook(paths[control['source_id']],read_only=True,data_only=True)
    check('source control '+control['source_id']+' '+control['cell'],workbook[control['worksheet']][control['cell']].value==control['value_raw'])
    workbook.close()

framework=read('framework-086/price-facts.json')
codes=[r['code'] for r in framework]
check('framework registered source rows 235',len(codes)==235 and len(set(codes))==235)
check('framework actual printed numbering retained','3.100' not in codes and '3.101' in codes)
check('framework page distribution',Counter(r['page'] for r in framework)=={1:22,2:27,3:29,4:42,5:30,6:30,7:26,8:29})
check('framework six unclear prices remain missing',sum(r['unit_price_raw'] is None for r in framework)==6)
check('framework unknown specification not approved',all(r['scope_review'].startswith('pending') for r in framework))
check('all prices unpublished',all(not r['publishable'] and not r['business_approved'] for r in prices+framework))
check('G1 remains pending',read('review-status.json')['g1_passed'] is False)
check('payment rules disabled',read('framework-086/rules-candidate.json')['executable_for_payment'] is False)
check('28 fixtures clearly separated from actual payment',len(read('restoration/reference-cases.json'))+len(read('framework-086/reference-cases.json'))==28)
report={'date':'2026-10-04','status':'passed','checks_passed':len(checks),
        'coverage':'Every delivered restoration primary BOQ field re-read against original; framework row registration and review isolation checked, not full OCR accuracy or business approval.',
        'checks':checks}
(OUT/'independent-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'},ensure_ascii=False,indent=2))
