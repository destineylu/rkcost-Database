"""T03 invariants and independent boundary expectations, using only stdlib."""
import ast
import copy
import csv
import hashlib
import json
import sys
from decimal import Decimal
from pathlib import Path
from contract_reference import ROOT, UNITS, TAXONOMY, load, normalize_unit, convert_quantity, quantity_check, compatibility

sys.stdout.reconfigure(encoding='utf8')
checks=[];cases=[]
def check(name,condition):
    checks.append({'name':name,'passed':bool(condition)})
    if not condition:raise AssertionError(name)
def case(name,actual,expected,kind,input_=None):
    output=lambda value:str(value) if isinstance(value,Decimal) else value
    cases.append({'id':f'T03-B{len(cases)+1:02}','name':name,'kind':kind,'basis':'synthetic_boundary_not_real_work_order',
                  'input':input_,'actual':output(actual),'expected':output(expected),'passed':actual==expected})
    check(name,actual==expected)
def sha(p):return hashlib.sha256((ROOT/p).read_bytes()).hexdigest()
def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))

rules=load('matching-rules.yaml')
for config in [UNITS,TAXONOMY,rules]:check('unapproved contract '+config['version'],not config['business_approved'] and not config['publication_enabled'])
for name,key in [('units.yaml','units'),('taxonomy.yaml','work_families')]:
    items=load(name)[key];check('unique IDs '+name,len({r['id'] for r in items})==len(items))
    if key=='units':
        aliases=[(normalize_unit(a),a) for u in items for a in u['aliases']]
        check('aliases resolve declared unit',all(normalize_unit(a)==u['id'] for u in items for a in u['aliases']))
        # NFKC may intentionally merge m² and m2 but cannot map one token to different IDs.
        import unicodedata
        groups={}
        for u in items:
            for a in u['aliases']:groups.setdefault(unicodedata.normalize('NFKC',a).strip(),set()).add(u['id'])
        check('no conflicting normalized aliases',all(len(ids)==1 for ids in groups.values()))
        check('positive finite conversion factors',all(Decimal(u['factor_to_family_base']).is_finite() and Decimal(u['factor_to_family_base'])>0 for u in items))
        check('all units have dimension and semantic family',all(u['dimension'] and u['semantic_family'] for u in items))

for raw,expected in [('㎡','m2'),(' m² ','m2'),('米','m'),('m³','m3'),('套','set'),('DN20',None),('M',None),('元/㎡',None)]:
    case('unit alias '+raw,normalize_unit(raw),expected,'unit',{'raw_unit':raw})
for value,a,b,expected in [('2500','mm','m','2.5'),('100','cm','m','1'),('10000','cm²','m²','1'),('1000','L','m³','1'),('12.5','米','m','12.5'),('1','天','小时','24'),('0.0237','m3','m³','0.0237')]:
    case(f'exact conversion {value} {a} to {b}',convert_quantity(value,a,b),Decimal(expected),'unit',{'quantity':value,'from_unit':a,'to_unit':b})
for a,b in [('m','m²'),('m','m³'),('个','套'),('个','台'),('樘','个'),('项','系统'),('小时','工日'),('年','月'),('DN20','m')]:
    try:convert_quantity('1',a,b);actual='allowed'
    except ValueError:actual='blocked'
    case('no implicit conversion '+a+' to '+b,actual,'blocked','unit',{'quantity':'1','from_unit':a,'to_unit':b})

