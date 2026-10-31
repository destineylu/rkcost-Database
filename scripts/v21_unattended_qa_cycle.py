"""V21 unattended QA cycle: resume safe checkpoints and re-validate isolated evidence.
No whole-corpus OCR; never writes to official Registry/V9, never business-approves prices.
"""
from __future__ import annotations
import json,subprocess,sys,sqlite3,hashlib,os,time
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
V=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=V/'v21-unattended-qa';OUT.mkdir(parents=True,exist_ok=True)
LOCK=OUT/'run.lock'
TASKS=[
 'v20_ordinary_price_exception_audit.py',
 'v20_ordinary_source_image_packets.py',
 'v20_special_price_schema_gate.py',
 'v20_stage_special_price_types.py',
 'v21_comparative_column_group_audit.py',
 'v21_native_price_cell_reconciliation.py',
 'v21_ocr_rowstrip_numeric_crosscheck.py',
 'v21_correction_hypothesis_staging.py',
 'v21_1349_pdf_progress_ledger.py',
 'v22_page_recall_risk_inventory.py',
 'v22_comparative_header_role_gate.py',
]
def utc():return datetime.now(timezone.utc).isoformat()
def checkdb(path,table,count):
 con=sqlite3.connect(f'file:{path.resolve().as_posix()}?mode=ro',uri=True)
 try:
  assert con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
  assert con.execute('SELECT count(*) FROM '+table).fetchone()[0]==count
  if table=='entries':assert con.execute('SELECT count(*) FROM entries WHERE approval<>"NOT_APPROVED" OR formal_publishable<>0').fetchone()[0]==0
  if table=='special_price_rows':assert con.execute('SELECT count(*) FROM special_price_rows WHERE approval<>"NOT_APPROVED" OR formal_publishable<>0').fetchone()[0]==0
  if table=='corrections':assert con.execute('SELECT count(*) FROM corrections WHERE auto_apply<>0 OR formal_price_publishable<>0').fetchone()[0]==0
 finally:con.close()
def main():
 fd=None
 try:
  fd=os.open(str(LOCK),os.O_CREAT|os.O_EXCL|os.O_WRONLY)
  os.write(fd,json.dumps({'pid':os.getpid(),'utc':utc()}).encode());os.close(fd);fd=None
 except FileExistsError:
  # fail closed: do not create overlapping independent writers.
  print('V21_QA_ALREADY_LOCKED');return
 report=dict(started_utc=utc(),tasks=[],full_corpus_ocr_restarted=False,official_registry_unchanged=True)
 try:
  # Targeted OCR only if the 323-image dedicated checkpoint has pending rows.
  gpu_db=V/'v21-ocr-exception-gpu-rowstrips/v21-targeted-gpu-row-checkpoints.sqlite3'
  if gpu_db.exists():
   con=sqlite3.connect(f'file:{gpu_db.resolve().as_posix()}?mode=ro',uri=True)
   done=con.execute("SELECT count(*) FROM records WHERE status='DONE'").fetchone()[0];con.close()
  else:done=0
  if done<323:
   venv=ROOT/'runtime/v16-gpu-venv/Scripts/python.exe'
   if not venv.is_file():raise RuntimeError('GPU environment missing, no CPU fallback')
   cmd=[str(venv),str(ROOT/'scripts/v21_gpu_ocr_exception_rowstrip_recheck.py'),'--max-minutes','12']
   run=subprocess.run(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=14*60)
   report['tasks'].append(dict(name='targeted_323_OCR',returncode=run.returncode,output=run.stdout[-900:]))
   if run.returncode:raise RuntimeError('Targeted OCR recheck failed; preserving checkpoint')
  for name in TASKS:
   p=ROOT/'scripts'/name
   if not p.is_file():raise FileNotFoundError(name)
   run=subprocess.run([sys.executable,str(p)],cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,timeout=160)
   report['tasks'].append(dict(name=name,returncode=run.returncode,output=run.stdout[-800:]))
   if run.returncode:raise RuntimeError('QA failed: '+name+': '+run.stdout[-800:])
  checkdb(V/'v18-unified-machine-candidate-queue/v18-unified-preapproval.sqlite3','entries',5929)
  checkdb(V/'v20-special-price-structure-gates/v20-special-price-typed-quarantine.sqlite3','special_price_rows',4532)
  checkdb(V/'v21-correction-hypotheses/v21-proposed-field-corrections.sqlite3','corrections',99)
  p22=V/'v22-page-recall-evidence/V22-PAGE-RECALL-SUMMARY.json'
  c22=V/'v22-comparative-header-binding/V22-QUOTE-COLUMN-BINDING-SUMMARY.json'
  j22=json.loads(p22.read_text('utf8'));q22=json.loads(c22.read_text('utf8'))
  assert j22['pages']==14265 and j22['unmatched_candidate_rows']==2104
  assert q22['source_quote_records']==3587 and q22['source_groups']==1507
  report['integrity']='PASS'
 except Exception as e:
  report['integrity']='FAIL_CLOSED';report['error']=type(e).__name__+':'+str(e)[:300]
 finally:
  report['completed_utc']=utc()
  (OUT/'V21-UNATTENDED-QA-LATEST.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
  if LOCK.exists():LOCK.unlink()
  print(json.dumps(dict(integrity=report['integrity'],tasks=len(report['tasks']),completed_utc=report['completed_utc'],error=report.get('error','')),ensure_ascii=False))
  if report['integrity']!='PASS':raise RuntimeError('V21_QA_FAILED_CLOSED')
if __name__=='__main__':main()
