"""Read-only pilot screening; no ledger creation, review submission or approval."""
import sys,sqlite3,json,re,hashlib
from pathlib import Path
from collections import defaultdict,Counter
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/production-readiness';OUT.mkdir(parents=True,exist_ok=True)
BASE=ROOT/'runtime/registry/business-phase'
db=sqlite3.connect('file:'+ (ROOT/'runtime/registry/registry.sqlite3').as_posix()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
sources={str(r['id']):dict(r) for r in db.execute('select * from core_nativeexcelsource')}
bysha=defaultdict(list)
for s in sources.values():bysha[s['source_sha256']].append(s)
resolution={str(r['candidate_id']):dict(r) for r in db.execute('select * from core_nativeexcelpriceresolution')}
rows=defaultdict(list)
for r in db.execute('select * from core_nativeexcelpricecandidate'):
    item=dict(r);tech=resolution.get(str(r['id']),{})
    if tech.get('disposition')=='COST_ANALYSIS_NOT_BOQ':continue
    item['technical_disposition']=tech.get('disposition','');rows[str(r['source_id'])].append(item)
quality=json.loads((BASE/'quality-review.json').read_text(encoding='utf8'))
amountsha={r['sha256'] for r in quality['amount_disagreements']['records']}
pdfsha={p['sha256'] for r in quality['pdf_excel_conflicts']['records'] for p in r['trustworthy_native_source_candidates']}
snapshots=json.loads((BASE/'真实资料候选台账.json').read_text(encoding='utf8'))
candidates=[]
for candidate in snapshots:
    if candidate['kind']!='contract':continue
    p=candidate['payload'];native={s['id']:s for f in p['sources'] for s in bysha.get(f['sha256'],[])}
    prices=[r for s in native.values() for r in rows[s['id']]]
    clean=[r for r in prices if r['amount_check']=='MONEY_MATCH' or r['technical_disposition']=='COLUMN_ALIGNED_ARITHMETIC']
    documents=[s for s in p['sources'] if Path(s['path']).suffix.lower() in ['.doc','.docx','.pdf'] and re.search('合同|协议|签署',Path(s['path']).name)]
    codes=p.get('contract_codes',[])
    if not codes:
        codes=sorted({m.group(0) for s in p['sources'] for m in re.finditer(r'RK[-－—][A-Z]{1,3}[-－—][A-Z]{1,4}[-－—]\d{4}[-－—]\d{2,4}(?:[-－—]\d{1,2})?',s['path'],re.I)})
    credible=[n for n in p.get('supplier_names',[]) if n.get('method') in ['DOCX_SAVED_PARAGRAPH','NATIVE_SAVED_CELLS']]
    item={'title':candidate['title'],'source_key':candidate['source_key'],'codes':codes,'type':p.get('contract_type_candidate'),'package':p['package'],'source_count':len(p['sources']),'documents':documents,
        'native_sources':[{'id':s['id'],'path':str(Path(s['original_root'])/s['relative_path']),'sha256':s['source_sha256'],'stage':s['document_stage_candidate']} for s in native.values()],
        'priced_rows':len(prices),'clean_rows':len(clean),'amount_issue':any(s['source_sha256'] in amountsha for s in native.values()),'pdf_issue':any(s['source_sha256'] in pdfsha for s in native.values()),
        'credible_name_observations':credible,'weak_name_observation_count':len(p.get('supplier_names',[]))-len(credible),'date_observations':p.get('dates',[]),'amount_observations':p.get('amounts',[])}
    item['eligible']=bool(codes and documents and credible and len(clean)>0 and len(clean)==len(prices) and not item['amount_issue'] and not item['pdf_issue'])
    candidates.append(item)
def order(r):return (-int(r['eligible']),-int(bool(r['documents'])),-int(bool(r['credible_name_observations'])),-r['clean_rows'],r['title'])
candidates.sort(key=order)
(OUT/'pilot-screening-all.json').write_text(json.dumps({'packages_checked':len(candidates),'eligible_packages':sum(r['eligible'] for r in candidates),'candidates':candidates},ensure_ascii=False,indent=2),encoding='utf8')
short=[{k:r[k] for k in ['title','type','codes','source_count','priced_rows','clean_rows','amount_issue','pdf_issue','eligible','package']} for r in candidates if r['eligible'] or '框架' in r['title'] or r['type']=='supplement']
print(json.dumps({'eligible':sum(r['eligible'] for r in candidates),'ordinary_top':[r for r in short if r['eligible']][:4],'special':[r for r in short if r['type']!='contract'][:18]},ensure_ascii=False,indent=2))
db.close()
