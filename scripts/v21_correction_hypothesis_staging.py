"""V21 isolated correction hypothesis register; no source row mutation or auto approval."""
from __future__ import annotations
import csv,json,sqlite3,hashlib,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
V=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=V/'v21-correction-hypotheses';OUT.mkdir(parents=True,exist_ok=True)
DB=OUT/'v21-proposed-field-corrections.sqlite3'
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def run():
 sr=read(V/'v21-native-price-cell-reconciliation/V21-514-NATIVE-SOURCE-CELL-CHECK.csv')
 ocr=read(V/'v21-ocr-exception-gpu-rowstrips/V21-323-GPU-NUMERIC-CROSSCHECK.csv')
 imgs={r['draft_id']:r for r in read(V/'v20-ordinary-source-image-packets/V20-837-ORIGINAL-ROW-IMAGE-EVIDENCE.csv')}
 data=[]
 for r in sr:
  ch=json.loads(r['correction_proposal'])
  if ch:data.append((r['draft_id'],'NATIVE_SOURCE_CELL_ONE_NUMBER',r['source_id'],r['page'],ch,
   'NATIVE_CELL_NUMERIC_TOKEN_ARITHMETIC_ONLY',imgs[r['draft_id']]['row_image']))
 for r in ocr:
  ch=json.loads(r['correction_hypothesis'])
  if ch:data.append((r['draft_id'],'GPU_ROWSTRIP_NUMBER',r['source_id'],r['page'],ch,
   'GPU_V5_REGION_AND_ARITHMETIC_REQUIRES_ROW_BINDING',imgs[r['draft_id']]['row_image']))
 assert len(data)==99,len(data)
 con=sqlite3.connect(DB);con.execute('PRAGMA journal_mode=WAL')
 con.execute('''CREATE TABLE IF NOT EXISTS corrections(
  candidate_key TEXT PRIMARY KEY,draft_id TEXT NOT NULL,source_id TEXT,page INTEGER,source_method TEXT,
  proposed_json TEXT NOT NULL,evidence_image TEXT NOT NULL,reason TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status='PROPOSAL_ONLY_NOT_CONFIRMED'),
  auto_apply INTEGER NOT NULL CHECK(auto_apply=0),formal_price_publishable INTEGER NOT NULL CHECK(formal_price_publishable=0),
  payload_digest TEXT NOT NULL)''')
 new=0
 for did,kind,sid,page,values,reason,image in data:
  key=kind+':'+did;proposed=json.dumps(values,ensure_ascii=False,sort_keys=True)
  values=(key,did,sid,int(page),kind,proposed,image,reason,'PROPOSAL_ONLY_NOT_CONFIRMED',0,0)
  digest=hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
  previous=con.execute('SELECT payload_digest FROM corrections WHERE candidate_key=?',(key,)).fetchone()
  if previous:
   if previous[0]!=digest:raise RuntimeError('proposal changed: '+key)
   continue
  con.execute('INSERT INTO corrections VALUES('+','.join('?' for _ in range(12))+')',values+(digest,));new+=1
 con.commit()
 assert con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
 assert con.execute('SELECT count(*) FROM corrections').fetchone()[0]==99
 assert con.execute('SELECT count(*) FROM corrections WHERE auto_apply!=0 OR formal_price_publishable!=0').fetchone()[0]==0
 res=dict(timestamp=datetime.now(timezone.utc).isoformat(),total_hypotheses=99,new_this_run=new,
  groups=dict(con.execute('SELECT source_method,count(*) FROM corrections GROUP BY source_method')),
  auto_applied=0,formally_confirmed=0,registry_unchanged=True)
 (OUT/'V21-CORRECTION-HYPOTHESIS-STATUS.json').write_text(json.dumps(res,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(res,ensure_ascii=False,indent=2))
if __name__=='__main__':run()
