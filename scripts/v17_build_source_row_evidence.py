"""V17 read-only source raster row evidence packs; no OCR/model calls and no Registry writes."""
from __future__ import annotations
import argparse,csv,hashlib,json,os,sqlite3,time
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
TRIAGE=BASE/'v16-row-candidate-triage'
OUT=BASE/'v17-original-row-evidence'
DB=OUT/'v17-row-evidence.sqlite3'
CAND=TRIAGE/'V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv'
CROPS=TRIAGE/'V16-2104-NUMERIC-CROP-INDEPENDENT-OCR.csv'
VARIANTS=TRIAGE/'V16-NUMERIC-CROP-VARIANT-RECHECK.csv'
ROLES=('quantity','unit_price','amount')
def now(): return datetime.now(timezone.utc).isoformat()
def load(p):
 with p.open('r',encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def sha(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for x in iter(lambda:f.read(1024*1024),b''):h.update(x)
 return h.hexdigest()
def num(x):
 try:
  d=Decimal(str(x).replace(',','').replace('¥','').strip())
  return d if d.is_finite() else None
 except (InvalidOperation,ValueError):return None
def connect():
 OUT.mkdir(parents=True,exist_ok=True)
 db=sqlite3.connect(DB,timeout=30)
 db.execute('PRAGMA journal_mode=WAL');db.execute('PRAGMA busy_timeout=30000')
 db.execute('''CREATE TABLE IF NOT EXISTS page_evidence(source_sha TEXT,page INTEGER,raster_path TEXT,expected_sha TEXT,actual_sha TEXT,status TEXT,checked_utc TEXT,PRIMARY KEY(source_sha,page))''')
 db.execute('''CREATE TABLE IF NOT EXISTS row_evidence(candidate_id TEXT PRIMARY KEY,source_id TEXT,page INTEGER,match_category TEXT,priority TEXT,quantity TEXT,unit_price TEXT,printed_amount TEXT,source_sha TEXT,raster_sha TEXT,page_status TEXT,box_status TEXT,ocr_status TEXT,arithmetic_status TEXT,variant_status TEXT,proposed_numeric_change TEXT,classification TEXT,evidence_path TEXT,checked_utc TEXT,details_json TEXT)''')
 db.commit();return db
def classify(r,ocr,variant,page_status,box_status):
 ocr_ok=ocr.get('all_three_fields_agree')=='True' and ocr.get('gpu_arithmetic_check')=='GPU_CROP_TRIPLE_ARITHMETIC_PASS'
 arithmetic=r.get('arithmetic_check')=='MACHINE_ARITHMETIC_WITHIN_TOLERANCE'
 vs=variant.get('variant_recheck_status','NOT_SELECTED')
 proposed={}
 if variant and vs=='VARIANT_CONSENSUS_SUPPORTS_BASELINE_GPU_OCR':
  for role,k in [('quantity','q'),('unit_price','p'),('amount','a')]:
   d=variant.get(k+'_consensus_value','')
   if num(d) is not None and num(d)!=num(r.get('printed_amount' if role=='amount' else role)):
    proposed[role]=d
 if page_status!='HASH_MATCH' or box_status!='VALID': cl='BLOCKED_EVIDENCE_INCOMPLETE'
 elif proposed: cl='NUMERIC_CORRECTION_PROPOSAL_REQUIRES_SOURCE_CONFIRMATION'
 elif vs in ('NO_COMPLETE_VARIANT_CONSENSUS','VARIANT_CONSENSUS_DISAGREES_WITH_BOTH_ORIGINAL_AND_BASELINE'):cl='OCR_CONFLICT_REQUIRES_SOURCE_CONFIRMATION'
 elif not ocr_ok or not arithmetic:cl='OCR_OR_ARITHMETIC_DISAGREEMENT'
 elif r.get('match_category') in ('DUPLICATE_PRIMARY_OR_DUPLICATE_HEADER','OTHER_PRICE_OR_ADJUSTMENT_COLUMN_SAME_ITEM'):cl='ALTERNATE_OR_DUPLICATE_COLUMN_HYPOTHESIS'
 else:cl='DIGITAL_NUMERIC_EVIDENCE_READY_ROW_SEMANTICS_PENDING'
 return cl,proposed,ocr_ok,arithmetic,vs

def run():
 ap=argparse.ArgumentParser();ap.add_argument('--max-rows',type=int,default=0);ap.add_argument('--max-minutes',type=float,default=8);args=ap.parse_args()
 rows=load(CAND);ocrs={x['candidate_id']:x for x in load(CROPS)};variants={x['candidate_id']:x for x in load(VARIANTS)}
 assert len(rows)==2104 and len(ocrs)==2104, 'Frozen V16 2104 candidate evidence mismatch'
 db=connect(); timer=time.monotonic();done=0;status=Counter();raster_cache={}
 font=ImageFont.load_default()
 for r in rows:
  if args.max_rows and done>=args.max_rows:break
  if time.monotonic()-timer>args.max_minutes*60:break
  cid=r['candidate_id']; key=(r['source_sha256'],int(r['page']))
  if db.execute('SELECT 1 FROM row_evidence WHERE candidate_id=?',(cid,)).fetchone():continue
  raster=Path(r['source_raster_path']) if r['source_raster_path'] else None
  if key not in raster_cache:
   expected=r['independent_raster_sha'];actual='';page_status='MISSING_RASTER'
   if raster and raster.is_file():
    try:
     actual=sha(raster)
     page_status='HASH_MATCH' if expected and actual.lower()==expected.lower() else 'HASH_MISMATCH_OR_UNRECORDED'
    except OSError:page_status='UNREADABLE_RASTER'
   raster_cache[key]=(page_status,actual)
   db.execute('INSERT OR REPLACE INTO page_evidence VALUES(?,?,?,?,?,?,?)',(key[0],key[1],str(raster or ''),expected,actual,page_status,now()))
  page_status,actual=raster_cache[key]
  box_status='NOT_CHECKED';image_path='';boxes={};details={}
  if page_status=='HASH_MATCH':
   try:
    boxes=json.loads(r['numeric_box_json']);assert all(k in boxes for k in ROLES)
    with Image.open(raster) as im:
     im.load(); width,height=im.size
     xcoords=[];ycoords=[]
     for role in ROLES:
      box=[float(z) for z in boxes[role]]
      assert len(box)==4 and 0<=box[0]<box[2]<=width and 0<=box[1]<box[3]<=height
      xcoords.extend([box[0],box[2]]);ycoords.extend([box[1],box[3]])
     box_status='VALID'
     left=max(0,int(min(xcoords)-650));right=min(width,int(max(xcoords)+25))
     top=max(0,int(min(ycoords)-45));bottom=min(height,int(max(ycoords)+45))
     assert right-left>15 and bottom-top>10
     clip=im.crop((left,top,right,bottom)).convert('RGB')
     draw=ImageDraw.Draw(clip)
     for role,color in zip(ROLES,['#2171b5','#238b45','#bb382e']):
      b=boxes[role];draw.rectangle((int(b[0]-left),int(b[1]-top),int(b[2]-left),int(b[3]-top)),outline=color,width=3)
     target=OUT/'row-strips'/key[0][:14] /f'p{key[1]:05d}'
     target.mkdir(parents=True,exist_ok=True)
     path=target/(hashlib.sha256(cid.encode()).hexdigest()[:20]+'.png')
     temp=path.with_suffix('.tmp.png');clip.save(temp,format='PNG',optimize=True);os.replace(temp,path)
     image_path=str(path)
     details.update(source_raster_size=[width,height],crop_rect=[left,top,right,bottom],numeric_boxes=boxes)
   except Exception as e:box_status='INVALID_OR_RENDER_ERROR';details['render_error']=type(e).__name__+': '+str(e)[:180]
  oc=ocrs.get(cid,{});var=variants.get(cid,{})
  cl,proposed,ocr_ok,arithmetic,vs=classify(r,oc,var,page_status,box_status)
  details.update(original_pdf=r['source_pdf_path'],candidate_evidence=r['candidate_evidence_gzip'],numeric_gpu_min_confidence=oc.get('gpu_min_confidence'),ocr_numeric_agreement=oc.get('all_three_fields_agree'),matched_existing_name=r['best_existing_name'],source_visual_verified=False,source_price_truth_verified=False,not_a_business_approval=True)
  db.execute('''INSERT INTO row_evidence VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(
   cid,r['source_id'],int(r['page']),r['match_category'],r['priority'],r['quantity'],r['unit_price'],r['printed_amount'],key[0],actual,page_status,box_status,'OCR_NUMERICS_AGREE' if ocr_ok else 'OCR_NUMERIC_DISAGREEMENT', 'PASS' if arithmetic else 'RECHECK',vs,json.dumps(proposed,ensure_ascii=False),cl,image_path,now(),json.dumps(details,ensure_ascii=False)))
  db.commit();done+=1;status[cl]+=1
  if done%250==0:print('V17_ROW_EVIDENCE_PROGRESS',done,dict(status),flush=True)
 db.row_factory=sqlite3.Row
 records=[dict(x) for x in db.execute('SELECT * FROM row_evidence ORDER BY CASE WHEN priority LIKE "P0%" THEN 0 WHEN priority LIKE "P1%" THEN 1 ELSE 2 END,source_id,page,candidate_id')]
 cols=[d[1] for d in db.execute('PRAGMA table_info(row_evidence)')]
 csvpath=OUT/'V17-ROW-SOURCE-EVIDENCE-REGISTER.csv'
 with csvpath.open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=cols);w.writeheader();w.writerows(records)
 cnt=Counter(x['classification'] for x in records);pages=dict(db.execute('SELECT status,count(*) FROM page_evidence GROUP BY status'))
 summary=dict(as_of=now(),frozen_candidates=len(rows),processed_rows=len(records),this_run=done,
    source_pages_checked=db.execute('SELECT count(*) FROM page_evidence').fetchone()[0],
    raster_hash_status=pages,classification=dict(cnt),source_truth_approved=0,
    formally_published=0,only_machine_readback_and_source_raster_evidence=True,
    requires_name_unit_column_and_source_document_semantics_review=True,
    registry_unchanged=True,output=str(csvpath))
 (OUT/'V17-ROW-SOURCE-EVIDENCE-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':run()
