"""Auditable one-PDF-page business context attestation, NOT a price approval.

Explicit source-scope grants and reviewer action required. No batch publication.
"""
from __future__ import annotations
import sqlite3,hashlib,json
from pathlib import Path
from datetime import datetime,timezone

DB=Path(__file__).resolve().parents[2]/'runtime/registry/machine-price-catalog/pdf-page-context-attestations.sqlite3'
PRICE_STAGES={
 'estimate':'估算价','tender_initial':'投标初报价','tender_revised':'投标修订价',
 'contract_signed':'正式合同价','change_submitted':'变更送审价',
 'audit_opinion':'审计意见价','final_approved':'最终审定价',
 'framework_quote_attachment':'框架协议报价'
}
SCHEMA='''CREATE TABLE IF NOT EXISTS page_context_attestations(
 source_sha TEXT NOT NULL,source_id TEXT NOT NULL,page INTEGER NOT NULL,
 reviewer_id INTEGER NOT NULL,source_rows_sha TEXT NOT NULL,
 contract_reference TEXT NOT NULL,price_stage TEXT NOT NULL,
 business_context TEXT NOT NULL,confirmed_same_scope INTEGER NOT NULL CHECK(confirmed_same_scope=1),
 inspected_original_page INTEGER NOT NULL CHECK(inspected_original_page=1),
 recorded_utc TEXT NOT NULL,signature_sha TEXT NOT NULL,
 PRIMARY KEY(source_sha,page,reviewer_id));
CREATE TRIGGER IF NOT EXISTS page_context_no_update BEFORE UPDATE ON page_context_attestations
BEGIN SELECT RAISE(ABORT,'Immutable source context attestations'); END;
CREATE TRIGGER IF NOT EXISTS page_context_no_delete BEFORE DELETE ON page_context_attestations
BEGIN SELECT RAISE(ABORT,'Cannot delete source context attestations'); END;'''

def init(db_path=DB):
    db_path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(db_path)
    db.executescript(SCHEMA);db.close()

def manifest(rows):
    if not rows:raise ValueError('No candidate rows')
    items=[{k:str(r.get(k,'')) for k in ('kind','record_id','source_id','source_sha256','page','item_name','unit','quantity','unit_price','amount')} for r in rows]
    items.sort(key=lambda r:(r['kind'],r['record_id']))
    if len(set((r['kind'],r['record_id']) for r in items))!=len(items):raise ValueError('Duplicate record in manifest')
    return hashlib.sha256(json.dumps(items,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf8')).hexdigest()

def attest(*,sha,source_id,page,reviewer_id,rows,contract_reference,price_stage,business_context,
           inspected_original_page,confirmed_same_scope,db_path=DB):
    if inspected_original_page is not True or confirmed_same_scope is not True:
        raise ValueError('Reviewer must explicitly inspect source PDF page and confirm same contract scope')
    if price_stage not in PRICE_STAGES:raise ValueError('Price stage must be selected, not guessed')
    contract_reference=str(contract_reference).strip();context=str(business_context).strip()
    if not (4<=len(contract_reference)<=160):raise ValueError('Contract reference is required')
    if not (16<=len(context)<=2000):raise ValueError('Source page business context and limitations must be described')
    if not str(reviewer_id).isdigit() or int(reviewer_id)<=0:raise ValueError('Real authorized reviewer required')
    if len({(r['source_sha256'],int(r['page']),r['source_id']) for r in rows})!=1 or (rows[0]['source_sha256'],int(rows[0]['page']),rows[0]['source_id'])!=(sha,int(page),source_id):
        raise ValueError('Cross-file/page attestation refused')
    row_sha=manifest(rows)
    parts=[sha,source_id,int(page),int(reviewer_id),row_sha,contract_reference,price_stage,context,1,1]
    signature=hashlib.sha256(json.dumps(parts,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()
    init(db_path)
    db=sqlite3.connect(db_path,timeout=20)
    try:
        db.execute('BEGIN IMMEDIATE')
        old=db.execute('SELECT signature_sha FROM page_context_attestations WHERE source_sha=? AND page=? AND reviewer_id=?',(sha,int(page),int(reviewer_id))).fetchone()
        if old:
            if old[0]!=signature:raise ValueError('Existing signed attestation cannot be silently modified')
            db.commit();return 'UNCHANGED'
        db.execute('INSERT INTO page_context_attestations VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
                   (sha,source_id,int(page),int(reviewer_id),row_sha,contract_reference,price_stage,context,1,1,datetime.now(timezone.utc).isoformat(),signature))
        db.commit();return 'SIGNED_PAGE_CONTEXT_NOT_PRICE_APPROVED'
    except Exception:
        db.rollback();raise
    finally:db.close()

def read(sha,page,db_path=DB):
    if not db_path.is_file():return []
    conn=sqlite3.connect('file:'+db_path.resolve().as_posix()+'?mode=ro',uri=True)
    conn.row_factory=sqlite3.Row
    try:return [dict(x) for x in conn.execute('SELECT source_id,page,reviewer_id,contract_reference,price_stage,business_context,recorded_utc,source_rows_sha FROM page_context_attestations WHERE source_sha=? AND page=? ORDER BY recorded_utc',(sha,int(page)))]
    finally:conn.close()
