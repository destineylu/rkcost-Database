"""Read-only real-corpus local-model benchmark; no source import or approval."""
import os,json,time
from pathlib import Path
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench')
os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from django.contrib.auth import get_user_model
from backend.analysis import model_runtime,services,semantic
from backend.core.validation import canonical_digest
root=Path(__file__).resolve().parents[2];out=root/'runtime/registry/full-compliance'
actor=get_user_model().objects.get(username='RK')
intent,meta=model_runtime.understand('查询融科中心近两年类似办公区域吊顶工程的历史单价，要求包含材料、人工，比较不同合同的价格。')
(out/'local-inference-smoke.json').write_text(json.dumps({'intent':intent,'meta':meta},ensure_ascii=False,indent=2),encoding='utf-8')
print('local inference completed',meta['elapsed_seconds'],flush=True)
start=time.monotonic();rows=services.pool(actor,{},allowed_pdf=[])
print('scoped corpus',len(rows),'read seconds',round(time.monotonic()-start,3),flush=True)
texts=[(r['item']+' '+r['spec']+' '+r['project']+' '+r['stage'])[:500] for r in rows]
scores=semantic.scores(actor,texts,'办公区域吊顶')
print('semantic cache completed',round(time.monotonic()-start,3),flush=True)
result,search=services.find(actor,'吊顶',{},[],rows=rows)
(out/'real-search-smoke.json').write_text(json.dumps({'corpus_count':len(rows),'search':search,
    'rows':[services.source_pointer(r) for r in result],'elapsed_seconds':round(time.monotonic()-start,3)},ensure_ascii=False,indent=2),encoding='utf-8')
print('real search completed',len(result),round(time.monotonic()-start,3),flush=True)
