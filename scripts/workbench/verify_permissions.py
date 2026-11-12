"""Run only the permission and selected business regressions; record reproducible results."""
import json
import subprocess
import sys
import time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'tmp'/'permissions-preview'/'verification'
OUT.mkdir(parents=True,exist_ok=True)
suites=[
 ('permissions',['tests.workbench.test_document_permissions','tests.workbench.test_document_business_scope']),
 ('assistant',['tests.workbench.test_assistant.AssistantTests.test_the_model_calls_tools_then_answers_with_checked_citations']),
 ('quotation',['tests.workbench.test_function_integration']),
 ('supplier-policy',['tests.workbench.test_supplier_policy']),
 ('contract-amounts',['tests.workbench.test_contract_amounts']),
 ('business',['tests.settlement.test_formal_business']),
]
results=[]
for label,tests in suites:
    selected=sys.argv[1:]
    if selected and label not in selected:
        continue
    started=time.monotonic()
    with (OUT/(label+'.log')).open('w',encoding='utf-8') as log:
        process=subprocess.run([sys.executable,'manage.py','test',*tests,'--settings=backend.settings_web_test','--noinput','--verbosity=2'],
            cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    results.append({'suite':label,'tests':tests,'exit_code':process.returncode,'seconds':round(time.monotonic()-started,2)})
    (OUT/'results.json').write_text(json.dumps(results,indent=2),encoding='utf-8')
(OUT/'complete.json').write_text(json.dumps({'passed':all(r['exit_code']==0 for r in results)}),encoding='utf-8')
