"""V30 full-machine auto triage with independent source PDF native-text evidence.

Does NOT approve any rows. Detects page recall risks, machine field-column
binding issues, independent OCR conflicts and direct PDF-text number presence.
Read-only on original PDF, V17/V18/V22/V23 and machine observation tables.
Adds separated risk/evidence/pre-review queue tables to the machine catalogue.
"""
from __future__ import annotations
import collections
import csv
import hashlib
import json
import os
import re
import sqlite3
import unicodedata
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation
from pathlib import Path
import pymupdf

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
CAT=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
GROUP='pdf_contract_group_candidates'
HEADER=['kind','record_id','source_sha256','source_id','page','item_name','unit','quantity','unit_price','amount']
V23={'A_NEW_ROW_RECALL_GAP':'PAGE_RECALL_GAP',
     'B_FIELD_NUMERIC_CONFLICT':'PAGE_NUMERIC_CONFLICT',
     'C_PRICE_COLUMN_OR_VENDOR_SCOPE':'PAGE_MULTI_PRICE_SCOPE',
     'D_INCOMPLETE_NAME_UNIT_OR_AMOUNT':'PAGE_FIELD_INCOMPLETE',
     'E_RECALL_UNPROVEN_WITH_MACHINE_ROWS':'PAGE_RECALL_UNPROVEN',
     'G_RECALL_UNPROVEN_NO_DETECTED_TRIPLE':'PAGE_RECALL_UNPROVEN_NO_TRIPLE'}
CRITICAL={'PAGE_RECALL_GAP','PAGE_NUMERIC_CONFLICT','PAGE_MULTI_PRICE_SCOPE'}
MACHINE_OK='MACHINE_FIELDS_COMPLETE_SOURCE_TRUTH_PENDING'
NUMERIC_RE=re.compile(r'(?<![0-9.,-])-?(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:\\.\\d+)?(?![0-9.,])')

def read_rows(relative,keys):
    out={}
    with (BASE/relative).open(encoding='utf-8-sig',newline='') as f:
        for row in csv.DictReader(f):
            key=tuple(row[k] for k in keys)
            if key in out:raise RuntimeError('Ambiguous existing audit duplicate: '+str(key))
            out[key]=row
    return out

def number(s):
    try:
        d=Decimal(str(s).replace(',','').replace('￥','').strip())
        return d if d.is_finite() else None
    except (ValueError,InvalidOperation,TypeError):return None

def native_bbox_check(doc,entry):
    try:
        raw=json.loads(entry['evidence_json'])
        method=raw.get('method','')
        if not method.startswith('PYMUPDF_'):return 'NOT_NATIVE_PDF_TEXT',0
        bounds=raw.get('row_bbox')
        if not isinstance(bounds,list) or len(bounds)!=4:return 'MISSING_PDF_COORDINATE_BBOX',0
        page=doc[int(entry['page'])-1]
        rect=pymupdf.Rect(bounds)
        if rect.is_empty or rect.is_infinite or not rect.intersects(page.rect):
            return 'INVALID_PDF_COORDINATE_BBOX',0
        text=page.get_text('text',clip=rect)
        if not text.strip():return 'EMPTY_OR_UNREADABLE_NATIVE_TEXT',0
        found=set()
        for match in NUMERIC_RE.finditer(unicodedata.normalize('NFKC',text)):
            v=number(match.group())
            if v is not None:found.add(v)
        values=[number(entry[k]) for k in ('quantity','unit_price','amount')]
        matched=sum(v in found for v in values)
        return ('NATIVE_ORIGINAL_ROW_NUMBERS_PRESENT' if matched==3
                else 'NATIVE_ORIGINAL_ROW_PARTIAL_NUMBERS'),matched
    except (ValueError,TypeError,IndexError,KeyError,pymupdf.FileDataError):
        return 'NATIVE_PDF_ROW_EXTRACTION_EXCEPTION',0

