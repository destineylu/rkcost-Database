"""Immutable per-source-row dual human review of PDF candidates (not PricePublication).

Fast batch workflow: reviewers inspect one PDF page, explicitly select the rows
checked, and sign a frozen preflight snapshot. Independent reviewer must differ.
It never changes machine OCR fields or formal historical-price tables.
"""
import hashlib
import json
import sqlite3
from pathlib import Path
from datetime import datetime,timezone

ROOT=Path(__file__).resolve().parents[2]
REVIEWS=ROOT/'runtime/registry/machine-price-catalog/pdf-row-review-signatures.sqlite3'
CATALOG=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
CONTEXT=ROOT/'runtime/registry/machine-price-catalog/pdf-page-context-attestations.sqlite3'
STAGES={'first':'core.review_v9_stage','second':'core.add_reviewdecision'}

DDL="""CREATE TABLE IF NOT EXISTS signatures(
 kind TEXT NOT NULL,record_id TEXT NOT NULL,stage TEXT NOT NULL
     CHECK(stage IN ('first','second')),
 source_sha TEXT NOT NULL,page INTEGER NOT NULL,source_id TEXT NOT NULL,
 reviewer_id INTEGER NOT NULL,record_sha TEXT NOT NULL,
 first_attestation_sha TEXT NOT NULL,
 stage_price_category TEXT NOT NULL,
 contract_reference TEXT NOT NULL,
 source_doc_evidence_id TEXT NOT NULL,
 signed_utc TEXT NOT NULL,review_reason TEXT NOT NULL,
 decision TEXT NOT NULL CHECK(decision='ACCEPT_REVIEWED_PDF_ROW_NOT_FORMAL_PUBLICATION'),
 PRIMARY KEY(kind,record_id,stage));
CREATE INDEX IF NOT EXISTS idx_pdf_row_signature_page ON signatures(source_sha,page);
CREATE TRIGGER IF NOT EXISTS pdf_row_signature_no_change
BEFORE UPDATE ON signatures BEGIN SELECT RAISE(ABORT,'Immutable review signature'); END;
CREATE TRIGGER IF NOT EXISTS pdf_row_signature_no_delete
BEFORE DELETE ON signatures BEGIN SELECT RAISE(ABORT,'Immutable review signature'); END;"""

def rows_digest_field(r):
    vals=[str(r.get(k) or '') for k in ('item_name','unit','quantity','unit_price','amount')]
    values=[r['kind'],r['record_id'],r['source_sha256'],int(r['page'])]+vals
    return hashlib.sha256(json.dumps(values,ensure_ascii=False,separators=(',',':')).encode('utf8')).hexdigest()

def page_rows(cat,sha,page):
    union="""(
       SELECT 'draft' AS kind,draft_id AS record_id,source_id,source_sha256,page,
           item_name,unit,quantity,unit_price,amount FROM observations
       UNION ALL
       SELECT 'supplement' AS kind,candidate_id AS record_id,source_id,source_sha256,page,
           item_name,unit,quantity,unit_price,amount FROM supplemental_candidates
    )"""
    return [dict(x) for x in cat.execute('SELECT * FROM '+union+' WHERE source_sha256=? AND page=? ORDER BY kind,record_id',(sha,int(page)))]

def verify_context(cat,context,sha,page,actor,rows):
    from .pdf_page_attestation import manifest
    actual=manifest(rows)
    row=context.execute("""SELECT source_rows_sha,contract_reference,price_stage,signature_sha
        FROM page_context_attestations WHERE source_sha=? AND page=? AND reviewer_id=?""",
        (sha,int(page),actor)).fetchone()
    if row is None or row[0]!=actual:raise ValueError('A signed same-page contract context matching current machine rows is required')
    return row

