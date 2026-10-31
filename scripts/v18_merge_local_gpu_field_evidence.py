"""Conservative geometry merge of V18 GPU-local OCR readbacks into focused repair proposals."""
from __future__ import annotations
import csv,json,sqlite3,collections,re
from pathlib import Path
from datetime import datetime,timezone
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scripts.v18_targeted_semantic_repair import select_name,select_unit,valid_name,loadcsv
from scripts.v17_semantic_field_gate import UNITS,norm
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
ORIG=BASE/'v17-semantic-field-gate/V17-1609-SEMANTIC-FIELD-REGISTER.csv'
PREV=BASE/'v18-targeted-semantic-repair/V18-UNRESOLVED-FOCUSED-EVIDENCE.csv'
DB=BASE/'v18-gpu-local-field-recheck/local-field-ocr-checkpoints.sqlite3'
OUT=BASE/'v18-gpu-local-field-recheck'
def load(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return {r['candidate_id']:r for r in csv.DictReader(f)}
def main():
 prior=load(ORIG);unresolved=load(PREV)
 con=sqlite3.connect(f'file:{DB.resolve().as_posix()}?mode=ro',uri=True)
 assert len(unresolved)==317
 audit=[];ready=[];counts=collections.Counter()
 for cid,r in unresolved.items():
  c=con.execute('SELECT status,region_predictions,error FROM crop_results WHERE candidate_id=?',(cid,)).fetchone()
  old=prior[cid];flags=set(filter(None,old['blocking_flags'].split(';')))
  if not c or c[0]!='DONE':continue
  entries=json.loads(c[1]);tokens=[]
  for z in entries:
   if float(z.get('score',0))<.90 or float(z.get('detector_score',0))<.72:continue
   text=norm(z.get('text',''));box=z.get('source_box')
   if not text or not isinstance(box,list) or len(box)!=4:continue
   tokens.append(dict(text=text,box=box,origin='GPU_V5_FOCUSED',score=float(z['score'])))
  changed={};methods={}
  if 'MISSING_UNIT_REGION' in flags:
   u,why=select_unit(tokens,old);methods['unit']=why
   if u and norm(u['text']).lower().replace(' ','') in UNITS:
    changed['unit']=u['text']
  if flags & {'TOO_SHORT_GENERIC_NAME','NAME_WITHOUT_CHINESE_LABEL','DESCRIPTION_NOT_ITEM_NAME_SUSPECT'}:
   n,why=select_name(tokens,old);methods['name']=why
   if n and valid_name(n['text']) and n['text']!=old['project_name']:
    changed['project_name']=n['text']
  remaining=set(flags)
  if 'unit' in changed:remaining.discard('MISSING_UNIT_REGION')
  if 'project_name' in changed:remaining-={'TOO_SHORT_GENERIC_NAME','NAME_WITHOUT_CHINESE_LABEL','DESCRIPTION_NOT_ITEM_NAME_SUSPECT'}
  if remaining:state='GPU_LOCAL_READBACK_STILL_REQUIRES_EVIDENCE'
  elif changed:state='GPU_LOCAL_REPAIR_PROPOSAL_COMPLETE_NOT_APPROVED'
  else:state='NO_UNAMBIGUOUS_ADDITIONAL_CORRECTION'
  entry=dict(candidate_id=cid,source_id=old['source_id'],page=old['page'],
   old_name=old['project_name'],proposed_name=changed.get('project_name',old['project_name']),
   old_unit=old['unit'],proposed_unit=changed.get('unit',old['unit']),
   numeric_quantity=old['quantity'],numeric_unit_price=old['unit_price'],numeric_amount=old['amount'],
   methods=json.dumps(methods,ensure_ascii=False),gpu_region_predictions=c[1],
   unresolved_flags=';'.join(sorted(remaining)),status=state,
   evidence_image=old['evidence_image'],source_truth_verified=False,approved=False)
  audit.append(entry);counts[state]+=1
  if state=='GPU_LOCAL_REPAIR_PROPOSAL_COMPLETE_NOT_APPROVED':ready.append(entry)
 con.close()
 def export(name,items):
  with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
   if not items:return
   w=csv.DictWriter(f,fieldnames=list(items[0]));w.writeheader();w.writerows(items)
 export('V18-GPU-317-SEMANTIC-FIELD-MERGE.csv',audit)
 export('V18-GPU-REPAIR-PROPOSALS-NOT-APPROVED.csv',ready)
 status=dict(timestamp=datetime.now(timezone.utc).isoformat(),original_unresolved=317,processed=len(audit),
   status=dict(counts),new_gpu_machine_repair_proposals=len(ready),formal_approved=0,
   original_sources_unchanged=True,registry_unchanged=True)
 (OUT/'V18-GPU-MERGE-SUMMARY.json').write_text(json.dumps(status,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(status,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