def main():
    v18=read_rows('v18-original-machine-row-gate/V18-9976-MACHINE-ROW-QUALITY-REGISTER.csv',['draft_id'])
    v23=read_rows('v23-integrated-review/V23-14265-INTEGRATED-PAGE-REVIEW.csv',['source_sha256','page'])
    v22=read_rows('v22-page-recall-evidence/V22-14265-PAGE-PRICE-RECALL-RISK.csv',['source_sha256','page'])
    catalog=sqlite3.connect(CAT);catalog.row_factory=sqlite3.Row
    v17=sqlite3.connect('file:'+(BASE/'v17-original-row-evidence/v17-row-evidence.sqlite3').resolve().as_posix()+'?mode=ro',uri=True)
    v17.row_factory=sqlite3.Row
    supplemental={r['candidate_id']:dict(r) for r in v17.execute('SELECT candidate_id,source_sha,page_status,box_status,ocr_status,arithmetic_status,classification,match_category FROM row_evidence')}
    assert len(v18)==9976 and len(supplemental)==2104
    groups={r['source_sha256']:r['group_key'] for r in catalog.execute('SELECT source_sha256,group_key FROM pdf_contract_group_candidates')}
    paths={r['source_sha256']:r['source_file'] for r in catalog.execute('SELECT source_sha256,source_file FROM record_quality')}
    preflight={(r['kind'],r['record_id']):dict(r) for r in catalog.execute('SELECT * FROM pdf_price_publication_preflight')}
    assert len(preflight)==11601 and len(groups)==504
    numeric_repair={r[0] for r in catalog.execute('SELECT draft_id FROM proposed_numeric_repairs')}
    field_repair={r[0] for r in catalog.execute('SELECT candidate_id FROM proposed_field_repairs')}
    records=[('draft',dict(x)) for x in catalog.execute('SELECT * FROM observations ORDER BY source_sha256,page,draft_id')]
    records.extend(('supplement',dict(x)) for x in catalog.execute('SELECT * FROM supplemental_candidates ORDER BY source_sha256,page,candidate_id'))
    records.sort(key=lambda z:(z[1]['source_sha256'],int(z[1]['page']),z[0],z[1].get('draft_id') or z[1].get('candidate_id')))
    catalog.executescript("""CREATE TABLE IF NOT EXISTS v30_automated_row_risk(
      kind TEXT NOT NULL,record_id TEXT NOT NULL,source_sha256 TEXT NOT NULL,
      source_id TEXT NOT NULL,page INTEGER NOT NULL,group_key TEXT NOT NULL,
      frozen_machine_field_hash TEXT NOT NULL,source_check_state TEXT NOT NULL,
      source_matched_numeric_count INTEGER NOT NULL CHECK(source_matched_numeric_count BETWEEN 0 AND 3),
      page_recall_action TEXT NOT NULL,prior_machine_quality TEXT NOT NULL,
      disposition TEXT NOT NULL,flags_json TEXT NOT NULL,
      evidence_basis TEXT NOT NULL,formal_price_approved INTEGER NOT NULL CHECK(formal_price_approved=0),
      PRIMARY KEY(kind,record_id));
    CREATE INDEX IF NOT EXISTS idx_v30_group_disposition ON v30_automated_row_risk(group_key,disposition,source_sha256,page);
    CREATE INDEX IF NOT EXISTS idx_v30_source_page ON v30_automated_row_risk(source_sha256,page);
    CREATE TABLE IF NOT EXISTS v30_page_review_packets(
      source_sha256 TEXT NOT NULL,page INTEGER NOT NULL,source_id TEXT NOT NULL,
      group_key TEXT NOT NULL,candidate_rows INTEGER NOT NULL,first_machine_pass INTEGER NOT NULL,
      exceptions INTEGER NOT NULL,native_number_supported INTEGER NOT NULL,
      page_recall_action TEXT NOT NULL,p0_p1_source_recall INTEGER NOT NULL,
      priority INTEGER NOT NULL, review_state TEXT NOT NULL
         CHECK(review_state='AUTOMATED_TRIAGE_NOT_HUMAN_APPROVED'),
      PRIMARY KEY(source_sha256,page));
    CREATE INDEX IF NOT EXISTS idx_v30_review_priority ON v30_page_review_packets(priority DESC,group_key);
    """)
    added=0;statuses=collections.Counter();flag_counts=collections.Counter();source_counts=collections.Counter()
    page_data=collections.defaultdict(lambda:dict(rows=0,first_pass=0,exceptions=0,native_supported=0,priority=0))
    document=None;open_sha=None
    try:
        catalog.execute('BEGIN IMMEDIATE')
        for kind,record in records:
            rid=record['draft_id'] if kind=='draft' else record['candidate_id']
            sha=record['source_sha256']
            pre=preflight[(kind,rid)]
            if sha!=open_sha:
                if document:document.close()
                # Native PDF text is extracted from the real file, never from OCR output.
                document=pymupdf.open(paths[sha]);open_sha=sha
                if len(document)<1:raise RuntimeError('Empty source PDF '+sha)
            pg=int(record['page'])
            if pg<1 or pg>len(document):raise RuntimeError('Invalid source page reference')
            pagekey=(sha,str(pg))
            page_v23=v23.get(pagekey,{})
            page_v22=v22.get(pagekey,{})
            action=page_v23.get('action','NO_CURRENT_RECALL_AUDIT')
            page_risk=V23.get(action,'UNCLASSIFIED_PAGE_RISK')
            flags=set()
            if pre['preflight_status']!='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT':
                flags.add('FAILED_INITIAL_MACHINE_ARITHMETIC_OR_ROLE_PREFLIGHT')
                flags.update(json.loads(pre['blocking_reasons_json']))
            if action=='NO_CURRENT_RECALL_AUDIT':flags.add('PAGE_RECALL_AUDIT_MISSING')
            elif page_risk!='PAGE_RECALL_UNPROVEN_NO_TRIPLE':flags.add(page_risk)
            if page_v22.get('risk_tier') in ('P0','P1'):flags.add('PAGE_RECALL_P0_OR_P1')
            numeric_count=0
            if kind=='draft':
                q=v18[(rid,)];quality=q['machine_status']
                for item in q['blocking_flags'].split(';'):
                    if item:flags.add(item)
                state,numeric_count=native_bbox_check(document,record)
                if state!='NATIVE_ORIGINAL_ROW_NUMBERS_PRESENT':
                    flags.add(state)
                if rid in numeric_repair:flags.add('GPU_NUMERIC_REPAIR_PROPOSAL_UNRESOLVED')
            else:
                q=supplemental[rid];quality=q['classification']
                state='INDEPENDENT_OCR_RASTER_NUMERIC_EVIDENCE_ONLY'
                if q['page_status']!='HASH_MATCH' or q['box_status']!='VALID':
                    flags.add('SOURCE_PAGE_RASTER_EVIDENCE_NOT_VALID')
                if q['ocr_status']!='OCR_NUMERICS_AGREE':flags.add('INDEPENDENT_OCR_NUMERIC_CONFLICT')
                if q['arithmetic_status']!='PASS':flags.add('SUPPLEMENT_NUMERIC_RECHECK')
                if rid in field_repair:flags.add('MACHINE_NAME_UNIT_REPAIR_PROPOSAL_UNRESOLVED')
                if q['classification']!='DIGITAL_NUMERIC_EVIDENCE_READY_ROW_SEMANTICS_PENDING':
                    flags.add('SUPPLEMENT_NOT_STANDARD_PRICE_LINE')
                if q['match_category']!='NO_EXISTING_ROW_MATCH_POSSIBLE_NEW_LINE':
                    flags.add('SIMILAR_OR_DIFFERENT_PRICE_COLUMN_ROW_MATCH')
                flags.add('SOURCE_ROW_SEMANTICS_UNVERIFIED')
            if quality!=MACHINE_OK and kind=='draft':
                flags.add('LEGACY_FIELD_COLUMN_QUALITY_NOT_COMPLETE')
            if action in ('A_NEW_ROW_RECALL_GAP','C_PRICE_COLUMN_OR_VENDOR_SCOPE','B_FIELD_NUMERIC_CONFLICT'):
                disposition='SOURCE_PAGE_RECALL_OR_PRICE_ROLE_EXCEPTION'
            elif quality!=MACHINE_OK and kind=='draft':
                disposition='FIELD_COLUMN_BINDING_RECHECK'
            elif 'INDEPENDENT_OCR_NUMERIC_CONFLICT' in flags or 'SUPPLEMENT_NUMERIC_RECHECK' in flags:
                disposition='NUMERIC_CONFLICT_NEEDS_SOURCE'
            elif kind=='supplement':
                disposition='INDEPENDENT_OCR_SEMANTIC_CHECK_REQUIRED'
            elif state=='NATIVE_ORIGINAL_ROW_NUMBERS_PRESENT' and pre['preflight_status']=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT':
                disposition='NATIVE_TEXT_CORROBORATED_CONTEXT_STILL_UNPROVEN'
            else:disposition='SOURCE_IMAGE_OR_FIELDS_NOT_CORROBORATED'
            flaglist=sorted(flags)
            evidence_basis='PDF native text cropped to source row coordinates' if kind=='draft' and state.startswith('NATIVE_') else 'Machine evidence and earlier independent OCR/row QA; not business verification'
            data=(kind,rid,sha,record['source_id'],pg,groups[sha],pre['machine_field_hash'],
                  state,numeric_count,action,quality,disposition,json.dumps(flaglist,ensure_ascii=False),
                  evidence_basis,0)
            old=catalog.execute('SELECT * FROM v30_automated_row_risk WHERE kind=? AND record_id=?',(kind,rid)).fetchone()
            if old:
                if tuple(old)!=data:raise RuntimeError('Frozen V30 evidence changed, refuse silent rewrite: '+rid)
            else:
                catalog.execute('INSERT INTO v30_automated_row_risk VALUES('+','.join('?' for _ in data)+')',data);added+=1
            statuses[disposition]+=1
            flag_counts.update(flaglist)
            source_counts[state]+=1
            p=page_data[(sha,pg,record['source_id'],groups[sha],action,page_v22.get('risk_tier','UNKNOWN'))]
            p['rows']+=1
            p['first_pass']+=int(pre['preflight_status']=='MACHINE_PREFLIGHT_SOURCE_REVIEW_NEXT')
            p['exceptions']+=int(disposition!='NATIVE_TEXT_CORROBORATED_CONTEXT_STILL_UNPROVEN')
            p['native_supported']+=int(state=='NATIVE_ORIGINAL_ROW_NUMBERS_PRESENT')
        if document:document.close();document=None
        for (sha,page,src,group,action,risk),value in page_data.items():
            score=1000*int(action=='A_NEW_ROW_RECALL_GAP')+900*int(action=='B_FIELD_NUMERIC_CONFLICT')+800*int(action=='C_PRICE_COLUMN_OR_VENDOR_SCOPE')
            score+=600*int(risk in ('P0','P1'))+min(value['exceptions']*10,400)+min(value['rows'],50)
            row=(sha,page,src,group,value['rows'],value['first_pass'],value['exceptions'],value['native_supported'],action,int(risk in ('P0','P1')),score,'AUTOMATED_TRIAGE_NOT_HUMAN_APPROVED')
            old=catalog.execute('SELECT * FROM v30_page_review_packets WHERE source_sha256=? AND page=?',(sha,page)).fetchone()
            if old:
                if tuple(old)!=row:raise RuntimeError('Frozen page-review packet changed')
            else:catalog.execute('INSERT INTO v30_page_review_packets VALUES('+','.join('?' for _ in row)+')',row)
        catalog.commit()
    except:
        catalog.rollback()
        raise
    finally:
        if document:document.close()
        v17.close()
    assert catalog.execute('SELECT count(*) FROM v30_automated_row_risk').fetchone()[0]==11601
    assert catalog.execute('SELECT count(*) FROM v30_automated_row_risk WHERE formal_price_approved!=0').fetchone()[0]==0
    assert catalog.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    report={'utc':datetime.now(timezone.utc).isoformat(),
       'rows_total':11601,'rows_added_this_run':added,
       'page_review_packets':len(page_data),
       'source_documents':len({r[1]['source_sha256'] for r in records}),
       'disposition_counts':dict(statuses),
       'native_source_text_status_counts':dict(source_counts),
       'risk_reason_counts':dict(flag_counts),
       'machine_preflight_not_equivalent_to_original_truth':True,
       'official_prices_published':0,
       'caution':'Source tokens in a native PDF rectangle do not establish right column meaning, contract applicability, completeness or formal price approval.'}
    (CAT.parent/'V30-ROW-RISK-AND-PAGE-PACKETS.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({k:v if k!='risk_reason_counts' else dict(flag_counts.most_common(20)) for k,v in report.items()},ensure_ascii=False,indent=2))
    catalog.close()
if __name__=='__main__':
    raise SystemExit('V30 native-number matcher was superseded due to regex escaping. Run scripts/v31_revalidated_source_risk_triage.py instead.')