qcases=[
 (None,'unknown','m',{},'needs_quantity'),('0','provided_unconfirmed','m',{},'needs_zero_confirmation'),
 ('0','confirmed_zero','m',{'zero_reason':'未发生','confirmer':'test-actor'},'confirmed_zero'),
 ('0','confirmed_zero','m',{},'reject_invalid_zero_confirmation'),('1','confirmed_zero','m',{'zero_reason':'x','confirmer':'test-actor'},'reject_invalid_zero_confirmation'),
 ('8','provided_unconfirmed','m',{},'needs_quantity_confirmation'),('8','confirmed','m',{'confirmer':'test-actor'},'confirmed_quantity'),
 ('-2','confirmed','m',{'confirmer':'test-actor'},'reject_negative_quantity'),
 ('-2','confirmed','m',{'confirmer':'test-actor','approved_adjustment':True},'confirmed_quantity'),
 ('1.5','confirmed','套',{'confirmer':'test-actor'},'needs_fractional_count_confirmation'),
 ('NaN','confirmed','m',{'confirmer':'test-actor'},'reject_invalid_number'),
 ('Infinity','confirmed','m',{'confirmer':'test-actor'},'reject_invalid_number'),
 (1.5,'confirmed','m',{'confirmer':'test-actor'},'reject_invalid_number'),
 (None,'confirmed','m',{},'reject_state_value_conflict'),('8','conflicted','m',{},'needs_conflict_resolution'),
 ('0','unknown','m',{},'reject_state_value_conflict')]
for n,(value,state,unit,kwargs,expected) in enumerate(qcases,1):
    case('quantity boundary '+str(n),quantity_check(value,state,unit,**kwargs),expected,'quantity',{'quantity':value,'state':state,'unit':unit,**kwargs})

req={'intent':'line_reference','business_category':'repair','profession':'water','work_family':'pipe_install','unit':'m',
     'tax_basis':'excluded','allowed_price_stages':['framework_quote_attachment_candidate'],
     'attributes':{'material':'PP-R','nominal_diameter':'DN20','system':'potable_water','connection_method':'heat_fusion',
                   'supply_mode':'supply_and_install','scope_boundary':'indoor_corroded_pipe'}}
cand={**copy.deepcopy(req),'access_allowed':True,'price_fact_versions':['test-only-version'],
      'stage':'framework_quote_attachment_candidate','blocking_issues':[]}
def match_case(name,expected,request_changes=None,candidate_changes=None,attribute_changes=None,remove_attribute=None):
    q=copy.deepcopy(req);c=copy.deepcopy(cand)
    q.update(request_changes or {});c.update(candidate_changes or {})
    if attribute_changes:c['attributes'].update(attribute_changes)
    if remove_attribute:c['attributes'].pop(remove_attribute,None)
    result=compatibility(q,c)
    case(name,result['compatibility'],expected,'compatibility',{'request':q,'candidate':c})
    check(name+' never emits a price/total',result['price_output'] is None and result['settlement_total'] is None and result['price_readiness']=='source_pending_review')
match_case('complete typed conditions only establish compatibility','compatible_candidate')
match_case('DN25 cannot replace DN20','reject',attribute_changes={'nominal_diameter':'DN25'})
match_case('unknown DN is not inferred','needs_information',remove_attribute='nominal_diameter')
match_case('fire not water','reject',candidate_changes={'profession':'fire'})
match_case('electrical and weak power not interchangeable','reject',candidate_changes={'profession':'electrical'})
match_case('procurement not repair','reject',candidate_changes={'business_category':'procurement'})
match_case('initial tender cannot masquerade as frame quote','reject',candidate_changes={'stage':'tender_initial'})
match_case('no source permission rejects','reject',candidate_changes={'access_allowed':False})
match_case('one measured line cannot sum two price versions','reject',candidate_changes={'price_fact_versions':['v1','v2']})
match_case('area cannot use pipe length price','reject',request_changes={'unit':'m²'})
match_case('owner material and contractor supplied not equivalent','reject',attribute_changes={'supply_mode':'owner_supplied_install_only'})
match_case('steel does not match PP-R','reject',attribute_changes={'material':'steel'})
match_case('included/excluded tax needs authorized transform','needs_information',request_changes={'tax_basis':'included'})
match_case('unresolved source specification prevents compatibility','needs_information',candidate_changes={'blocking_issues':['F07']})
match_case('frame draft without agreement/date blocked','needs_information',request_changes={'intent':'framework_draft'})
match_case('no allowed stages needs confirmation','needs_information',request_changes={'allowed_price_stages':None})
match_case('DN15 cannot replace DN20 despite same price','reject',attribute_changes={'nominal_diameter':'DN15'})
frame_request={'intent':'framework_draft','agreement_version_id':'test-only-agreement-v1','work_date':'2026-10-04'}
frame_candidate={'agreement_version_id':'test-only-agreement-v1','agreement_applicability_confirmed':True,
                 'validity_from':'2026-09-01','validity_to':'2027-08-31'}
