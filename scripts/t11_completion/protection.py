"""Read-only T11 production fingerprints, no credentials or full source scan."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from scripts.authority_service.state import capture
from backend.quotation.models import QuoteDraft

OUT=ROOT/'docs/t11-completion'

def state():
    files=[*sorted((ROOT/'runtime/registry/price-candidates').glob('*.json')),
           *sorted((ROOT/'runtime/registry/price-review-batch').glob('*')),
           *sorted((ROOT/'runtime/registry/evidence').rglob('*'))]
    originals=json.loads((ROOT/'docs/file-human-review/baseline.json').read_text(encoding='utf-8'))['originals']
    files.extend(Path(p) for p in originals)
    value={'core':capture('registry'),'demo':capture('demo'),
           'quotes':list(QuoteDraft.objects.order_by('id').values()),
           'lines':{str(q.id):list(q.lines.order_by('created_at','id').values()) for q in QuoteDraft.objects.order_by('id')},
           'files':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file()}}
    return json.loads(json.dumps(value,ensure_ascii=False,default=str))

def main(phase):
    OUT.mkdir(parents=True,exist_ok=True);before=OUT/'production-before.json'
    if phase=='before':
        if before.exists():raise SystemExit('Baseline already frozen; do not overwrite.')
        value=state();before.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps({'phase':phase,'fingerprinted_files':len(value['files'])}))
    elif phase=='after':
        prior=json.loads(before.read_text(encoding='utf-8'));current=state()
        checks={k:prior[k]==current[k] for k in prior}
        (OUT/'production-after.json').write_text(json.dumps({'checks':checks,'fingerprinted_files':len(current['files']),'production_business_writes':0 if all(checks.values()) else 'requires investigation'},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(checks));assert all(checks.values()),'Production changed: investigate, never revert others.'
    else:raise SystemExit('Use before or after')

if __name__=='__main__':main(sys.argv[1])
