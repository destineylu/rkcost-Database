"""Delivery links, current implementation fingerprints and acceptance totals."""
import ast
import hashlib
import json
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[2];sys.stdout.reconfigure(encoding='utf8')
docs=[ROOT/p for p in ['docs/implementation/2026-10-04-step-08-acceptance.md',
    'docs/implementation/2026-10-04-step-09-plan.md','docs/implementation/progress.md',
    'docs/ocr/README.md','docs/ocr/design.md','docs/ocr/open-questions.md','docs/ocr/source-index.md','eval/ocr-comparison.md']]
links=0
for p in docs:
    content=p.read_text(encoding='utf8')
    for match in re.finditer(r'\[[^\]]*\]\((?:<([^>]+)>|([^\)]+))\)',content):
        target=match.group(1) or match.group(2)
        if target.startswith(('http:','https:','#')):continue
        destination=Path(target)
        if not destination.is_absolute():destination=p.parent/destination
        assert destination.is_file(),(p,target)
        links+=1
    assert not re.search(r'(?<!\r)\r(?!\n)',content),p
def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))
tests=read('docs/ocr/test-verification.json');pilot=read('docs/ocr/pilot-verification.json');verification=read('docs/ocr/verification.json')
assert tests['tests_run']==70 and tests['failures']==tests['errors']==tests['skipped']==0
for p,digest in tests['artifact_sha256'].items():assert hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==digest,p
assert verification['checks_passed']==1542 and verification['fresh_pages_reproduced']==12
assert pilot['rows']==34 and pilot['ocr_images']==68 and pilot['row_price_agreement_count']==5 and pilot['column_price_agreement_count']==4
assert pilot['unknown_price_rows']==12 and pilot['formal_accuracy'] is None and pilot['price_publications']==0
assert read('docs/ocr/model-regression.json')['checks_passed']==402
assert read('docs/ocr/contract-regression.json')['checks_passed']==158
visual=read('docs/ocr/visual-inspection.json')
assert len(visual['pages'])==12 and not visual['business_approved'] and visual['gold_rows_added']==0
sources=sorted((ROOT/'scripts/ocr').glob('*.py'))+[ROOT/'backend/ingestion/ocr_adapter.py',ROOT/'tests/ocr/test_ocr.py']
for p in sources:ast.parse(p.read_text(encoding='utf8'))
result={'task':'T08','documents_verified':len(docs),'local_links_verified':links,'python_syntax_checked':len(sources),
    'current_tested_code_hashes_match':True,'accepted_report_totals_match':True,
    'formal_100_page_selection_complete':False,'formal_accuracy':None,'approved_prices':0,
    'artifact_sha256':{p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in docs+sources}}
(ROOT/'docs/ocr/artifact-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'},ensure_ascii=False))