match_case('work date within approved period is compatible only','compatible_candidate',frame_request,frame_candidate)
match_case('different agreement cannot be reused','reject',frame_request,{**frame_candidate,'agreement_version_id':'different-agreement'})
match_case('work before approved period rejected','reject',{**frame_request,'work_date':'2026-08-31'},frame_candidate)
match_case('work after approved period rejected','reject',{**frame_request,'work_date':'2027-09-01'},frame_candidate)
match_case('approved period start boundary','compatible_candidate',{**frame_request,'work_date':'2026-09-01'},frame_candidate)
match_case('approved period end boundary','compatible_candidate',{**frame_request,'work_date':'2027-08-31'},frame_candidate)
match_case('candidate missing approved period needs evidence','needs_information',frame_request,{**frame_candidate,'validity_from':None})
match_case('unconfirmed agreement period cannot be asserted applicable','needs_information',frame_request,{**frame_candidate,'agreement_applicability_confirmed':False})
match_case('invalid actual date rejected','reject',{**frame_request,'work_date':'2026-13-04'},frame_candidate)
ceiling_attributes={'material':'mineral_fiber','brand_series':'Armstrong Adun','size_spec':'600x600','thickness_mm':'17',
                    'location_type':'office','measurement_basis':'horizontal_projection','supply_mode':'supply_and_install'}
ceiling_request={**copy.deepcopy(req),'business_category':'restoration','profession':'decoration','work_family':'ceiling_new',
                 'unit':'m²','attributes':ceiling_attributes}
ceiling_candidate={**copy.deepcopy(cand),'business_category':'restoration','profession':'decoration','work_family':'ceiling_new',
                   'unit':'m2','attributes':copy.deepcopy(ceiling_attributes)}
out=compatibility(ceiling_request,ceiling_candidate)
case('same area aliases can match after identical measurement basis',out['compatibility'],'compatible_candidate','compatibility',{'request':copy.deepcopy(ceiling_request),'candidate':copy.deepcopy(ceiling_candidate)})
ceiling_candidate['attributes']['measurement_basis']='building_area'
out=compatibility(ceiling_request,ceiling_candidate)
case('same m2 but different measurement basis rejected',out['compatibility'],'reject','compatibility',{'request':ceiling_request,'candidate':ceiling_candidate})

walk=read('data/domain/source-walkthroughs.json')
check('20 source walkthroughs',len(walk)==20 and len({r['id'] for r in walk})==20)
inventory={r['id']:r for r in read('docs/plans/evidence/inventory.json')}
source_ids=set()
for r in walk:
    check(r['id']+' unit known',normalize_unit(r['source_unit_raw']) is not None)
    check(r['id']+' family known',r['work_family_candidate'] in {f['id'] for f in TAXONOMY['work_families']})
    check(r['id']+' no price publication',not r['business_approved'] and not r['publishable'] and r['expected_current_output'].startswith('source_pending_review'))
    e=r['evidence'];source_ids.add(e['source_id'])
    check(r['id']+' exact source fingerprint',e['sha256']==inventory[e['source_id']]['sha256'] and bool(e['locator']))
    if e.get('row_image'):check(r['id']+' row image available',(ROOT/e['row_image']).is_file())
