"""Read true local files into review-only staging; prices and ledgers untouched."""
import os,sys,json,argparse,difflib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
parser=argparse.ArgumentParser();parser.add_argument('--persist',action='store_true');parser.add_argument('--from-observations',action='store_true');args=parser.parse_args()
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from backend.core.models import NativeExcelSource
from backend.core.validation import canonical_digest
from backend.suppliers.candidate_extract import extract_packages,enrich_packages,VERSION
OUT=ROOT/'runtime/registry/business-phase';OUT.mkdir(exist_ok=True,parents=True)
sources=[{**s,'id':str(s['id'])} for s in NativeExcelSource.objects.values('id','original_root','relative_path','document_stage_candidate','project_group_candidate','building_hint')]
if args.from_observations:
    packages=[r['payload'] for r in json.loads((OUT/'真实资料候选台账.json').read_text(encoding='utf8')) if r['kind']=='contract']
    technical=json.loads((OUT/'原生Excel技术分类.json').read_text(encoding='utf8'));errors=json.loads((OUT/'候选提取问题.json').read_text(encoding='utf8'))
else:packages,technical,errors=extract_packages([ROOT/'融科/融科',ROOT/'融科/融科2025-2026合同成本'],sources,lambda n:print('Observed local files:',n,flush=True))
packages=enrich_packages(packages)
names={}
for package in packages:
    for observation in package['supplier_names']:
        value=observation['value'];item=names.setdefault(value,{'name':value,'observations':[],'sources':[],'rule_version':VERSION,'technical_only':True})
        item['observations'].append(observation)
        if observation['source_path'] not in {s['path'] for s in item['sources']}:item['sources'].append(next(s for s in package['sources'] if s['path']==observation['source_path']))
similar=[];allnames=sorted(names)
for index,left in enumerate(allnames):
    best=difflib.get_close_matches(left,allnames[index+1:],n=3,cutoff=.78)
    similar += [{'left':left,'right':right,'relation':'POSSIBLE_SAME_IDENTITY_NOT_MERGED'} for right in best]
records=[]
for p in packages:records.append({'kind':'contract','title':p['title'][:500],'source_key':canonical_digest({'kind':'contract','package':p['package'],'rule':VERSION}),'payload':p,'snapshot_sha256':canonical_digest(p)})
for name,p in names.items():records.append({'kind':'supplier','title':name,'source_key':canonical_digest({'kind':'supplier','name':name,'rule':VERSION}),'payload':p,'snapshot_sha256':canonical_digest(p)})
(OUT/'真实资料候选台账.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf8')
(OUT/'供应商名称候选匹配.json').write_text(json.dumps(similar,ensure_ascii=False,indent=2),encoding='utf8')
(OUT/'原生Excel技术分类.json').write_text(json.dumps(technical,ensure_ascii=False,indent=2),encoding='utf8')
(OUT/'候选提取问题.json').write_text(json.dumps(errors,ensure_ascii=False,indent=2),encoding='utf8')
if args.persist:
    from backend.suppliers.models import BusinessMasterCandidate
    for record in records:
        prior=BusinessMasterCandidate.objects.filter(source_key=record['source_key']).first()
        if prior:
            if prior.snapshot_sha256!=record['snapshot_sha256']:raise RuntimeError('Source observations changed; create explicit extractor version instead of overwriting')
        else:BusinessMasterCandidate.objects.create(**record)
summary={'packages':len(packages),'supplier_name_candidates':len(names),'possible_name_matches':len(similar),'local_source_files':sum(len(p['sources']) for p in packages),'native_technical_files':len(technical),'read_errors':len(errors),'persisted':args.persist,'formal_supplier_created':0,'formal_contract_created':0,'price_approved':0}
(OUT/'candidate-extraction-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(summary,ensure_ascii=False))
