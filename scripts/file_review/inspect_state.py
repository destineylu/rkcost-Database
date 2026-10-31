"""Read-only pilot inventory and preservation fingerprints."""
import os, sys, json, hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from backend.pricing.review_batch import progress
from backend.pricing.real_loop import source_proofs
from scripts.authority_service.state import capture
OUT=ROOT/'docs/file-human-review';OUT.mkdir(parents=True,exist_ok=True)
rk=get_user_model().objects.get(username='RK')
rows=[r for r in progress(rk)['rows'] if r['source_id']=='F2219']
print(json.dumps({'rows':[{'id':r['id'],'status':r['status'],'gaps':r['entry']['packet']['gaps'],'stage':r['entry']['packet']['stage']} for r in rows],
    'proofs':[{'id':str(p.id),'locator':p.locator,'text':p.raw_text,'file':p.occurrence.original_path} for p in source_proofs(rows[0]['entry'])]},ensure_ascii=False,indent=2))
target=OUT/'baseline.json'
if not target.exists():
    paths=['backend/pricing/real_loop.py','backend/pricing/review_batch.py','backend/core/models.py',
        'backend/workbench/real_review_views.py','runtime/registry/price-review-batch/manifest.json',
        'runtime/registry/price-review-batch/frozen-package.json']
    paths += [str(p.relative_to(ROOT)) for p in (ROOT/'backend/core/migrations').glob('*.py')]
    source=json.loads((ROOT/'docs/real-price-step-2/source-baseline.json').read_text(encoding='utf-8'))
    data={'registry':capture('registry'),'demo':capture('demo'),
        'protected':{p:hashlib.sha256((ROOT/p).read_bytes()).hexdigest() for p in paths},
        'originals':{s['original_path']:hashlib.sha256(Path(s['original_path']).read_bytes()).hexdigest() for s in source.values()},
        'controlled':{s['storage_key']:hashlib.sha256((ROOT/'runtime/registry/evidence'/s['storage_key']).read_bytes()).hexdigest() for s in source.values()}}
    target.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
