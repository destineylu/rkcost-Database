"""V18 targeted semantic repairs using existing OCR geometry only; no OCR rerun or official writes."""
import csv,json,sqlite3,re,hashlib
from pathlib import Path
from collections import Counter,defaultdict
from datetime import datetime,timezone
from decimal import Decimal
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.v17_semantic_field_gate import BASE,V16,TRIAGE,LEDGER,UNITS,NEGATIVE,loadpage,norm,bbox,good
ROOT=Path(__file__).resolve().parents[1]
SEM=V16/'v17-semantic-field-gate'
OUT=V16/'v18-targeted-semantic-repair'
OUT.mkdir(parents=True,exist_ok=True)
def loadcsv(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def parse_json(x,default):
 try:return json.loads(x)
 except (TypeError,ValueError):return default
def chinese(x):return len(re.findall(r'[\u4e00-\u9fff]',x))
def valid_name(s):
 return good(s) and chinese(s)>=3 and not any(k in s for k in NEGATIVE) and not re.match(r'^(?:\\d+[.、])?\\s*(?:其他|满足|包括|施工|技术|根据|具体|要求|说明|备注)',s)
def is_code(x):return bool(re.fullmatch(r'[A-Z0-9_\-/]{4,}',x,re.I))
def select_name(tokens,row):
 # Locate the item-name column by reading nearest Chinese token immediately after the bill item code.
 boxes=parse_json(row['numeric_crop_bbox'],{});q=bbox(boxes.get('quantity'));name=parse_json(row['name_evidence'],None)
 if not q:return None,'NO_NUMERIC_REFERENCE'
 cy=(q[1]+q[3])/2
 near=[t for t in tokens if abs((t['box'][1]+t['box'][3])/2-cy)<max(25,(q[3]-q[1])*1.2) and t['box'][2]<q[0]-8]
 near.sort(key=lambda t:t['box'][0])
 codes=[t for t in near if is_code(t['text']) and len(t['text'])>=5]
 candidates=[t for t in near if valid_name(t['text'])]
 if not candidates:return None,'NO_VALID_NAME_TOKEN'
 # Avoid OCR descriptions: code-adjacent candidate only and name in left third of pre-quantity columns.
 if codes:
  code=min(codes,key=lambda t:t['box'][0])
  immediate=[t for t in candidates if t['box'][0]>=code['box'][0]-5 and t['box'][0] <= code['box'][2]+45]
  if len(immediate)==1:return immediate[0],'CODE_ADJACENT_GEOMETRY'
  if len(immediate)>1:return None,'AMBIGUOUS_NAME_AFTER_CODE'
 if name and valid_name(name['text']):
  return next((t for t in candidates if t['text']==name['text']),None),'EXISTING_NAME'
 return None,'NO_UNAMBIGUOUS_NAME'
def select_unit(tokens,row):
 boxes=parse_json(row['numeric_crop_bbox'],{});q=bbox(boxes.get('quantity'))
 if not q:return None,'NO_NUMERIC_REFERENCE'
 cy=(q[1]+q[3])/2
 candidates=[t for t in tokens if norm(t['text']).lower().replace(' ','') in UNITS and t['box'][2] <= q[0]+3 and 0<q[0]-t['box'][2]<175 and abs((t['box'][1]+t['box'][3])/2-cy)<=max(19,(q[3]-q[1])*.95)]
 if not candidates:return None,'NO_UNIT_TOKEN_SAME_ROW'
 cand=sorted(candidates,key=lambda t:q[0]-t['box'][2])
 if len(cand)>1 and abs((q[0]-cand[0]['box'][2])-(q[0]-cand[1]['box'][2]))<12 and cand[0]['text']!=cand[1]['text']:
  return None,'AMBIGUOUS_UNIT_TOKENS'
 return cand[0],'UNIT_SAME_ROW_GEOMETRY'
def main():
 rows=loadcsv(SEM/'V17-1609-SEMANTIC-FIELD-REGISTER.csv')
 original={x['candidate_id']:x for x in loadcsv(TRIAGE/'V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv')}
 assert len(rows)==1609 and len(original)==2104
 db=sqlite3.connect(f'file:{LEDGER.resolve().as_posix()}?mode=ro',uri=True)
 pages={(r[1],int(r[2])):dict(page_key=r[0],original_ocr_json=r[3]) for r in db.execute('SELECT page_key,source_sha,page,original_ocr_json FROM pages')}
 cache={}; repaired=[];audit=[];stats=Counter()
 for r in rows:
  key=(r['source_sha256'],int(r['page']))
  if key not in cache:cache[key]=loadpage(db,pages[key]) if key in pages else []
  tokens=cache[key];flags=set(filter(None,r['blocking_flags'].split(';')))
  new=dict(r);change={};method={}
  if 'MISSING_UNIT_REGION' in flags:
   unit,why=select_unit(tokens,r)
   method['unit']=why
   if unit and good(unit['text']):
    new['unit']=unit['text'];new['unit_evidence']=json.dumps(unit,ensure_ascii=False);change['unit']=unit['text']
  if flags & {'TOO_SHORT_GENERIC_NAME','NAME_WITHOUT_CHINESE_LABEL','DESCRIPTION_NOT_ITEM_NAME_SUSPECT'}:
   name,why=select_name(tokens,r);method['name']=why
   if name and valid_name(name['text']) and name['text']!=r['project_name']:
    new['project_name']=name['text'];new['name_evidence']=json.dumps(name,ensure_ascii=False);change['name']=name['text']
  remaining=set(flags)
  if 'unit' in change:remaining.discard('MISSING_UNIT_REGION')
  if 'name' in change:
   remaining-={'TOO_SHORT_GENERIC_NAME','NAME_WITHOUT_CHINESE_LABEL','DESCRIPTION_NOT_ITEM_NAME_SUSPECT'}
  # Rows unchanged in V17 are still not source-truth-approved; no replacement of staging DB.
  if not remaining and flags and change:
   decision='MACHINE_FIELD_REPAIR_PROPOSAL_COMPLETE_NOT_APPROVED'
  elif remaining:decision='REQUIRES_FOCUSED_IMAGE_OR_MANUAL_EVIDENCE'
  else:decision='V17_MACHINE_FIELD_BASELINE_RETAINED'
  details=dict(candidate_id=r['candidate_id'],source_id=r['source_id'],page=r['page'],old_name=r['project_name'],proposed_name=new['project_name'],
   old_unit=r['unit'],proposed_unit=new['unit'],proposed_changes=change,methods=method,unresolved_flags=sorted(remaining),
   decision=decision,source_image=r['evidence_image'],source_truth_verified=False,formal_publishable=False)
  audit.append(details);stats[decision]+=1
  if decision=='MACHINE_FIELD_REPAIR_PROPOSAL_COMPLETE_NOT_APPROVED':repaired.append(new)
 db.close()
 def write(name,data):
  with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
   if not data:return
   fields=list(data[0]);w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
   for x in data:w.writerow({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in x.items()})
 write('V18-ALL-1609-REPAIR-AUDIT.csv',audit)
 write('V18-COMPLETE-FIELD-REPAIR-PROPOSALS-NOT-APPROVED.csv',repaired)
 write('V18-UNRESOLVED-FOCUSED-EVIDENCE.csv',[r for r in audit if r['decision']=='REQUIRES_FOCUSED_IMAGE_OR_MANUAL_EVIDENCE'])
 summary={'utc':datetime.now(timezone.utc).isoformat(),'processed':len(audit),'classification':dict(stats),
 'proposed_complete_repairs':len(repaired),'source_truth_verified':0,'formal_price_published':0,
 'never_rewrite_V17_or_registry':True}
 (OUT/'V18-TARGETED-SEMANTIC-REPAIR-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
