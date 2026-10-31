"""Join V21 semantic exceptions with V22 independent source-page recall, read-only inputs."""
import csv,collections,json
from pathlib import Path
from datetime import datetime,timezone
V=Path(__file__).resolve().parents[1]/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=V/'v23-integrated-review';OUT.mkdir(exist_ok=True)
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def main():
 a=read(V/'v21-page-level-review-triage/V21-PAGE-PRIORITIZED-REVIEW-QUEUE.csv')
 b=read(V/'v22-page-recall-evidence/V22-14265-PAGE-PRICE-RECALL-RISK.csv')
 index={(x['source_sha256'],int(x['page'])):x for x in a}
 assert len(index)==1001 and len(b)==14265
 result=[];counts=collections.Counter()
 for x in b:
  key=(x['source_sha256'],int(x['page']));v=index.get(key)
  mismatch=int(x['numeric_candidate_count_unmatched_to_machine_or_V9'])
  if mismatch:stage='A_NEW_ROW_RECALL_GAP'
  elif v and int(v['numeric_conflicts']):stage='B_FIELD_NUMERIC_CONFLICT'
  elif v and (int(v['multiple_price_column_candidates']) or int(v['comparative_price_rows'])):stage='C_PRICE_COLUMN_OR_VENDOR_SCOPE'
  elif v and (int(v['weak_semantic_candidates']) or int(v['ordinary_exceptions'])):stage='D_INCOMPLETE_NAME_UNIT_OR_AMOUNT'
  elif x['priority'].startswith('P1'):stage='E_RECALL_UNPROVEN_WITH_MACHINE_ROWS'
  elif v:stage='F_OTHER_REVIEW_EVIDENCE'
  else:stage='G_RECALL_UNPROVEN_NO_DETECTED_TRIPLE'
  counts[stage]+=1
  z=dict(source_sha256=x['source_sha256'],source_id=x['source_id'],page=x['page'],action=stage,
    v22_recall_class=x['priority'],original_machine_rows=x['original_machine_row_count'],
    unmatched_numeric_triples=mismatch,v21_review_items=int(v['item_count']) if v else 0,
    v21_numeric_conflicts=int(v['numeric_conflicts']) if v else 0,
    v21_multiple_price_columns=int(v['multiple_price_column_candidates']) if v else 0,
    v21_comparative_price_rows=int(v['comparative_price_rows']) if v else 0,
    v21_weak_semantic_candidates=int(v['weak_semantic_candidates']) if v else 0,
    v21_ordinary_evidence_images=int(v['ordinary_evidence_images']) if v else 0,
    source_page_evidence_gzip=x['evidence_gzip'],candidate_identifiers=v['candidate_identifiers'] if v else '',
    page_price_row_recall_verified=False,source_contract_price_scope_verified=False,eligible_for_official_publication=False)
  result.append(z)
 result.sort(key=lambda x:(x['action'],-x['unmatched_numeric_triples'],-x['v21_review_items'],x['source_id'],int(x['page'])))
 def dump(path,records):
  with path.open('w',encoding='utf-8-sig',newline='') as f:
   writer=csv.DictWriter(f,fieldnames=list(result[0]));writer.writeheader();writer.writerows(records)
 dump(OUT/'V23-14265-INTEGRATED-PAGE-REVIEW.csv',result)
 focused=[r for r in result if r['action'][0] in 'ABCD']
 dump(OUT/'V23-FOCUSED-ORIGINAL-IMAGE-QUEUE.csv',focused)
 assert len({(z['source_sha256'],z['page']) for z in result})==14265
 assert sum(int(z['unmatched_numeric_triples']) for z in result)==2104
 report=dict(utc=datetime.now(timezone.utc).isoformat(),full_page_inventory=len(result),focused_original_image_pages=len(focused),action_counts=dict(counts),unmatched_numeric_triples=2104,all_page_source_truth_verified=0,formal_price_publications=0,official_registry_mutated=False,warning='Only automated source-page triage; not source truth confirmation or proof of complete row recall.')
 (OUT/'V23-INTEGRATED-SUMMARY.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(report,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