for sid in sorted(source_ids):check('original unchanged '+sid,sha(inventory[sid]['path'])==inventory[sid]['sha256'])
with (ROOT/'data/domain/review-priority-50.csv').open(encoding='utf-8-sig',newline='') as f:priority=list(csv.DictReader(f))
check('50 distinct priority candidates',len(priority)==50 and len({r['fact_candidate_id'] for r in priority})==50)
check('priority is not approved data',all(r['usable_for_price_reference']=='False' and not r['decision'] and not r['reviewer_1'] for r in priority))
check('all50 have explicit known family',all(r['work_family_candidate'] in {f['id'] for f in TAXONOMY['work_families']} for r in priority))
check('all50 have explicit known profession',all(r['profession_candidate'] in {p['id'] for p in TAXONOMY['professions']} for r in priority))
source_rest={r['fact_id']:r for r in read('data/gold/restoration/price-facts.json')}
source_frame={'F3529-'+r['code']:r for r in read('data/gold/framework-086/supplement-03/row-review.json')}
for r in priority:
    key=r['fact_candidate_id']
    if key in source_rest:
        s=source_rest[key];expected=(s['name_raw'],s['unit_raw'],s['unit_price_raw'],s['evidence']['sha256'])
    else:
        s=source_frame[key];expected=(s['name_summary_candidate'],s['unit_candidate_from_T01'],s['unit_price_candidate_from_T01'],s['versions']['F3529']['source_sha256'])
    check('priority retains original candidate '+key,(r['name_candidate'],r['unit_candidate'],r['price_candidate'],r['sha256'])==expected)
check('only two independent source clusters',len({r['cluster'] for r in priority})==2)
manifest=read('data/domain/build-manifest.json')
for inp in manifest['input_files']:check('input snapshot unchanged '+inp['path'],sha(inp['path'])==inp['sha256'])
check('no claim of actual submitted requests',manifest['real_submitted_request_count']==0)
with (ROOT/'docs/domain/field-dictionary.csv').open(encoding='utf-8-sig',newline='') as f:dictionary=list(csv.DictReader(f))
check('63 distinct entity fields',len(dictionary)==63 and len({(r['entity'],r['field']) for r in dictionary})==63)
check('all fields define unknown/evidence policy',all(r['unknown_policy'] and r['evidence_requirement'] for r in dictionary))
# Run actual generator guard functions against isolated fixtures, not live review files.
module=ast.parse((ROOT/'scripts/domain/build_contracts.py').read_text(encoding='utf8'))
functions=[node for node in module.body if isinstance(node,ast.FunctionDef) and node.name in {'dump','write_csv'}]
guard_root=ROOT/'tmp/domain-guard-check';guard_root.mkdir(parents=True,exist_ok=True)
ns={'ROOT':guard_root,'json':json,'csv':csv}
exec(compile(ast.Module(body=functions,type_ignores=[]),'generator-review-guards','exec'),ns)
for name,original,replacement in [('approved.json',{'business_approved':True},{'business_approved':False}),
                                   ('reviewed-list.json',[{'reviewer_1':'test-human'}],[{'reviewer_1':None}])]:
    path=guard_root/name;path.write_text(json.dumps(original),encoding='utf8');before=path.read_bytes()
    try:ns['dump'](name,replacement);refused=False
    except ValueError:refused=True
    check('generator refuses '+name,refused);check('human fixture unchanged '+name,path.read_bytes()==before)
path=guard_root/'confirmed.csv';path.write_text('id,confirmed_value\nC1,human decision\n',encoding='utf-8-sig');before=path.read_bytes()
try:ns['write_csv']('confirmed.csv',[{'id':'C1','confirmed_value':''}]);refused=False
except ValueError:refused=True
check('generator refuses confirmed CSV',refused);check('confirmed CSV unchanged',path.read_bytes()==before)
for p in (ROOT/'scripts/domain').glob('*.py'):ast.parse(p.read_text(encoding='utf8'))
result={'date':'2026-10-04','passed':len(checks),'failed':0,'boundary_cases':len(cases),
        'source_walkthroughs':len(walk),'original_files_rehashed':len(source_ids),'priority_candidates':50,
        'business_approved_prices':0,'business_scope_frozen':False,'G1_passed':False,
        'limitations':['source-description walkthroughs are not real submitted requirements','all boundaries are synthetic fixtures','not retrieval accuracy or business acceptance'],
        'checks':checks}
(ROOT/'data/domain/boundary-cases.json').write_text(json.dumps(cases,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
(ROOT/'docs/domain/verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False,indent=2))
