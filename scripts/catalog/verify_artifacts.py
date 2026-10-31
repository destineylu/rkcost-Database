"""Final delivery link, code fingerprint and acceptance consistency checks."""
import ast
import hashlib
import json
from pathlib import Path
import re
import sys
ROOT=Path(__file__).resolve().parents[2];sys.stdout.reconfigure(encoding='utf8')
docs=sorted((ROOT/'docs/catalog').glob('*.md'))+[ROOT/'docs/implementation'/name for name in [
    '2026-10-04-step-09-plan.md','2026-10-04-step-09-acceptance.md','2026-10-04-step-10-plan.md','progress.md']]
links=0
for path in docs:
    content=path.read_text(encoding='utf8')
    for match in re.finditer(r'\[[^\]]*\]\((?:<([^>]+)>|([^\)]+))\)',content):
        target=match.group(1) or match.group(2)
        if target.startswith(('http:','https:','#')):continue
        destination=Path(target)
        if not destination.is_absolute():destination=path.parent/destination
        assert destination.is_file(),(path,target)
        links+=1
read=lambda p:json.loads((ROOT/p).read_text(encoding='utf8'))
tests=read('docs/catalog/test-verification.json');data=read('docs/catalog/data-verification.json')
assert tests['tests_run']==116 and tests['failures']==tests['errors']==tests['skipped']==0
for path,digest in tests['artifact_sha256'].items():assert hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest,path
assert data['checks_passed']==500 and all(c['passed'] for c in data['checks'])
assert data['persistent_counts']=={'assets':27,'occurrences':27,'extraction_snapshots':53,'evidence':3283,
    'contracts':3,'catalog_changes':4,'document_link_revisions':108,'current_document_links':27,
    'confirmed_document_links':0,'source_grants':0,'price_revisions':0,'price_publications':0}
assert read('docs/catalog/model-regression.json')['checks_passed']==402
assert read('docs/catalog/contract-regression.json')['checks_passed']==160
pilot=read('docs/catalog/final-pilot-verification.json')
assert pilot['state_counts']=={'candidate':23,'conflicted':1,'unknown':3,'confirmed':0} and pilot['replay_added_facts']==0
sources=sorted((ROOT/'backend/catalog').glob('*.py'))+sorted((ROOT/'scripts/catalog').glob('*.py'))+[ROOT/'tests/catalog/test_catalog.py']
for path in sources:ast.parse(path.read_text(encoding='utf8'))
acceptance=(ROOT/'docs/implementation/2026-10-04-step-09-acceptance.md').read_text(encoding='utf8')
assert '116测试、500资料/历史检查、402模型回归、160契约/SQL检查通过' in acceptance
assert data['formal_matching_accuracy'] is None and not data['business_gate_G1_passed'] and not data['HTTP_verified'] and not data['PostgreSQL_executed']
result={'task':'T09','documents_verified':len(docs),'local_links_verified':links,'python_syntax_checked':len(sources),
    'current_tested_code_hashes_match':True,'accepted_report_totals_match':True,'approved_prices':0,
    'business_gate_G1_passed':False,'HTTP_verified':False,'PostgreSQL_executed':False,
    'artifact_sha256':{path.relative_to(ROOT).as_posix():hashlib.sha256(path.read_bytes()).hexdigest() for path in docs+sources}}
(ROOT/'docs/catalog/artifact-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='artifact_sha256'},ensure_ascii=False))
