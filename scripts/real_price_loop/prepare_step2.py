"""Prepare two selected REAL samples, not a bulk importer or human confirmer."""
import json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT));os.environ['WORKBENCH_MODE']='registry'
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.contrib.auth import get_user_model
from backend.core.models import ContractVersion,Evidence
from backend.pricing.real_loop import prepare,STEP2_CANDIDATES
from backend.pricing.access import authorized_candidate
from backend.ingestion.parsers import REJECTED_VERSIONS
from scripts.authority_service.state import capture,legacy_unchanged

OUT=ROOT/'docs/real-price-step-2'
before=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
assert legacy_unchanged(before['registry'],capture('registry')),'Existing business state changed; recheck'
selection=json.loads((OUT/'selection.json').read_text(encoding='utf-8'))
selection={key:selection[key] for key in STEP2_CANDIDATES}
(OUT/'selection.json').write_text(json.dumps(selection,ensure_ascii=False,indent=2),encoding='utf-8')
User=get_user_model();reviewer=User.objects.get(username='RK',is_active=True)
actor=User.objects.get(username='system-t07-private-parser',is_active=True)
reports=[]
for key in STEP2_CANDIDATES:
    entry=authorized_candidate(reviewer,key)
    contract=ContractVersion.objects.get(pk=entry['packet']['association']['contract_id'])
    blocks=['B26','B30','B41','B54','B55','B56','B58'] if key=='F2218-BOQ-r9' else ['B24','B28','B35','B49','B50','B51','B53']
    proofs=list(Evidence.objects.filter(occurrence=contract.primary_evidence.occurrence,
        extraction_method='source_preserving_parser').exclude(extraction_version__in=REJECTED_VERSIONS))
    byblock={b:next(p for p in proofs if p.locator.get('block')=='word/document.xml#'+b) for b in blocks}
    headers=list(Evidence.objects.filter(occurrence=entry['proof'].occurrence,
        extraction_method='source_preserving_parser').exclude(extraction_version__in=REJECTED_VERSIONS))
    header=next(p for p in headers if p.locator=={'kind':'excel','worksheet':entry['proof'].locator['worksheet'],'cell_range':'A3:L3'})
    issues=['合同/清单归属、附件是否为执行版本及价格阶段仍需真人判断。',
        '单价税口径与供料方式、币种适用关系、业务日期尚未确认，不依据合同总价自动补造。',
        '候选合同为固定总价文本；附件数量与金额不等于实际完成工程量或结算单价批准。']
    if key=='F2218-BOQ-r9':
        issues+=['整合同同时含506恢复与513—518改造；本附件路径指向506，须核对本条范围，不能混用两个单元。',
            'D9说明水平投影计量及反梁立面综合考虑；可由人核对计量原文，实际计量及最终品牌仍待业务判断。']
    else:
        issues+=['D12原单元格无值，规格与工艺保持unknown，不从相邻行补造。',
            'G12原词元142.11000000000001与旧摘录142.11不同且超过10位小数；未有人工决议前保持needs_review，不自动舍入。']
    revision=prepare(actor=actor,reviewer=reviewer,candidate_id=key,
        proof_ids=[str(p.id) for p in byblock.values()]+[str(header.id)],
        scope_evidence_id=str(byblock['B30' if key=='F2218-BOQ-r9' else 'B24'].id),unresolved=issues)
    reports.append({'candidate':key,'revision_id':str(revision.id),'revision':revision.revision,
        'status':revision.snapshot['real_review']['status'],'prepared_by':actor.username,'assigned_to':reviewer.username,
        'created_at':revision.created_at.isoformat(),'origin':revision.snapshot['origin'],
        'review':revision.snapshot['real_review'],
        'url':'http://127.0.0.1:8765/price-candidates/'+key+'/human-review/'})
(OUT/'prepared.json').write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps([{'candidate':r['candidate'],'status':r['status'],'revision_id':r['revision_id']} for r in reports],ensure_ascii=False))
