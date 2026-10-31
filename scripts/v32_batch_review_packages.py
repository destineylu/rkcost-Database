"""V32 pre-review contract-group packets, assembled from V31 physical PDF checks.

Entirely machine-rated. No risk bucket is granted approval. Both original row
evidence and page-level detection gaps remain visible. Idempotent.
"""
from collections import defaultdict,Counter
from datetime import datetime,timezone
from pathlib import Path
import sqlite3,json

ROOT=Path(__file__).resolve().parents[1]
DB=ROOT/'runtime/registry/machine-price-catalog/machine-price-catalog.sqlite3'
def main():
    con=sqlite3.connect(DB);con.row_factory=sqlite3.Row
    groups={r['group_key']:dict(r) for r in con.execute('''SELECT group_key,
        count(*) AS source_pdfs,max(exact_business_number) AS suggested_contract_code
        FROM pdf_contract_group_candidates GROUP BY group_key''')}
    rows={g:{} for g in groups}
    for r in con.execute('SELECT group_key,disposition,count(*) AS n FROM v31_automated_row_risk GROUP BY group_key,disposition'):
        rows[r['group_key']]['row_'+r['disposition']]=r['n']
    for r in con.execute('''SELECT group_key,count(*) AS pages,sum(candidate_rows) AS candidates,
            sum(first_machine_pass) AS preflight_pass,sum(exceptions) AS exceptions,
            sum(native_number_supported) AS native_verified_text_rows,
            sum(p0_p1_source_recall) AS urgent_page_count,
            sum(CASE WHEN page_recall_action IN ('A_NEW_ROW_RECALL_GAP',
                   'B_FIELD_NUMERIC_CONFLICT','C_PRICE_COLUMN_OR_VENDOR_SCOPE')
                    THEN 1 ELSE 0 END) AS major_page_anomaly_count,
            max(priority) AS peak_priority
            FROM v31_page_review_packets GROUP BY group_key'''):
        rows[r['group_key']].update(dict(r))
    con.executescript('''CREATE TABLE IF NOT EXISTS v32_machine_group_packages(
     group_key TEXT PRIMARY KEY,suggested_contract_code TEXT,source_pdfs INTEGER NOT NULL,
     pages INTEGER NOT NULL,machine_rows INTEGER NOT NULL,
     simple_arithmetic_preflight INTEGER NOT NULL,
     native_row_numeric_tokens_found INTEGER NOT NULL,
     price_role_or_page_recall_exceptions INTEGER NOT NULL,
     field_binding_rechecks INTEGER NOT NULL,
     independent_ocr_semantic_rows INTEGER NOT NULL,
     unknown_source_proof_rows INTEGER NOT NULL,
     urgent_pages INTEGER NOT NULL,major_gap_or_scope_pages INTEGER NOT NULL,
     queue_priority INTEGER NOT NULL,
     manual_approval_state TEXT NOT NULL
         CHECK(manual_approval_state='NO_HUMAN_APPROVAL_YET'));''')
    changed=0
    con.execute('BEGIN IMMEDIATE')
    for group,description in groups.items():
        data=rows[group]
        total=sum(v for k,v in data.items() if k.startswith('row_'))
        amount=data.get('candidates',0)
        if total!=amount:raise RuntimeError('Group row conservation failed')
        val=(group,description['suggested_contract_code'],description['source_pdfs'],data['pages'],
            total,data['preflight_pass'],data['native_verified_text_rows'],
            data.get('row_SOURCE_PAGE_RECALL_OR_PRICE_ROLE_EXCEPTION',0),
            data.get('row_FIELD_COLUMN_BINDING_RECHECK',0),
            data.get('row_INDEPENDENT_OCR_SEMANTIC_CHECK_REQUIRED',0),
            data.get('row_SOURCE_IMAGE_OR_FIELDS_NOT_CORROBORATED',0),
            data['urgent_page_count'],data['major_page_anomaly_count'],
            data['peak_priority']+5*data['major_page_anomaly_count'],
            'NO_HUMAN_APPROVAL_YET')
        previous=con.execute('SELECT * FROM v32_machine_group_packages WHERE group_key=?',(group,)).fetchone()
        if previous:
            if tuple(previous)!=val:raise RuntimeError('Existing machine review group changed, investigate')
        else:
            con.execute('INSERT INTO v32_machine_group_packages VALUES('+','.join('?' for _ in val)+')',val);changed+=1
    con.commit()
    count=con.execute('SELECT count(*) FROM v32_machine_group_packages').fetchone()[0]
    totals=con.execute('SELECT sum(source_pdfs),sum(pages),sum(machine_rows),sum(simple_arithmetic_preflight),sum(native_row_numeric_tokens_found) FROM v32_machine_group_packages').fetchone()
    assert count==339 and tuple(totals)==(504,1604,11601,5762,5041)
    assert con.execute('PRAGMA quick_check').fetchone()[0]=='ok'
    report={'utc':datetime.now(timezone.utc).isoformat(),'group_review_packets':count,
       'pdf_source_files':totals[0],'source_pages':totals[1],
       'machine_candidate_rows':totals[2],'initial_arithmetic_only_pass':totals[3],
       'native_original_row_text_three_numbers_seen':totals[4],
       'human_verified_or_approved_rows':0,
       'new_group_packets':changed,
       'grouped_automatically_not_approved':True}
    (DB.parent/'V32-CONTRACT-GROUP-BATCH-REVIEW-SUMMARY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps(report,ensure_ascii=False,indent=2))
    con.close()
if __name__=='__main__':main()
