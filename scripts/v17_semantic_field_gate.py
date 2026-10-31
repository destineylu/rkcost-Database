"""V17 machine-assisted field alignment; produce safe candidate staging, never Registry approvals."""
from __future__ import annotations
import csv,json,sqlite3,re,unicodedata,hashlib,argparse
from collections import Counter,defaultdict
from pathlib import Path
from decimal import Decimal,InvalidOperation
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance';TRIAGE=V16/'v16-row-candidate-triage';OUT=V16/'v17-semantic-field-gate'
LEDGER=V16/'v16-all-1349-source-ledger.sqlite3';V17=V16/'v17-original-row-evidence/v17-row-evidence.sqlite3'
UNITS={'m','m2','m3','m²','m³','㎡','㎥','kg','t','套','台','个','只','件','项','组','根','米','平方米','立方米','吨','千克','公斤','座','处','点','樘','张','块','盏','条','回路','系统','工日','工时','批','部','户','间','延米','人','次','kva','kw','台班'}
NEGATIVE=('合计','总计','小计','税额','税率','总价','价税合计','含税总价','优惠','下浮','折扣','调整金额','结算总价','最终报价')
def csvread(p):
 with p.open('r',encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def dec(x):
 try:
  d=Decimal(str(x).replace(',','').replace('¥','').replace('￥','').strip())
  return d if d.is_finite() else None
 except (InvalidOperation,ValueError):return None
def norm(s):return unicodedata.normalize('NFKC',str(s or '')).strip()
def good(s):
 s=norm(s)
 return bool(s) and '\ufffd' not in s and not re.search(r'[\u0000-\u001f]',s)
def bbox(b):
 if not isinstance(b,list) or len(b)!=4:return None
 try:return tuple(float(x) for x in b)
 except (ValueError,TypeError):return None
def loadpage(db,meta):
 path=meta['original_ocr_json'];tokens=[]
 if path and Path(path).is_file():
  try:
   j=json.loads(Path(path).read_text('utf8'))
   for i,(text,box) in enumerate(zip(j.get('rec_texts',[]),j.get('rec_boxes',[]))):
    b=bbox(box)
    if b and str(text).strip():tokens.append(dict(text=norm(text),box=b,origin='FIRST_OCR',score=float((j.get('rec_scores') or [0]*len(j['rec_texts']))[i])))
  except (ValueError,OSError,KeyError,IndexError):pass
 for box,text,score in db.execute('SELECT bbox_json,ocrv6_text,ocrv6_score FROM independent_recognized_regions WHERE page_key=?',(meta['page_key'],)):
  try:b=bbox(json.loads(box))
  except (ValueError,TypeError):b=None
  if b and text and float(score or 0)>.6:tokens.append(dict(text=norm(text),box=b,origin='V16_INDEPENDENT',score=float(score)))
 return tokens

def align(row,tokens):
 b=json.loads(row['numeric_box_json']);q=bbox(b['quantity']);p=bbox(b['unit_price']);a=bbox(b['amount'])
 if not all((q,p,a)):return {},'NO_VALID_BOX'
 cy=(q[1]+q[3]+p[1]+p[3]+a[1]+a[3])/6
 height=max(16,max(q[3]-q[1],p[3]-p[1],a[3]-a[1]))
 # row candidates to the left of quantity; tall multiline descriptions are retained separately.
 left=[]
 for t in tokens:
  x0,y0,x1,y1=t['box'];ym=(y0+y1)/2
  if x1>=q[0]-3:continue
  if abs(ym-cy)<=max(19,height*.95):left.append(t)
 left.sort(key=lambda t:t['box'][0])
 # Number/id is often at left; name follows. Don't concatenate every column blindly.
 units=[t for t in left if norm(t['text']).lower().replace(' ','') in UNITS]
 unit=min(units,key=lambda t:q[0]-t['box'][2]) if units else None
 name_candidates=[t for t in left if t is not unit and t['box'][0]< (unit['box'][0] if unit else q[0])]
 name_candidates=[t for t in name_candidates if not re.fullmatch(r'[0-9.\-_/]+',t['text']) and len(t['text'])>=2]
 # Label only when supported by original OCR geometry; candidate hint is corroboration, not source of truth.
 name=min(name_candidates,key=lambda t:t['box'][0]) if name_candidates else None
 # Avoid treating a short unit token as a project label.
 if name and (norm(name['text']).lower() in UNITS):name=None
 headers={}
 try:headers=json.loads(row.get('header_json') or '{}')
 except (ValueError,TypeError):pass
 header_text={k:norm((headers.get(k) or {}).get('text','')) for k in ('quantity','unit_price','amount')}
 # Headings are separate column evidence; corrupted or missing text blocks publication.
 header_good=all(good(x) for x in header_text.values())
 item=(name or {}).get('text','');unitstr=(unit or {}).get('text','')
 flags=[]
 if name and len(re.sub(r'[^一-鿿]','',item))<3: flags.append('TOO_SHORT_GENERIC_NAME')
 if not name: flags.append('MISSING_NAME_REGION')
 elif not good(item):flags.append('NAME_OCR_UNREADABLE')
 elif not re.search(r'[一-鿿]',item):flags.append('NAME_WITHOUT_CHINESE_LABEL')
 elif re.match(r'^(?:\d+[.、])?\s*(?:其他|满足|包括|施工|技术|根据|具体|要求|说明|备注)',item):flags.append('DESCRIPTION_NOT_ITEM_NAME_SUSPECT')
 if not unit:flags.append('MISSING_UNIT_REGION')
 elif not good(unitstr):flags.append('UNIT_OCR_UNREADABLE')
 if not header_good:flags.append('HEADER_TEXT_UNREADABLE_OR_MISSING')
 elif not (any(v in header_text['quantity'] for v in ('数量','工程量')) and any(v in header_text['unit_price'] for v in ('单价','综合单价')) and any(v in header_text['amount'] for v in ('合价','金额','合计'))):flags.append('HEADER_SEMANTICS_UNKNOWN')
 if item and any(term in item for term in NEGATIVE):flags.append('SUMMARY_ROW_SUSPECT')
 if not (q[0]<p[0]<a[0]):flags.append('NUMERIC_COLUMN_ORDER_INVALID')
 def slim(t):return {'text':t['text'],'box':list(t['box']),'origin':t['origin'],'score':t['score']} if t else None
 specs=[t for t in tokens if name and t is not name and t is not unit and t['box'][0]>name['box'][0]+35 and t['box'][2]<(unit['box'][0] if unit else q[0])-5 and abs((t['box'][1]+t['box'][3])/2-cy)<max(75,height*3) and len(t['text'])>=3]
 specs.sort(key=lambda t:(t['box'][1],t['box'][0]))
 return dict(project_name=item,unit=unitstr,specification='; '.join(t['text'] for t in specs[:8]),spec_evidence=[slim(t) for t in specs[:8]],name_evidence=slim(name),unit_evidence=slim(unit),header_evidence=header_text,
             row_left_context=[slim(t) for t in left[:28]],flags=flags),('GEOMETRIC_FIELD_EVIDENCE_COMPLETE' if not flags else 'FIELD_EVIDENCE_NEEDS_REPAIR')

def run():
 ap=argparse.ArgumentParser();ap.add_argument('--limit',type=int,default=0);args=ap.parse_args()
 OUT.mkdir(parents=True,exist_ok=True)
 source=csvread(TRIAGE/'V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv')
 dbv17=sqlite3.connect(f'file:{V17.resolve().as_posix()}?mode=ro',uri=True)
 accepted={r[0]:r[1:] for r in dbv17.execute("SELECT candidate_id,classification,evidence_path,page_status,box_status FROM row_evidence WHERE classification='DIGITAL_NUMERIC_EVIDENCE_READY_ROW_SEMANTICS_PENDING'")}
 dbv17.close();assert len(accepted)==1609
 db=sqlite3.connect(f'file:{LEDGER.resolve().as_posix()}?mode=ro',uri=True)
 pages={(r[1],r[2]):dict(page_key=r[0],original_ocr_json=r[3]) for r in db.execute('SELECT page_key,source_sha,page,original_ocr_json FROM pages')}
 cache={};rows=[];counts=Counter();incomplete=Counter()
 for c in source:
  cid=c['candidate_id'];
  if cid not in accepted:continue
  if args.limit and len(rows)>=args.limit:break
  key=(c['source_sha256'],int(c['page'])); meta=pages.get(key)
  if key not in cache:cache[key]=loadpage(db,meta) if meta else []
  sem,stage=align(c,cache[key]);flags=sem.get('flags',['NO_VALID_BOX'])
  # Geometric coherence and legibility do not prove true printed values, tax, pricing version, or row completeness.
  if stage=='GEOMETRIC_FIELD_EVIDENCE_COMPLETE':category='SEMANTIC_MACHINE_READY_CANDIDATE_PENDING_SOURCE_AUTHORIZATION'
  else:category='SEMANTIC_EVIDENCE_REPAIR_QUEUE'
  incomplete.update(flags);counts[category]+=1
  report=dict(candidate_id=cid,source_id=c['source_id'],source_sha256=c['source_sha256'],page=c['page'],
    source_pdf_path=c['source_pdf_path'],evidence_image=accepted[cid][1],project_name=sem.get('project_name',''),
    specification=sem.get('specification',''),spec_evidence=json.dumps(sem.get('spec_evidence',[]),ensure_ascii=False),unit=sem.get('unit',''),quantity=c['quantity'],unit_price=c['unit_price'],amount=c['printed_amount'],
    column_headers=json.dumps(sem.get('header_evidence',{}),ensure_ascii=False),semantic_status=stage,
    staging_category=category,blocking_flags=';'.join(flags),name_evidence=json.dumps(sem.get('name_evidence'),ensure_ascii=False),
    unit_evidence=json.dumps(sem.get('unit_evidence'),ensure_ascii=False),
    left_context_evidence=json.dumps(sem.get('row_left_context',[]),ensure_ascii=False),
    numeric_crop_bbox=c['numeric_box_json'],numeric_arithmetic_check=c['arithmetic_check'],
    original_source_visual_verified=False,source_semantics_truth_verified=False,formal_price_published=False)
  rows.append(report)
 db.close()
 fields=list(rows[0]) if rows else []
 def write(name,records):
  with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
   w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)
 write('V17-1609-SEMANTIC-FIELD-REGISTER.csv',rows)
 write('V17-MACHINE-STAGING-CANDIDATES-NOT-APPROVED.csv',[r for r in rows if r['semantic_status']=='GEOMETRIC_FIELD_EVIDENCE_COMPLETE'])
 write('V17-SEMANTIC-REPAIR-QUEUE.csv',[r for r in rows if r['semantic_status']!='GEOMETRIC_FIELD_EVIDENCE_COMPLETE'])
 summary=dict(as_of=datetime.now(timezone.utc).isoformat(),requested=1609,processed=len(rows),
    classification=dict(counts),field_blockers=dict(incomplete),source_row_truth_verified=0,
    officially_approved=0,registry_mutated=False,
    note='Geometric OCR field assignment is provisional; independent source semantics and contract pricing authorization remain required.')
 (OUT/'V17-SEMANTIC-FIELD-GATE-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':run()
