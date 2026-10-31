"""Stage machine candidate records into an isolated V17 SQLite; never official Registry."""
from __future__ import annotations
import csv,json,sqlite3,hashlib
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance/v17-semantic-field-gate'
SOURCE=OUT/'V17-MACHINE-STAGING-CANDIDATES-NOT-APPROVED.csv'
DB=OUT/'v17-machine-candidate-staging.sqlite3'
rows=list(csv.DictReader(SOURCE.open('r',encoding='utf-8-sig',newline='')))
assert len(rows)>0 and len({x['candidate_id'] for x in rows})==len(rows)
con=sqlite3.connect(DB);con.execute('PRAGMA journal_mode=WAL');con.execute('PRAGMA busy_timeout=30000')
con.executescript('''CREATE TABLE IF NOT EXISTS candidates (
  candidate_id TEXT PRIMARY KEY, source_id TEXT NOT NULL, source_sha256 TEXT NOT NULL,
  source_pdf_path TEXT NOT NULL, page INTEGER NOT NULL, item_name TEXT NOT NULL,
  specification_machine_ocr TEXT NOT NULL, unit TEXT NOT NULL,
  quantity TEXT NOT NULL, unit_price TEXT NOT NULL, amount TEXT NOT NULL,
  numeric_bbox_json TEXT NOT NULL, name_evidence_json TEXT NOT NULL,
  unit_evidence_json TEXT NOT NULL, spec_evidence_json TEXT NOT NULL,
  header_evidence_json TEXT NOT NULL, source_image_path TEXT NOT NULL,
  machine_row_status TEXT NOT NULL CHECK(machine_row_status='MACHINE_STAGED_NEEDS_SOURCE_TRUTH'),
  approval_state TEXT NOT NULL CHECK(approval_state='NOT_APPROVED'),
  formal_publishable INTEGER NOT NULL DEFAULT 0 CHECK(formal_publishable=0),
  payload_hash TEXT NOT NULL, staged_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_candidates_source ON candidates(source_sha256,page);
''')
now=datetime.now(timezone.utc).isoformat();inserted=0;identical=0
for r in rows:
 assert r['semantic_status']=='GEOMETRIC_FIELD_EVIDENCE_COMPLETE' and not r['blocking_flags']
 assert r['source_semantics_truth_verified']=='False' and r['formal_price_published']=='False'
 assert Path(r['evidence_image']).is_file() and r['project_name'] and r['unit']
 stable=[r[k] for k in ('candidate_id','source_id','source_sha256','source_pdf_path','page','project_name','specification','unit','quantity','unit_price','amount','numeric_crop_bbox','name_evidence','unit_evidence','spec_evidence','column_headers','evidence_image')]
 payload_hash=hashlib.sha256(json.dumps(stable,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
 previous=con.execute('SELECT payload_hash FROM candidates WHERE candidate_id=?',(r['candidate_id'],)).fetchone()
 if previous:
  if previous[0]!=payload_hash:raise RuntimeError('Candidate payload changed; refuse silent overwrite: '+r['candidate_id'])
  identical+=1;continue
 con.execute('''INSERT INTO candidates VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',(
  r['candidate_id'],r['source_id'],r['source_sha256'],r['source_pdf_path'],int(r['page']),r['project_name'],
  r['specification'],r['unit'],r['quantity'],r['unit_price'],r['amount'],r['numeric_crop_bbox'],
  r['name_evidence'],r['unit_evidence'],r['spec_evidence'],r['column_headers'],r['evidence_image'],
  'MACHINE_STAGED_NEEDS_SOURCE_TRUTH','NOT_APPROVED',0,payload_hash,now))
 inserted+=1
con.commit();count=con.execute('SELECT count(*) FROM candidates').fetchone()[0]
assert count==len(rows)
assert con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
assert con.execute('SELECT count(*) FROM candidates WHERE formal_publishable<>0 OR approval_state<>"NOT_APPROVED"').fetchone()[0]==0
out=dict(timestamp=now,source_csv_rows=len(rows),isolated_staged_candidate_count=count,newly_inserted=inserted,unchanged_existing=identical,
    database_integrity='ok',formal_publishable=0,approval_state='NOT_APPROVED',source_truth_verified=0,
    destination=str(DB),original_registry_mutated=False)
(OUT/'V17-CANDIDATE-STAGING-STATUS.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps(out,ensure_ascii=False,indent=2))
