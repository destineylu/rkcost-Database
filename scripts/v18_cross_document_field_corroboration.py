"""Cross-document conservative field corroboration for 287 unresolved; no field auto-approval."""
import csv,sqlite3,json,re,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
GPU=BASE/'v18-gpu-local-field-recheck'
SEM=BASE/'v17-semantic-field-gate'
UNIFIED=BASE/'v18-unified-machine-candidate-queue/v18-unified-preapproval.sqlite3'
OUT=BASE/'v18-cross-document-corroboration';OUT.mkdir(parents=True,exist_ok=True)
def load(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def norm(s):return re.sub(r'[\W_]+','',str(s or '')).lower()
def main():
 original={r['candidate_id']:r for r in load(SEM/'V17-1609-SEMANTIC-FIELD-REGISTER.csv')}
 pending=[r for r in load(GPU/'V18-GPU-317-SEMANTIC-FIELD-MERGE.csv') if r['status']!='GPU_LOCAL_REPAIR_PROPOSAL_COMPLETE_NOT_APPROVED']
 assert len(pending)==287
 db=sqlite3.connect(f'file:{UNIFIED.resolve().as_posix()}?mode=ro',uri=True)
 match=collections.defaultdict(list)
 for kind,sha,name,unit,q,p,a in db.execute('SELECT source_kind,source_sha,name_text,unit,quantity,unit_price,amount FROM entries'):
  if name and unit and len(norm(name))>=4:match[(norm(name),str(q).replace(',',''),str(p).replace(',',''),str(a).replace(',',''))].append((unit,sha,kind))
 db.close()
 audit=[];proposals=[];stats=collections.Counter()
 for r in pending:
  old=original[r['candidate_id']];flags=r['unresolved_flags']
  key=(norm(old['project_name']),old['quantity'].replace(',',''),old['unit_price'].replace(',',''),old['amount'].replace(',',''))
  donors=[x for x in match.get(key,[]) if x[1]!=old['source_sha256']]
  distinct_shas={x[1] for x in donors};units={x[0] for x in donors}
  proposed=''
  if 'MISSING_UNIT_REGION' in flags and len(units)==1 and len(distinct_shas)>=2:
   proposed=next(iter(units));state='CROSS_DOCUMENT_UNIT_CORROBORATION_NOT_SOURCE_TRUTH'
  elif donors:state='OTHER_DOCUMENT_MATCH_NOT_SUFFICIENT'
  else:state='NO_INDEPENDENT_MATCH'
  stats[state]+=1
  x=dict(candidate_id=r['candidate_id'],source_id=r['source_id'],page=r['page'],
    name=old['project_name'],original_unit=old['unit'],proposed_unit=proposed,
    independent_donor_source_count=len(distinct_shas),donor_source_shas=';'.join(sorted(distinct_shas)[:12]),
    donor_unit_variants=';'.join(sorted(units)),status=state,
    source_truth_verified=False,publication_authorized=False)
  audit.append(x)
  if proposed:proposals.append(x)
 def output(name,rows):
  with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
   if rows:
    w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
 output('V18-287-CROSS-DOCUMENT-CHECK.csv',audit)
 output('V18-CROSS-DOCUMENT-FIELD-HYPOTHESES-NOT-APPROVED.csv',proposals)
 result=dict(utc=datetime.now(timezone.utc).isoformat(),unresolved_examined=len(audit),
  classification=dict(stats),independent_donor_hypotheses=len(proposals),
  source_truth_verified=0,registry_changed=False)
 (OUT/'V18-CROSS-DOCUMENT-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
