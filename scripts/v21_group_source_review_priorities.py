"""Non-destructive page-level review triage using frozen V17/V20 machine evidence."""
import csv,json,collections
from pathlib import Path
from datetime import datetime,timezone
BASE=Path(__file__).resolve().parents[1]/'data/pdf-corpus-full-completion-01/machine-all-14265-bulk-20261017/v16-full-source-acceptance'
OUT=BASE/'v21-page-level-review-triage'
def load(relative):
 with (BASE/relative).open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def main():
 ordinary=load('v20-ordinary-row-exception-audit/V20-837-ORDINARY-PRICE-EXCEPTION-QUEUE.csv')
 images={r['draft_id']:r for r in load('v20-ordinary-source-image-packets/V20-837-ORIGINAL-ROW-IMAGE-EVIDENCE.csv')}
 semantic=load('v16-row-candidate-triage/V17-UNRESOLVED-ROW-GEOMETRY-AND-SEMANTICS.csv')
 special=load('v20-special-price-structure-gates/V20-4532-SPECIAL-PRICE-TYPED-QUEUE.csv')
 assert len(ordinary)==len(images)==837 and len(semantic)==1625 and len(special)==4532
 pages={}
 def group(r):
  key=(r['source_sha256'],int(r['page']))
  if key not in pages:pages[key]=dict(source_sha256=key[0],source_id=r['source_id'],page=key[1],ordinary_exceptions=0,ordinary_evidence_images=0,weak_semantic_candidates=0,numeric_conflicts=0,multiple_price_column_candidates=0,strong_semantic_candidates=0,comparative_price_rows=0,other_special_price_rows=0,identifiers=[])
  return pages[key]
 critical={'OCR_ARITHMETIC_CONFLICT','NATIVE_AMOUNT_MISMATCH_REQUIRES_SOURCE_IMAGE','OCR_NUMERIC_COLUMN_AMBIGUOUS'}
 for r in ordinary:
  x=group(r);x['ordinary_exceptions']+=1
  image=images[r['draft_id']]
  if image['status']=='DONE' and image['row_image'] and Path(image['row_image']).is_file():x['ordinary_evidence_images']+=1
  if r['classification'] in critical:x['numeric_conflicts']+=1
  x['identifiers'].append('D:'+r['draft_id'])
 for r in semantic:
  x=group(r)
  weak=not (r['context_bind_status']=='NAME_AND_UNIT_OCR_GEOMETRICALLY_LINKED' and r['name_hint_cross_evidence']=='NAME_HINT_INDEPENDENTLY_CONSISTENT' and r['independent_gpu_numeric_status']=='DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT' and r['possible_multiple_price_columns']=='False')
  x['weak_semantic_candidates' if weak else 'strong_semantic_candidates']+=1
  if r['independent_gpu_numeric_status']!='DOUBLE_OCR_NUMERIC_TRIPLE_CONSISTENT':x['numeric_conflicts']+=1
  if r['possible_multiple_price_columns']=='True':x['multiple_price_column_candidates']+=1
  x['identifiers'].append('C:'+r['candidate_id'])
 for r in special:
  x=group(r)
  x['comparative_price_rows' if r['family']=='COMPARATIVE_OR_VENDOR' else 'other_special_price_rows']+=1
  x['identifiers'].append('S:'+r['draft_id'])
 priority={'P0_NUMERIC_DISAGREEMENT':0,'P1_PRICE_COLUMN_SCOPE':1,'P2_FIELD_COMPLETENESS':2,'P3_SPECIAL_PRICE_SCOPING':3,'P4_STRONG_MACHINE_PROPOSALS':4}
 for x in pages.values():
  x['priority']=('P0_NUMERIC_DISAGREEMENT' if x['numeric_conflicts'] else 'P1_PRICE_COLUMN_SCOPE' if x['multiple_price_column_candidates'] or x['comparative_price_rows'] else 'P2_FIELD_COMPLETENESS' if x['weak_semantic_candidates'] or x['ordinary_exceptions'] else 'P3_SPECIAL_PRICE_SCOPING' if x['other_special_price_rows'] else 'P4_STRONG_MACHINE_PROPOSALS')
  x['source_truth_verified']=False;x['safe_for_publication']=False;x['item_count']=len(x['identifiers']);x['candidate_identifiers']=';'.join(x.pop('identifiers'))
 ordered=sorted(pages.values(),key=lambda x:(priority[x['priority']],-x['numeric_conflicts'],-x['item_count'],x['source_id'],x['page']))
 OUT.mkdir(parents=True,exist_ok=True)
 with (OUT/'V21-PAGE-PRIORITIZED-REVIEW-QUEUE.csv').open('w',encoding='utf-8-sig',newline='') as f:
  writer=csv.DictWriter(f,fieldnames=list(ordered[0]));writer.writeheader();writer.writerows(ordered)
 assert sum(x['ordinary_exceptions'] for x in ordered)==837
 assert sum(x['weak_semantic_candidates']+x['strong_semantic_candidates'] for x in ordered)==1625
 assert sum(x['comparative_price_rows']+x['other_special_price_rows'] for x in ordered)==4532
 counts=collections.Counter(x['priority'] for x in ordered)
 summary={'utc':datetime.now(timezone.utc).isoformat(),'source_rows_grouped':6994,'unique_review_pages':len(ordered),'priority_page_counts':dict(counts),'ordinary_row_images_existing':sum(x['ordinary_evidence_images'] for x in ordered),'ordinary_rows':837,'semantic_candidates':1625,'special_structure_rows':4532,'source_truth_approved':0,'formal_price_publications':0,'caution':'Shared pages merged for review convenience, not cross-source deduplication or approval.'}
 (OUT/'V21-PAGE-PRIORITY-SUMMARY.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8')
 print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
