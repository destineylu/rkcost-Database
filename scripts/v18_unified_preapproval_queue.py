"""Build an isolated unified evidence-backed machine candidate queue (not historical approved prices)."""
from __future__ import annotations
import csv,sqlite3,json,hashlib
from pathlib import Path
from collections import Counter
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
MACHINE=BASE/'v18-original-machine-row-gate'
SEM=BASE/'v17-semantic-field-gate'
REPAIR=BASE/'v18-targeted-semantic-repair'
GPU=BASE/'v18-gpu-local-field-recheck'
TOKEN=BASE/'v19-existing-machine-row-token-audit'
OUT=BASE/'v18-unified-machine-candidate-queue';OUT.mkdir(parents=True,exist_ok=True)
DB=OUT/'v18-unified-preapproval.sqlite3'
def load(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def proof(r,kind):
 return json.dumps({'source_pdf_path':r.get('pdf_path',r.get('source_pdf_path','')),
    'source_image_path':r.get('evidence_image',''),'source_row_bbox':r.get('page_bbox',r.get('numeric_crop_bbox','')),
    'name_ocr_region':r.get('name_evidence',''),'unit_ocr_region':r.get('unit_evidence',''),
    'specification_ocr_regions':r.get('spec_evidence',''),'source_kind':kind},ensure_ascii=False)
def execute():
 machine=load(MACHINE/'V18-MACHINE-FIELDS-COMPLETE-NOT-APPROVED.csv')
 geometric=load(SEM/'V17-MACHINE-STAGING-CANDIDATES-NOT-APPROVED.csv')
 repairs=load(REPAIR/'V18-COMPLETE-FIELD-REPAIR-PROPOSALS-NOT-APPROVED.csv')
 gpu_proposals=load(GPU/'V18-GPU-REPAIR-PROPOSALS-NOT-APPROVED.csv')
 baseline={r['candidate_id']:r for r in load(SEM/'V17-1609-SEMANTIC-FIELD-REGISTER.csv')}
 supplemented=[]
 for proposal in gpu_proposals:
  x=dict(baseline[proposal['candidate_id']]);x['project_name']=proposal['proposed_name'];x['unit']=proposal['proposed_unit'];x['source_row_truth_notes']='GPU_V5_FOCUSED_NOT_SOURCE_TRUTH'
  supplemented.append(x)
 full_machine={r['draft_id']:r for r in load(MACHINE/'V18-9976-MACHINE-ROW-QUALITY-REGISTER.csv')}
 row_checks=load(TOKEN/'V19-9976-MACHINE-ROW-TOKEN-EVIDENCE.csv')
 role_verified=[full_machine[r['draft_id']] for r in row_checks if r['status']=='OCR_ROLE_GEOMETRY_CORROBORATES_MACHINE_FIELDS_NOT_SOURCE_TRUTH' and full_machine[r['draft_id']]['machine_status']=='MACHINE_DETAIL_REPAIR_REQUIRED']
 assert len(machine)==1877 and len(geometric)==1134 and len(repairs)==158 and len(supplemented)==30 and len(role_verified)==2730
 conn=sqlite3.connect(DB)
 conn.execute('PRAGMA journal_mode=WAL');conn.execute('PRAGMA busy_timeout=30000')
 conn.execute('''CREATE TABLE IF NOT EXISTS entries(
 candidate_key TEXT PRIMARY KEY, source_kind TEXT NOT NULL, source_sha TEXT NOT NULL,source_id TEXT NOT NULL,
 page INTEGER NOT NULL,name_text TEXT NOT NULL,specification_machine_text TEXT,unit TEXT NOT NULL,
 quantity TEXT,unit_price TEXT,amount TEXT,
 evidence_json TEXT NOT NULL,machine_quality_state TEXT NOT NULL,
 source_truth_status TEXT NOT NULL DEFAULT 'SOURCE_TRUTH_NOT_ESTABLISHED' CHECK(source_truth_status='SOURCE_TRUTH_NOT_ESTABLISHED'),
 approval TEXT NOT NULL DEFAULT 'NOT_APPROVED' CHECK(approval='NOT_APPROVED'),
 formal_publishable INTEGER NOT NULL DEFAULT 0 CHECK(formal_publishable=0),
 payload_hash TEXT NOT NULL)''')
 samples=[('ORIGINAL_MACHINE_DETAIL',machine,'draft_id','item_name'),('V17_GEOMETRIC_NAME_UNIT',geometric,'candidate_id','project_name'),('V18_FIELD_REPAIR_PROPOSAL',repairs,'candidate_id','project_name'),('V18_GPU_FIELD_REPAIR_PROPOSAL',supplemented,'candidate_id','project_name'),('V19_MACHINE_ROLE_CORROBORATED',role_verified,'draft_id','item_name')]
 counts=Counter();added=0
 for kind,group,keycol,namecol in samples:
  for r in group:
   ident=kind+':'+r[keycol]
   values=(ident,kind,r['source_sha256'],r['source_id'],int(r['page']),r[namecol],r.get('specification',''),r['unit'],r['quantity'],r['unit_price'],r['amount'],
     proof(r,kind),'MACHINE_FIELD_PRECHECK_ONLY' if kind not in ('V18_FIELD_REPAIR_PROPOSAL','V18_GPU_FIELD_REPAIR_PROPOSAL') else 'REPAIR_PROPOSAL_NEEDS_ORIGINAL_IMAGE_CONFIRMATION',
     'SOURCE_TRUTH_NOT_ESTABLISHED','NOT_APPROVED',0)
   ph=hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
   previous=conn.execute('SELECT payload_hash FROM entries WHERE candidate_key=?',(ident,)).fetchone()
   if previous:
    if previous[0]!=ph:raise RuntimeError('FROZEN_CANDIDATE_CHANGED: '+ident)
   else:conn.execute('INSERT INTO entries VALUES('+','.join('?' for _ in range(17))+')',values+(ph,));added+=1
   counts[kind]+=1
 conn.commit()
 n=conn.execute('SELECT count(*) FROM entries').fetchone()[0]
 assert n==sum(counts.values())
 assert conn.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert conn.execute("SELECT count(*) FROM entries WHERE approval!='NOT_APPROVED' OR formal_publishable!=0").fetchone()[0]==0
 summary=dict(utc=datetime.now(timezone.utc).isoformat(),isolated_preapproval_rows=n,distribution=dict(counts),
   inserted_on_this_run=added,db_quick_check='ok',formal_approvals=0,official_registry_modified=False,
   caution='This queue is not original PDF truth verification and cannot be published as historical prices.')
 (OUT/'V18-UNIFIED-PREAPPROVAL-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':execute()
