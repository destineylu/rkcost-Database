"""Idempotent Excel batch 002 intake from the already provided original 112 workbooks.

One source-row record -> one unreviewed Registry record. Does NOT promote
rows to confirmed history/quotes, nor touch the PDF/OCR pipeline.
"""
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
from django.db import transaction
import os,sys,csv,json,hashlib,collections,re

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ.setdefault('WORKBENCH_MODE','registry')
import django
django.setup()
from django.conf import settings
from backend.core.models import ExcelPriceIntake,PricePublication
from backend.core.validation import canonical_digest

BASE=Path(r'F:\程序\database-materials\bulk-batch-002')
ROWS=BASE/'extracted-price-records.jsonl'
REGISTER=BASE/'processing-register.csv'
REPORT=ROOT/'runtime/registry/excel-price-intake-batch-002.json'
ALLOWED_AMOUNTS={'EXACT_MATCH','DISPLAY_ROUNDING_ONLY'}

def file_sha(path):
  digest=hashlib.sha256()
  with Path(path).open('rb') as f:
    for piece in iter(lambda:f.read(1024*1024),b''):
      digest.update(piece)
  return digest.hexdigest()

def main():
  if settings.WORKBENCH_MODE!='registry':
    raise RuntimeError('Official Registry is required for spreadsheet intake')
  existing_publications=PricePublication.objects.count()
  raw=ROWS.read_bytes()
  batch_digest=hashlib.sha256(raw).hexdigest()
  assert len(batch_digest)==64
  with REGISTER.open(encoding='utf-8-sig',newline='') as f:
    register=list(csv.DictReader(f))
  by_id=collections.defaultdict(list)
  for r in register:
    by_id[r['source_id']].append(r)
  entries=[json.loads(s) for s in raw.decode('utf-8').splitlines() if s.strip()]
  assert len(entries)==4282,'Previously frozen 4282 records changed; stop instead of silently ingesting others'
  ids={r['source_id'] for r in entries}
  assert len(ids)==112,'Workbook source inventory changed'
  sources={}
  for sid in ids:
    rlist=by_id[sid]
    if len(rlist)!=1:raise ValueError('Ambiguous workbook source '+sid)
    record=rlist[0]
    path=Path(record['path'])
    if not path.is_file() or path.suffix.lower() not in ('.xlsx','.xlsm','.xls'):
      raise FileNotFoundError('Unresolvable workbook or extension for '+sid)
    source_sha=file_sha(path)
    if source_sha!=record['sha256'] or source_sha!=record['actual_sha256']:
      raise ValueError('Original Excel byte hash differs from frozen extract for '+sid)
    sources[sid]=(str(path),source_sha)
  assert len(sources)==112

  fingerprints=set()
  source_locations=set()
  candidates=[]
  errors=Counter()
  for r in entries:
    expected={'record_id','source_id','worksheet','original_row','item_name',
         'unit','quantity_raw','unit_price_raw','amount_raw','source_coordinate',
         'amount_validation','review_status'}
    if not expected.issubset(r):
      raise ValueError('Excel source row missing extraction fields')
    sid=r['source_id'];src,sha=sources[sid]
    if not isinstance(r['record_id'],str) or not r['record_id'].startswith('BULK-BATCH-002-'):
      raise ValueError('Unexpected batch record ID')
    if r['review_status']!='EXTRACTED_UNREVIEWED':
      raise ValueError('A row falsely claims to have been reviewed')
    if r.get('confirmed_price_stage') not in (None,'') or r.get('observed_price_stage')!='UNKNOWN':
      raise ValueError('Unexpected authoritative price-stage claim')
    if r['amount_validation'] not in ALLOWED_AMOUNTS:
      raise ValueError('Unhandled displayed amount status')
    row_no=int(r['original_row'])
    if row_no<1 or row_no>1000000:raise ValueError('Invalid Excel source row index')
    position=(sid,r['worksheet'],row_no)
    if position in source_locations:
      raise ValueError('Duplicate source sheet/cell location '+str(position))
    source_locations.add(position)
    item_id=r['record_id']
    if item_id in fingerprints:raise ValueError('Duplicate extraction row record ID')
    fingerprints.add(item_id)
    location=str(r['source_coordinate'])
    if '!' not in location or str(row_no) not in location.split('!')[-1]:
      raise ValueError('Frozen source coordinate does not contain source row number')
    for k in ('item_name','unit','quantity_raw','unit_price_raw','amount_raw'):
      if str(r.get(k) or '').strip()=='':
        raise ValueError('Missing original price field '+k)
    errors[r['amount_validation']]+=1
    data={
      'extraction_record_id':item_id,'extraction_batch_sha256':batch_digest,
      'source_id':sid,'source_path':src,'source_sha256':sha,
      'worksheet':r['worksheet'],'original_row':row_no,'source_coordinate':location,
      'item_name':r['item_name'],'specification':r.get('specification') or '',
      'unit':r['unit'],'quantity_raw':str(r['quantity_raw']),
      'unit_price_raw':str(r['unit_price_raw']),'amount_raw':str(r['amount_raw']),
      'amount_validation':r['amount_validation'],'price_stage':'UNKNOWN',
      'original_extraction':r,'record_fingerprint_sha256':canonical_digest(r),
      'review_state':'EXTRACTED_UNREVIEWED'}
    candidates.append(data)
  if errors!={'EXACT_MATCH':2859,'DISPLAY_ROUNDING_ONLY':1423}:
    raise RuntimeError('Frozen amount-validation distribution changed')
  previous={row.extraction_record_id:row for row in ExcelPriceIntake.objects.all()}
  missing=[]
  for data in candidates:
    previous_entry=previous.get(data['extraction_record_id'])
    if previous_entry:
      for field,value in data.items():
        if getattr(previous_entry,field)!=value:
          raise RuntimeError('Existing Excel Registry intake has changed unexpectedly: '+data['extraction_record_id']+' field '+field)
    else:
      missing.append(ExcelPriceIntake(**data))
  with transaction.atomic():
    ExcelPriceIntake.objects.bulk_create(missing,batch_size=130)
    assert ExcelPriceIntake.objects.count()==len(candidates)
    assert not ExcelPriceIntake.objects.exclude(review_state='EXTRACTED_UNREVIEWED').exists()
    assert not ExcelPriceIntake.objects.exclude(price_stage='UNKNOWN').exists()
    assert ExcelPriceIntake.objects.values('source_id').distinct().count()==112
    assert ExcelPriceIntake.objects.values('source_sha256').distinct().count()==110
    assert PricePublication.objects.count()==existing_publications
  result={
    'timestamp_utc':datetime.now(timezone.utc).isoformat(),
    'storage':'official_registry_excel_candidate_layer',
    'excel_source_workbooks_sha256_verified':112,
    'unique_workbook_contents':110,
    'excel_source_rows_registered':len(candidates),
    'new_records_this_run':len(missing),
    'already_identical_records':len(candidates)-len(missing),
    'amount_exact_match':errors['EXACT_MATCH'],
    'amount_display_rounding_only':errors['DISPLAY_ROUNDING_ONLY'],
    'source_batch_sha256':batch_digest,
    'approval_state':'EXTRACTED_UNREVIEWED',
    'historical_price_publications_created':0,
    'original_excel_bytes_modified':False,
    'original_excel_price_rows_modified':False,
  }
  REPORT.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
  print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':
  main()
