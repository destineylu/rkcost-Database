"""V18 source-PDF attestation, machine crosscheck, 479 alternate-column safeguards and error-page PDF checks.
Read-only upstream, writes separate attestation files. No OCR and no approvals.
"""
from __future__ import annotations
import csv,hashlib,json,sqlite3,collections,time
from pathlib import Path
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V16=BASE/'v16-full-source-acceptance'
TRIAGE=V16/'v16-row-candidate-triage'
SEM=V16/'v17-semantic-field-gate'
V18=V16/'v18-targeted-semantic-repair'
OUT=V16/'v18-source-pdf-reconciliation';OUT.mkdir(parents=True,exist_ok=True)
def rows(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def hashfile(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
 return h.hexdigest()
def num(s):
 try:return Decimal(str(s).replace(',','').replace('￥','').replace('¥','').strip())
 except (ValueError,InvalidOperation):return None
def write(name,data):
 if not data:return
 with (OUT/name).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(data[0]));w.writeheader();w.writerows(data)
def main():
 import fitz
 allc=rows(TRIAGE/'V16-2104-PRICE-ROW-CANDIDATE-TRIAGE.csv')
 semantic=rows(SEM/'V17-1609-SEMANTIC-FIELD-REGISTER.csv')
 repairs=rows(V18/'V18-COMPLETE-FIELD-REPAIR-PROPOSALS-NOT-APPROVED.csv')
 errors=rows(TRIAGE/'V16-13-ORIGINAL-OCR-ERROR-PAGE-TRIAGE.csv')
 db=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 machine=collections.defaultdict(list)
 for sid,page,sha,nm,unit,q,p,a,did in db.execute('SELECT source_id,page_number,source_sha256,item_name,unit,quantity,unit_price,amount,draft_id FROM machine_row_drafts'):
  machine[(sha,int(page))].append((did,nm,unit,num(q),num(p),num(a)))
 db.close()
 pdf_paths={}
 for r in allc:pdf_paths[r['source_sha256']]=r['source_pdf_path']
 for r in errors:pdf_paths[r['source_sha256']]=r['source_pdf_path']
 pdf_status={};documents={}
 for sha,relative in pdf_paths.items():
  path=ROOT/relative
  if not path.is_file():pdf_status[sha]='SOURCE_PDF_MISSING';continue
  try:
   actual=hashfile(path)
   pdf_status[sha]='SOURCE_PDF_HASH_MATCH' if actual.lower()==sha.lower() else 'SOURCE_PDF_HASH_MISMATCH'
  except OSError:pdf_status[sha]='SOURCE_PDF_UNREADABLE'
  if pdf_status[sha]=='SOURCE_PDF_HASH_MATCH':
   try:
    d=fitz.open(path);documents[sha]=dict(page_count=len(d),is_pdf=d.is_pdf);d.close()
   except Exception as ex: documents[sha]=dict(page_count=-1,error=type(ex).__name__)
 proofs=[]
 semantic_by={r['candidate_id']:r for r in semantic}
 repaired_ids={r['candidate_id'] for r in repairs}
 for r in allc:
  cid=r['candidate_id'];q,p,a=map(num,(r['quantity'],r['unit_price'],r['printed_amount']))
  exact=[];same_values=[]
  for m in machine[(r['source_sha256'],int(r['page']))]:
   if m[3:6]==(q,p,a):same_values.append(m[0])
   if m[3:6]==(q,p,a) and m[1] and len(m[1])>2:exact.append(m[0])
  doc=documents.get(r['source_sha256'],{})
  page_valid=int(r['page'])>=1 and int(r['page'])<=doc.get('page_count',0)
  category='SOURCE_PDF_AND_PAGE_HASH_ATTESTED' if pdf_status.get(r['source_sha256'])=='SOURCE_PDF_HASH_MATCH' and page_valid else 'BLOCKED_SOURCE_PDF_OR_PAGE'
  prior=r['match_category']
  if prior in ('OTHER_PRICE_OR_ADJUSTMENT_COLUMN_SAME_ITEM','DUPLICATE_PRIMARY_OR_DUPLICATE_HEADER'):
   disposition='QUARANTINED_ALTERNATE_OR_DUPLICATE_HYPOTHESIS_NOT_DROPPED'
  elif cid in repaired_ids:
   disposition='MACHINE_FIELD_REPAIR_PROPOSAL_NEEDS_SOURCE_TRUTH'
  elif cid in semantic_by and semantic_by[cid]['blocking_flags']=='':
   disposition='MACHINE_STAGED_REQUIRES_CONTRACT_AND_ROW_TRUTH'
  elif cid in semantic_by:
   disposition='FIELD_EVIDENCE_INCOMPLETE'
  else:
   disposition='NUMERIC_OCR_OR_ARITHMETIC_CONFLICT'
  proofs.append(dict(candidate_id=cid,source_id=r['source_id'],page=r['page'],
    source_sha256=r['source_sha256'],source_pdf_path=r['source_pdf_path'],pdf_attestation=pdf_status.get(r['source_sha256']),
    source_page_exists=page_valid,document_pages=doc.get('page_count',-1),
    same_page_machine_triple_matches=len(same_values),machine_draft_ids=';'.join(same_values[:10]),
    machine_matching_triple_with_name=len(exact),
    match_category=prior,disposition=disposition,evidence_integrity=category,
    source_field_truth_approved=False,formal_publishable=False))
 write('V18-2104-SOURCE-PDF-AND-MACHINE-CROSSCHECK.csv',proofs)
 error_proofs=[]
 for r in errors:
  status=pdf_status.get(r['source_sha256'],'NOT_CHECKED')
  page=int(r['page']);doc=documents.get(r['source_sha256'],{})
  valid=0<page<=doc.get('page_count',0)
  text_chars=-1;image_count=-1
  if valid and status=='SOURCE_PDF_HASH_MATCH':
   try:
    d=fitz.open(ROOT/r['source_pdf_path']);pg=d[page-1]
    text_chars=len(pg.get_text('text'));image_count=len(pg.get_images(full=False));d.close()
   except Exception:text_chars=-1
  error_proofs.append(dict(source_id=r['source_id'],page=page,category=r['category'],
     pdf_hash_status=status,page_exists=valid,native_text_chars=text_chars,embedded_images=image_count,
     initial_ocr_status=r['original_ocr_status'],independent_ocr_status=r['independent_text_readback_status'],
     row_classification_is_machine_only=True,confirmed_nonprice=False,exclude_from_recall_denominator=False))
 write('V18-13-ORIGINAL-OCR-ERROR-SOURCE-PDF-ATTESTATION.csv',error_proofs)
 status=collections.Counter(x['pdf_attestation'] for x in proofs)
 cls=collections.Counter(x['disposition'] for x in proofs)
 errs=collections.Counter(x['pdf_hash_status'] for x in error_proofs)
 result=dict(utc=datetime.now(timezone.utc).isoformat(),candidate_rows=len(proofs),unique_pdf_sources=len(pdf_paths),
    pdf_hash_counts=dict(collections.Counter(pdf_status.values())),candidate_pdf_status=dict(status),
    disposition=dict(cls),exact_numeric_triples_with_machine=sum(x['same_page_machine_triple_matches']>0 for x in proofs),
    error_pages=len(error_proofs),error_source_hash_status=dict(errs),
    verified_source_business_prices=0,published_prices=0,source_pdf_hash_not_price_truth=True,
    source_pdfs_unchanged=True,registry_unchanged=True)
 (OUT/'V18-SOURCE-RECONCILIATION-SUMMARY.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
