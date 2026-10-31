"""V22 read-only per-page machine row census gap prioritization, not authoritative recall."""
from __future__ import annotations
import sqlite3,csv,json,collections
from pathlib import Path
from datetime import datetime,timezone
ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017'
V=BASE/'v16-full-source-acceptance'
OUT=V/'v22-page-recall-evidence';OUT.mkdir(parents=True,exist_ok=True)
def main():
 db=sqlite3.connect(f'file:{(V/"v16-all-1349-source-ledger.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 machine=sqlite3.connect(f'file:{(BASE/"machine-drafts.sqlite3").resolve().as_posix()}?mode=ro',uri=True)
 listed=collections.Counter((r[0],int(r[1])) for r in machine.execute('SELECT source_sha256,page_number FROM machine_row_drafts'))
 machine.close()
 counts=collections.Counter();result=[]
 for row in db.execute("""SELECT p.page_key,p.source_sha,p.source_id,p.page,p.risk,p.ocr_status,
    p.original_drafts,p.independent_region_count,p.independent_recognized_count,
    p.independent_unmatched_count,p.machine_row_field_errors,p.machine_row_amount_flags,
    s.arithmetic_compatible_table_rows,s.unmatched_hypothetical_price_rows,
    s.status,s.evidence_json_gzip
  FROM pages p JOIN source_page_row_screen s ON s.page_key=p.page_key ORDER BY p.source_id,p.page"""):
  (key,sha,sid,page,risk,ocr_status,orig,regions,recognized,unmatched,field_errors,amount_flags,
    hypotheses,new,screen,proof)=row
  machine_rows=listed[(sha,int(page))]
  if int(new or 0)>0:stage='P0_UNMATCHED_NUMERIC_TRIPLES_FOCUSED_SOURCE_RECONCILIATION'
  elif screen=='SOURCE_PAGE_NUMERIC_TRIPLES_RECONCILED_MACHINE_ONLY':stage='P1_NUMERIC_TRIPLES_MATCHED_SOURCE_ROW_RECALL_UNPROVEN'
  elif machine_rows>0:stage='P1_MACHINE_PRICE_ROWS_WITHOUT_THREE_COLUMN_CENSUS'
  elif int(unmatched or 0)>0 or int(regions or 0)>0:stage='P2_TEXT_REGIONS_BUT_NO_THREE_COLUMN_PRICE_EVIDENCE'
  else:stage='P3_NO_THREE_COLUMN_PRICE_EVIDENCE_NOT_NONPRICE_PROOF'
  if int(new or 0)>0 and int(hypotheses or 0)<int(new or 0):raise RuntimeError('Unmatched row count exceeds hypotheses')
  result.append(dict(source_sha256=sha,source_id=sid,page=page,risk_tier=risk or '',
    first_ocr_status=ocr_status or '',v16_independent_text_regions=recognized or 0,
    v16_independent_unmatched_text_boxes=unmatched or 0,original_machine_row_count=machine_rows,
    independent_three_column_numeric_hypotheses=hypotheses or 0,
    numeric_candidate_count_unmatched_to_machine_or_V9=new or 0,
    source_numeric_screen_state=screen,priority=stage,
    evidence_gzip=proof,all_printed_price_rows_counted=False,
    is_nonprice_page_confirmed=False,source_business_price_truth_verified=False))
  counts[stage]+=1
 db.close()
 assert len(result)==14265,(len(result),counts)
 with (OUT/'V22-14265-PAGE-PRICE-RECALL-RISK.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(result[0]));w.writeheader();w.writerows(result)
 high=[x for x in result if x['priority'].startswith(('P0','P1'))]
 with (OUT/'V22-HIGH-PRIORITY-SOURCE-PAGES.csv').open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(result[0]));w.writeheader();w.writerows(high)
 report=dict(as_of=datetime.now(timezone.utc).isoformat(),pages=len(result),source_pdf_count=len({x['source_sha256'] for x in result}),
  stage_counts=dict(counts),prioritized_pages=len(high),unmatched_candidate_rows=sum(int(x['numeric_candidate_count_unmatched_to_machine_or_V9']) for x in result),
  fully_recalled_printed_price_pages=0,denominator_authoritatively_known=False,registry_mutated=False,
  warning='Absence of detected 3-column price numerics is NOT proof a page has no price details.')
 (OUT/'V22-PAGE-RECALL-SUMMARY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