def sign(*,actor,stage,sha,page,selected,reason,catalog_path=CATALOG,context_path=CONTEXT,review_path=REVIEWS):
    if stage not in STAGES:raise ValueError('Unknown review stage')
    if not actor or not actor.is_active or str(actor.username).startswith('system-') or not actor.has_perm(STAGES[stage]):
        raise ValueError('Named authorized reviewer role required')
    if not (16<=len(str(reason).strip())<=2000):raise ValueError('Explicit review reason (16–2000 chars) required')
    if len(selected)!=len(set(selected)) or not 1<=len(selected)<=100:
        raise ValueError('Select 1–100 unique source-row records')
    cat=sqlite3.connect('file:'+catalog_path.resolve().as_posix()+'?mode=ro',uri=True)
    cat.row_factory=sqlite3.Row
    ctx=sqlite3.connect('file:'+context_path.resolve().as_posix()+'?mode=ro',uri=True) if context_path.exists() else None
    try:
        if ctx is None:raise ValueError('Missing human page-context evidence')
        rows=page_rows(cat,sha,page)
        if not rows or len({r['source_id'] for r in rows})!=1:
            raise ValueError('Missing or ambiguous PDF page')
        allowed={(r['kind'],r['record_id']):r for r in rows}
        record_keys=set(selected)
        if not record_keys<=set(allowed):raise ValueError('Selection is not on this source page')
        source_link=cat.execute('SELECT whole_pdf_evidence_id FROM verified_source_registry_links WHERE source_sha256=?',(sha,)).fetchone()
        if not source_link:raise ValueError('No controlled Registry PDF evidence')
        preflight={(r['kind'],r['record_id']):(r['machine_field_hash'],r['preflight_status'])
                for r in cat.execute('SELECT kind,record_id,machine_field_hash,preflight_status FROM pdf_price_publication_preflight WHERE source_sha256=? AND page=?',(sha,int(page)))}
        for key in record_keys:
            if key not in preflight or preflight[key][1]!='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT':
                raise ValueError('Only machine preflight candidate records can be accepted')
            if rows_digest_field(allowed[key])!=preflight[key][0]:
                raise ValueError('Row fields changed after preflight snapshot')
        # The first reviewer must have signed this exact page and its full row manifest.
        # Both signers independently attest the same current PDF-page manifest.
        # A second signer must not merely inherit the first person's page/context claim.
        signer_context=verify_context(cat,ctx,sha,page,int(actor.pk),rows)
        first_context=signer_context if stage=='first' else None
        # Second reviewer must not inherit a presumed identical price from a different source.
        recheck=cat.execute("SELECT status FROM source_hash_rechecks WHERE source_sha256=?",(sha,)).fetchone()
        if not recheck or recheck[0]!='SHA256_RECHECK_MATCH':
            raise ValueError('Controlled-source SHA evidence missing')
    finally:
        cat.close()
        if ctx:ctx.close()
    review_path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(review_path,timeout=20)
    try:
        db.executescript(DDL);db.execute('BEGIN IMMEDIATE')
        if stage=='second':
            firsts={}
            for kind,id_ in selected:
                got=db.execute('''SELECT reviewer_id,record_sha,first_attestation_sha,stage_price_category,
                    contract_reference,source_doc_evidence_id FROM signatures
                    WHERE kind=? AND record_id=? AND stage='first' ''',(kind,id_)).fetchone()
                if not got:raise ValueError('First independent source reviewer decision is missing')
                if int(got[0])==int(actor.pk):raise ValueError('Second reviewer must be a different person')
                if got[1]!=preflight[(kind,id_)][0] or got[5]!=source_link[0]:
                    raise ValueError('Frozen first review or source evidence differs')
                if got[3]!=signer_context[2] or got[4]!=signer_context[1]:
                    raise ValueError('Independent second-page contract scope and price stage differ')
                firsts[(kind,id_)]=got
        new=0
        for kind,id_ in selected:
            machine=allowed[(kind,id_)]
            if stage=='first':
                contract_ref=first_context[1];price_stage=first_context[2];ctx_sha=first_context[3]
            else:
                previous=firsts[(kind,id_)]
                contract_ref=previous[4];price_stage=previous[3];ctx_sha=previous[2]
            frozen=(kind,id_,stage,sha,int(page),machine['source_id'],int(actor.pk),
                   preflight[(kind,id_)][0],ctx_sha,price_stage,contract_ref,source_link[0],
                   datetime.now(timezone.utc).isoformat(),str(reason).strip(),
                   'ACCEPT_REVIEWED_PDF_ROW_NOT_FORMAL_PUBLICATION')
            old=db.execute('SELECT reviewer_id,record_sha,first_attestation_sha,stage_price_category,contract_reference,source_doc_evidence_id FROM signatures WHERE kind=? AND record_id=? AND stage=?',(kind,id_,stage)).fetchone()
            if old:
                if old!=(int(actor.pk),frozen[7],ctx_sha,price_stage,contract_ref,source_link[0]):
                    raise ValueError('Existing signed decision is immutable')
                continue
            db.execute('INSERT INTO signatures VALUES('+','.join('?' for _ in frozen)+')',frozen)
            new+=1
        db.commit()
        return {'stage':stage,'new_signatures':new,'selected':len(selected),'formal_prices_published':0}
    except Exception:
        db.rollback();raise
    finally:db.close()

def page_status(sha,page,db_path=REVIEWS):
    if not db_path.exists():return {}
    c=sqlite3.connect('file:'+db_path.resolve().as_posix()+'?mode=ro',uri=True)
    try:
        return {(r[0],r[1]):r[2] for r in c.execute('SELECT kind,record_id,group_concat(stage) FROM signatures WHERE source_sha=? AND page=? GROUP BY kind,record_id',(sha,int(page)))}
    finally:c.close()
