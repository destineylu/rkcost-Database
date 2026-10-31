"""Source-only pilot that checks the AC contract's native workbook layout.

No source changes, no Registry price insert, no OCR.
"""
import json, hashlib
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from datetime import datetime,timezone
from openpyxl import load_workbook
PROJECT=Path(__file__).resolve().parents[1]
ROOT=PROJECT/'融科'/'融科2025-2026合同成本'
OUT=PROJECT/'runtime'/'registry'/'reorganized_2025_2026_excel'
CONTRACT='RK-F-GC-2025-077'
def d(v):
 if v is None or v=='':return None
 try:return Decimal(str(v))
 except Exception:return None
def money(v):
 return v.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
def main():
 files=[x for x in ROOT.rglob('报价单.xlsx') if CONTRACT in str(x)]
 if len(files)!=1:raise ValueError('Expected exactly one native quotation XLSX for AC pilot')
 file=files[0]
 workbook=load_workbook(file,read_only=True,data_only=True)
 assert len(workbook.sheetnames)==1
 ws=workbook.active
 records=[];section=None;summary={}
 for rowno,values in enumerate(ws.iter_rows(values_only=True),1):
  vals=list(values[:7])+[None]*max(0,7-len(values))
  serial,name,unit,qty,rate,amount,note=vals[:7]
  if name is None and str(serial).strip() in ('A座','C座'):
   section=str(serial).strip()
   records.append({'row':rowno,'record_type':'building_header','building':section,'name':section})
   continue
  if rowno==2:continue
  if section is None:continue
  name=str(name or '').strip()
  raw_amount=d(amount)
  if '总计' in name or '总计' in str(serial or ''):
   record_type='grand_total'
  elif '合计' in name:
   record_type='subtotal'
  elif unit and name and d(qty) is not None and d(rate) is not None:
   record_type='detail'
  elif any(v is not None for v in vals):
   record_type='other'
  else:continue
  record={'row':rowno,'record_type':record_type,'building':section,'sequence':str(serial or ''),
          'name':name,'unit':str(unit or ''),
          'quantity_literal':str(qty or ''),'unit_price_literal':str(rate or ''),
          'amount_literal':str(amount or '')}
  if record_type=='detail':
   product=d(qty)*d(rate)
   record['arithmetic_ok']=abs(money(product)-money(raw_amount))<=Decimal('.01') if raw_amount is not None else False
  records.append(record)
 for label in ('A座','C座'):
  details=[x for x in records if x['record_type']=='detail' and x['building']==label]
  cash=sum((d(x['amount_literal']) or Decimal(0) for x in details),Decimal(0))
  # Final subtotal row has no unit; internal duct subtotals must not be counted.
  summaries=[x for x in records if x['record_type']=='subtotal' and x['building']==label
             and not x.get('unit')]
  assert len(summaries)==1,(label,summaries)
  declared=d(summaries[0]['amount_literal'])
  summary[label]={'detail_rows':len(details),'sum_of_details':str(money(cash)),
                  'reported_section_total':str(money(declared)),
                  'matches_original_section_total':abs(money(cash)-money(declared))<=Decimal('.01'),
                  'other_subtotal_rows':len([x for x in records if x['record_type']=='subtotal' and x['building']==label])-1,
                  'bad_detail_arithmetic_rows':[x['row'] for x in details if not x['arithmetic_ok']]}
 totals=[x for x in records if x['record_type']=='grand_total']
 assert len(totals)==1
 declared_total=d(totals[0]['amount_literal'])
 expected_total=sum((Decimal(summary[k]['sum_of_details']) for k in ('A座','C座')),Decimal(0))
 report={'pilot_code':CONTRACT,'source_excel':str(file),'sheet':ws.title,
     'file_sha256':hashlib.sha256(file.read_bytes()).hexdigest(),
     'original_row_count':ws.max_row,
     'source_rows':records,
     'buildings':summary,
     'grand_total_original':str(money(declared_total)),
     'detail_sum':str(money(expected_total)),
     'grand_total_reconciled':abs(money(expected_total)-money(declared_total))<=Decimal('.01'),
     'status':'NATIVE_XLSX_LAYOUT_VERIFIED_READ_ONLY_NO_FORMAL_PRICE_PUBLICATION',
     'generated_utc':datetime.now(timezone.utc).isoformat()}
 dest=OUT/'pilot_RK-F-GC-2025-077_AC_structure.json'
 dest.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print('PILOT_RESULTS',json.dumps({k:v for k,v in report.items() if k!='source_rows'},ensure_ascii=True))
 assert report['grand_total_reconciled']
 assert all(t['matches_original_section_total'] and not t['bad_detail_arithmetic_rows'] for t in summary.values())
if __name__=='__main__':main()
