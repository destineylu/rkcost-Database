"""Local technical packets for human review, including conditional framework."""
import json,sqlite3,hashlib,re,sys,os,uuid
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from collections import defaultdict
from xml.etree import ElementTree as ET
import zipfile
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/production-readiness';BASE=ROOT/'runtime/registry/business-phase'
os.environ.setdefault('DJANGO_SETTINGS_MODULE','backend.settings_workbench');os.environ['WORKBENCH_MODE']='registry'
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number
from backend.ingestion.native_excel_integration import role_columns
db=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').as_posix()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
allrows=json.loads((OUT/'pilot-screening-all.json').read_text(encoding='utf8'))
raw=json.loads((BASE/'真实资料候选台账.json').read_text(encoding='utf8'));raw={r['source_key']:r for r in raw}
quality=json.loads((BASE/'quality-review.json').read_text(encoding='utf8'))
codes=['RK-F-GC-2025-034','RK-F-GC-2025-132','RK-F-GC-2025-018','RK-F-GC-2024-184-01','RK-F-GC-2026-086']
packets=[]
for code in codes:
    eligible=[r for r in allrows['candidates'] if code in r['codes'] and '2025-2026合同成本' in r['package']]
    r=next(x for x in eligible if x['eligible']) if any(x['eligible'] for x in eligible) else eligible[0]
    p=raw[r['source_key']]['payload'];r['sources']=p['sources'];key=r['source_key']
    item=db.execute('select id from suppliers_businessmastercandidate where source_key=?',(key,)).fetchone();r['candidate_id']=str(uuid.UUID(item['id']))
    r['candidate_url']='http://127.0.0.1:8876/business/master-data/'+r['candidate_id']+'/'
    paragraphs=[];hashes=[]
    for source in p['sources']:
        path=Path(source['path']);actual=hashlib.sha256(path.read_bytes()).hexdigest();hashes.append({'path':str(path),'expected_sha256':source['sha256'],'actual_sha256':actual,'matches':actual==source['sha256']})
        if path.suffix.lower()=='.docx':
            with zipfile.ZipFile(path) as z:xml=ET.fromstring(z.read('word/document.xml'))
            for n,block in enumerate(xml.findall('.//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p'),1):
                content=''.join(block.itertext())
                if re.search(r'甲方|乙方|合同编号|工程名称|项目名称|合同价|总价|税|计量|有效期|起止|期限|签署|签订|补充协议|结算|单价',content):paragraphs.append({'path':str(path),'locator':'p:'+str(n),'saved_text':content,'status':'原文候选，未证明签章及业务批准'})
    checks=[];partial=[];framework_clues=[];framework_headers=[]
    for source in r['native_sources']:
        path=Path(source['path']);physical={}
        for sheet,stream,error in iter_workbook(path):
            if error or stream is None:continue
            for rid,values in stream:
                physical[(sheet,rid)]=[text(v) for v in values]
                if code.endswith('2026-086'):
                    if rid<=5:framework_headers.append({'sheet':sheet,'row':rid,'cells':physical[(sheet,rid)]})
                    if len(values)>=9 and number(values[8]) is not None and str(values[2] or '').strip():
                        parts=[number(values[c]) for c in [4,5,6,7]];rate=number(values[8])
                        calculated=sum(parts,Decimal(0)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if all(x is not None for x in parts) else None
                        framework_clues.append({'sheet':sheet,'row':rid,'project_name':text(values[1]),'unit':text(values[2]),'reference_quantity':text(values[3]),'component_values':[text(values[c]) for c in [4,5,6,7]],'rate_cell':'I'+str(rid),'saved_rate':text(values[8]),'sum_of_parts_to_cent':str(calculated),'rate_to_cent':str(rate.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)),'component_sum_matches':calculated==rate.quantize(Decimal('.01'),rounding=ROUND_HALF_UP),'not_actual_completed_quantity':True,'not_ingested_or_approved':True})
        for record in db.execute('select * from core_nativeexcelpricecandidate where source_id=?',(source['id'],)):
            row=dict(record);resolution=db.execute('select * from core_nativeexcelpriceresolution where candidate_id=?',(row['id'],)).fetchone()
            if resolution and resolution['disposition']=='COST_ANALYSIS_NOT_BOQ':continue
            quantity,rate,amount=row['quantity_raw'],row['unit_price_raw'],row['amount_raw']
            if resolution and resolution['disposition']=='COLUMN_ALIGNED_ARITHMETIC':quantity,rate,amount=resolution['verified_quantity_raw'],resolution['verified_rate_raw'],resolution['verified_amount_raw']
            q,u,a=number(quantity),number(rate),number(amount)
            calc=(q*u).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if q is not None and u is not None else None
            checks.append({'candidate_id':row['id'],'source_id':source['id'],'path':source['path'],'sheet':row['worksheet'],'row':row['source_row'],'item':row['item_name'],'unit':row['unit'],'quantity':quantity,'unit_price':rate,'amount':amount,'calculated':str(calc),'difference':str(calc-a) if calc is not None and a is not None else None,'exact_cent_match':calc==a,'source_columns':json.loads(row['source_columns']),'physical_saved_cells':physical.get((row['worksheet'],row['source_row']),[]),'technical_resolution':dict(resolution) if resolution else None})
        partial.extend(dict(x) for x in db.execute('select worksheet,source_row,item_name,unit_raw,quantity_raw,unit_price_raw,amount_raw,evidence_kind,source_columns from core_nativeexcelpartialpriceevidence where source_id=?',(source['id'],)))
    r.update({'hash_checks':hashes,'all_hashes_match':all(h['matches'] for h in hashes),'paragraphs':paragraphs,'price_cell_checks':checks,'partial_prices':partial,'framework_saved_header_cells':framework_headers,'framework_unit_rate_clues':framework_clues,'signed_or_approved':False,
        'pilot_status':'待真实签署/身份/口径确认，可准备普通价格审核' if r['eligible'] else '框架条件候选：价格字段/实际工单计量及真实审批未齐，不可形成正式结算',
        'required_business_confirmations':['供应商法定身份及甲乙方角色','实际项目、合同编号、版本与签署效力','签署日期及合同金额（原文数值不自动确认）','Excel与签署附件对应关系','价格阶段、生效日、含税/供料/计量及用途','实际具名审核、独立发布人员及来源授权']})
    if '-184-01' in code:r['required_business_confirmations'].append('补充协议对应的2024-184主合同、增减金额和版本关系')
    if code.endswith('2026-086'):r['required_business_confirmations']+=['完整有效协议单价证据及现有可发布字段：本表为复杂单价组成表，无合价列，当前完整价格发布入口没有可提交行，需另行适配及验证后才能开展真实结算','真实工单、完工计量证据及税费/调整规则','经办/量审/复核/审批四个实际独立人员']
    packets.append(r)

# Re-read only the 19 priority files; no parsing into the price database.
priority=[]
for item in quality['missing_sources']['records']:
    if item['classification']!='EXPLICIT_RATE_NEEDS_MISSING_FIELD_OR_SCOPE_REVIEW':continue
    path=Path(item['path']);report={**item,'current_sha_matches':hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256'],'price_clues':[],'not_ingested':True}
    for sheet,stream,error in iter_workbook(path):
        if error or stream is None:report.setdefault('read_errors',[]).append(error);continue
        active=None
        for rid,values in stream:
            vals=[text(v) for v in values[:120]];roles=role_columns(vals)
            if roles.get('rate'):
                active=roles;continue
            if not active:continue
            ratecols=active.get('rate',[])
            rates=[{'column':col+1,'saved':vals[col]} for col in ratecols if col<len(vals) and number(vals[col]) is not None]
            if rates:
                fields={k:[vals[c] if c<len(vals) else '' for c in cols] for k,cols in active.items()}
                report['price_clues'].append({'sheet':sheet,'row':rid,'rates':rates,'fields':fields,'missing_header_roles':[k for k in ['name','unit','qty','amount'] if k not in active],'requires_human_scope':True})
    report['related_recommended_contracts']=[r['codes'][0] for r in packets if item['sha256'] in {s['sha256'] for s in r['sources']}]
    priority.append(report)
groups=defaultdict(lambda:{'amount_differences':[],'pdf_differences':[],'priority_files':[]})
for item in quality['amount_disagreements']['records']:
    key=item['contract_candidates'] or str(Path(item['path']).parent);groups[key]['amount_differences'].append(item)
for item in quality['pdf_excel_conflicts']['records']:
    paths=sorted({x['path'] for x in item['trustworthy_native_source_candidates']});key=' | '.join(str(Path(p).parent) for p in paths) or '未匹配合同'
    groups[key]['pdf_differences'].append(item)
for item in priority:groups[str(Path(item['path']).parent)]['priority_files'].append(item)
(OUT/'首批合同审核材料.json').write_text(json.dumps({'screening_packages':1491,'preliminary_eligible_packages':allrows['eligible_packages'],'selected':packets,'no_business_approval_performed':True,'false_framework_keyword_excluded':['框架开关','框架断路器']},ensure_ascii=False,indent=2),encoding='utf8')
(OUT/'19份价格线索复核.json').write_text(json.dumps(priority,ensure_ascii=False,indent=2),encoding='utf8')
(OUT/'按合同集中差异.json').write_text(json.dumps(dict(groups),ensure_ascii=False,indent=2),encoding='utf8')
print(json.dumps({'selected':[{'code':r['codes'],'full_rows':len(r['price_cell_checks']),'exact_matches':sum(x['exact_cent_match'] for x in r['price_cell_checks']),'partial_rows':len(r['partial_prices']),'hashes_ok':r['all_hashes_match']} for r in packets],'priority19_rechecked':len(priority),'contract_issue_groups':len(groups)},ensure_ascii=False))
