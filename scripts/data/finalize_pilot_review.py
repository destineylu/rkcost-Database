"""T02 evidence register and change comparison, no database or production pricing."""
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
import openpyxl
from pypdf import PdfReader

ROOT=Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
OUT=ROOT/'docs/data'
SUP=ROOT/'data/gold/restoration/supplement-02'
def read(path):return json.loads((ROOT/path).read_text(encoding='utf8'))
def dump(path,body):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(body,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
def rows(path):return list(csv.DictReader((ROOT/path).open(encoding='utf-8-sig',newline='')))
def write_csv(path,body):
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(body[0]));w.writeheader();w.writerows(body)
def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()
def money(value):return Decimal(str(value)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)

inventory=read('docs/plans/evidence/inventory.json');byid={r['id']:r for r in inventory}
members=read('docs/data/archive-members.json');files=[m for m in members if m['kind']=='file'];by_member={m['member_id']:m for m in files}
coverage=rows('docs/data/coverage-register.csv');pilot=[r for r in coverage if r['pilot_pack']]
for m in files:
    if m.get('business_approved'):raise ValueError('Approved member requires a new supplement version')
for target in (SUP/'change-comparison.json',SUP/'review.csv'):
    if target.exists():
        if target.suffix=='.csv':
            if any(r.get('reviewer_1') or r.get('reviewer_2') or r.get('decision') for r in rows(target.relative_to(ROOT).as_posix())):raise ValueError('Do not overwrite human review')
        elif any(r.get('business_approved') for r in json.loads(target.read_text(encoding='utf8'))):raise ValueError('Do not overwrite approval')

checks=[]
def check(name,ok):
    checks.append({'check':name,'passed':bool(ok)})
    if not ok:raise AssertionError(name)
check('global unique inventory coverage',len(coverage)==3555 and len({r['source_id'] for r in coverage})==3555)
for r in pilot:check('original unchanged '+r['source_id'],sha(ROOT/r['path'])==r['sha256'])
for m in files:
    check('member unchanged '+m['member_id'],sha(ROOT/m['copy_path'])==m['sha256'])
    check('parent chain '+m['member_id'],m['parent_sha256']==byid[m['parent_source_id']]['sha256'])

def evidence(source_id,locator):
    r=by_member.get(source_id) or byid[source_id]
    out={'source_id':source_id,'sha256':r['sha256'],'locator':locator}
    if source_id in by_member:out.update(parent_source_id=r['parent_source_id'],parent_sha256=r['parent_sha256'],original_member_path=r['original_member_path'])
    return out

audit=openpyxl.load_workbook(ROOT/by_member['F2138-M005']['copy_path'],data_only=True,read_only=True)
sheet=audit.worksheets[0]
submitted=openpyxl.load_workbook(ROOT/by_member['F2139-M004']['copy_path'],data_only=True,read_only=True)
boq=next(s for s in submitted if s.title.startswith('4.7'))
comparisons=[]
for n,(r,sr) in enumerate(zip([5,6,7,8,9,10,16,17,18],[8,9,10,11,12,13,21,22,23]),1):
    v=lambda col:sheet[f'{col}{r}'].value
    code=str(v('B'))
    submitted_values={k:str(v(col)) for k,col in [('quantity','F'),('unit_price','G'),('amount','H')]}
    reviewed_values={k:str(v(col)) for k,col in [('quantity','I'),('unit_price','K'),('amount','L')]}
    for label,col in [('quantity','F'),('unit_price','G'),('amount','H')]:check(f'change {code} submitted {label} two workbook agreement',str(boq[f'{col}{sr}'].value)==submitted_values[label])
    for stage,values in [('submitted',submitted_values),('audit_opinion',reviewed_values)]:check(f'change {code} {stage} arithmetic',money(Decimal(values['quantity'])*Decimal(values['unit_price']))==money(values['amount']))
    delta=money(reviewed_values['amount'])-money(submitted_values['amount'])
    check(f'change {code} recorded delta',delta==money(v('M') or 0))
    comparisons.append({'id':f'CHANGE-{n:02}','project_cluster':'restoration-A9','code_raw':code,
        'description_raw':v('C'),'unit_raw':v('E'),'submitted':submitted_values,'audit_opinion':reviewed_values,
        'delta_amount':str(delta),'audit_annotation_raw':v('N'),
        'evidence':[evidence('F2138-M005',f'{sheet.title}!B{r}:N{r}'),evidence('F2139-M004',f'{boq.title}!B{sr}:H{sr}'),
                    evidence('F2137',f'PDF p{10 if r<16 else 11} 同编号行')],
        'quantity_from_drawing_verified':False,'audit_price_equals_original_contract_verified':False,
        'business_approved':False,'publishable':False})
check('9 submitted lines sum',sum(money(r['submitted']['amount']) for r in comparisons)==Decimal('20219.56'))
check('9 audit lines sum',sum(money(r['audit_opinion']['amount']) for r in comparisons)==Decimal('19080.31'))
check('line adjustments total',sum(Decimal(r['delta_amount']) for r in comparisons)==Decimal('-1139.25'))
audit.close();submitted.close()

control=openpyxl.load_workbook(ROOT/by_member['F2138-M006']['copy_path'],data_only=True,read_only=True)
fee=next(s for s in control if s.title.startswith('【费'))
control_values={name:str(fee[cell].value) for name,cell in [('direct_submitted','E5'),('direct_audit','H5'),('measures_submitted','E8'),('measures_audit','H8'),('tax_submitted','E19'),('tax_audit','H19'),('total_submitted','E20'),('total_audit','H20')]}
check('submitted control sum',money(Decimal(control_values['direct_submitted'])+Decimal(control_values['measures_submitted'])+Decimal(control_values['tax_submitted']))==money(control_values['total_submitted']))
check('audit control sum',money(Decimal(control_values['direct_audit'])+Decimal(control_values['measures_audit'])+Decimal(control_values['tax_audit']))==money(control_values['total_audit']))
for suffix in ['submitted','audit']:check('tax control '+suffix,money((Decimal(control_values['direct_'+suffix])+Decimal(control_values['measures_'+suffix]))*Decimal('.09'))==money(control_values['tax_'+suffix]))
control.close()
control_report={'values':control_values,'evidence':evidence('F2138-M006',fee.title+'!E5/H5/E8/H8/E19/H19/E20/H20'),
    'interpretation':'Arithmetic agrees with report attachments; this does not approve charging measures contrary to report prose/contract.',
    'business_approved':False,'publishable':False}
dump(SUP/'change-comparison.json',comparisons);dump(SUP/'audit-control-facts.json',control_report)
write_csv(SUP/'review.csv',[{'id':r['id'],'code':r['code_raw'],'description':r['description_raw'],'unit':r['unit_raw'],
    'submitted_quantity':r['submitted']['quantity'],'audit_quantity':r['audit_opinion']['quantity'],
    'submitted_price':r['submitted']['unit_price'],'audit_price':r['audit_opinion']['unit_price'],
    'delta':r['delta_amount'],'reviewer_1':'','reviewer_2':'','decision':'','evidence_for_decision':''} for r in comparisons])

# Different hashes / seal images survive even when the searchable text matches.
original_text=''.join(p.extract_text() or '' for p in PdfReader(ROOT/byid['F2137']['path']).pages)
member_text=''.join(p.extract_text() or '' for p in PdfReader(ROOT/by_member['F2138-M001']['copy_path']).pages)
same_text=re.sub(r'\s+','',original_text)==re.sub(r'\s+','',member_text)
check('report versions normalized text comparison',same_text)
observations=[
 {'id':'V01','observation':'F2137与压缩包报告搜索文字一致，p6前者有审计单位印章、后者无印章；不同哈希保留为不同文件版本。','evidence':[evidence('F2137','PDF p6'),evidence('F2138-M001','PDF p6')],'normalized_text_equal':same_text,'authority':'not_confirmed'},
 {'id':'V02','observation':'F2197 p14疑问卷提出矿棉板改阿姆斯壮雅顿；F2193-M011 D5已有该规格。可解释阶段变化，不能证明双方签署附件效力。','evidence':[evidence('F2197','PDF p14 经济标第3项，回复/签字栏空白'),evidence('F2193-M011','4.7 D5'),evidence('F2145','4.7 D8')],'authority':'not_confirmed'},
 {'id':'V03','observation':'外层招标F2189计划2022-08-20至10-09/50天；压缩包招标F2193-M017计划2022-12-03至2023-03-05/92天。二者面积仍约1245㎡，合同及结算报告约1381㎡。不能按同名选权威版。','evidence':[evidence('F2189','招标范围/工期'),evidence('F2193-M017','招标范围/工期'),evidence('F2140','B32/工期')],'authority':'not_confirmed'},
 {'id':'V04','observation':'F2160答疑明确为A座十层，不能将其澄清自动绑定A9；A9目录另有A3图。关联范围待核。','evidence':[evidence('F2160-M003','安装疑问!A3/C9:C16'),evidence('F2123','文件名')],'authority':'not_confirmed'},
 {'id':'V05','observation':'审计9条分项、措施费和税构成可复算，但洽商单保存值中日期和签字未见填值；xls图形未提取，不断言原件没有签字。图纸及GSH6原生工程未读。','evidence':[evidence('F2139-M003','公共中厅及公共走廊!E6/F8:F12/B19:P19'),evidence('F2138-M006','费用汇总审核对比表')],'authority':'not_confirmed'}]
dump(SUP/'version-observations.json',observations)

body_read={'F2140','F2165','F2189','F2190','F3526','F3527','F3528'}
for r in coverage:
    sid=r['source_id']
    if sid in body_read:r['body_review_status']='body_text_read; signatures_and_binding_pending'
    elif sid=='F3529':r['body_review_status']='9_pages_visual_scope_and_price_review; full_row_components_versions_and_dual_review_pending'
    elif sid=='F2137':r['body_review_status']='11_pages_text_read; selected_financial_and_seal_fields_visual_review; authority_pending'
    elif sid in {'F2192','F2197'}:r['body_review_status']='selected_text_sections_read; table_layout_and_remaining_pages_pending'
    elif 'auxiliary_lock' in r['disposition']:r['body_review_status']='not_applicable_auxiliary_lock'
    elif sid in {'F2138','F2139','F2160','F2193'}:r['body_review_status']='all_members_registered; supported_body_extraction_complete; member_reading_states_separate'
    elif sid in {f'F{i}' for i in range(2141,2148)}:r['body_review_status']='T01_price_and_total_cells_reviewed; other_cells_not_claimed_fully_reviewed'
write_csv(OUT/'coverage-register.csv',coverage)
pilot=[r for r in coverage if r['pilot_pack']];write_csv(OUT/'pilot-file-register.csv',pilot)

prior_pages={(r['source_id'],int(r['page'])):r for r in rows('data/gold/page-coverage.csv')}
units=[]
def unit(sid,kind,loc,extract,read_status,visual='pending',note=''):
    units.append({'source_id':sid,'unit_type':kind,'locator':str(loc),'extraction_status':extract,
        'reading_status':read_status,'visual_status':visual,'business_review':'pending','note':note})
for r in pilot:
    record=byid[r['source_id']];sid=r['source_id']
    if r['extension']=='.pdf':
        for p in range(1,record['pages']+1):
            prior=prior_pages.get((sid,p),{})
            status=prior.get('text_read','not_claimed_read')
            visual=prior.get('visual_read','not_claimed_read')
            if sid=='F3529':status='visual_scope_summary_read; full_original_row_reconciliation_pending';visual='scope_and_price_review_with_obscured_fields'
            if sid=='F2137':status='all_page_text_read; business_binding_pending'
            if sid=='F2197' and p==14:status='brand_adjustment_clause_read';visual='page14_selected_fields_visual_review'
            unit(sid,'page',p,record['status'],status,visual)
    elif record.get('sheets'):
        for sheet in record['sheets']:
            name=sheet['name'] if isinstance(sheet,dict) else str(sheet)
            unit(sid,'worksheet',name,record['status'],'T01_price_total_review; remaining_cell_review_pending' if sid in {f'F{i}' for i in range(2141,2148)} else 'not_claimed_read',note='Saved values / formulas extraction is separate from graphics and business approval.')
    else:unit(sid,'file_body_or_container','body_or_member_manifest',record['status'],r['body_review_status'],note=r['disposition'])
for m in files:
    b=read(m['body_extract_path']);sid=m['member_id']
    text_read=sid in {'F2138-M001','F2138-M003','F2138-M004','F2138-M005','F2138-M006','F2139-M003','F2139-M004','F2160-M003','F2193-M011','F2193-M017'}
    if 'pages' in b:
        for p in b['pages']:unit(sid,'page',p['page'],b['status'],'text_read' if text_read else 'not_claimed_read','selected_p6_visual_review' if sid=='F2138-M001' and p['page']==6 else 'not_claimed_read')
    elif 'worksheets' in b:
        for s in b['worksheets']:unit(sid,'worksheet',s['name'],b['status'],'saved_cells_read; graphics_and_signatures_pending' if text_read else 'not_claimed_read',note='Embedded graphics: '+str(s.get('embedded_image_count',s.get('graphics_coverage','not_recorded'))))
    else:unit(sid,'file_body','body',b['status'],'not_claimed_read','not_claimed_read')
write_csv(OUT/'pilot-page-sheet-coverage.csv',units)

duplicates=[]
hash_index={}
for r in inventory:hash_index.setdefault(r['sha256'],[]).append(r['id'])
for m in files:
    if m['sha256'] in hash_index:duplicates.append({'member_id':m['member_id'],'sha256':m['sha256'],'identical_original_ids':hash_index[m['sha256']],
        'meaning':'Byte-identical copy is not a new independent historical project or authority confirmation.'})
dump(OUT/'member-duplicate-links.json',duplicates)

attachments=[
 {'pack':'restoration-A9','kind':'合同正文','sources':'F2140','presence':'editable_candidate_present','remaining':'权威签署合同待确认','blocks':'已签合同发布'},
 {'pack':'restoration-A9','kind':'合同清单','sources':'F2141–F2147','presence':'5专业+2汇总; T01价格43行','remaining':'附件序号、品牌版本、范围优先级','blocks':'正式价表发布/品牌等价'},
 {'pack':'restoration-A9','kind':'标准及招标版本','sources':'F2165/F2188/F2189/F2193-M011/M016/M017/F2197 p14','presence':'多个阶段版本已定位','remaining':'权威版本及附件归属','blocks':'默认技术标准、面积归一化'},
 {'pack':'restoration-A9','kind':'变更/洽商','sources':'F2139-M003/M004; M001/M002 DWG','presence':'文字、报价在；DWG未导出','remaining':'签证签字与数量附图；xls图形未审','blocks':'已批准变更、数量图纸核实'},
 {'pack':'restoration-A9','kind':'结算/审批','sources':'F2137/F2138-M001/M003–M007','presence':'报告+工作簿；文字相同印章不同版本','remaining':'措施计取依据、双方结算协议、验收及支付证明未定位；M007须转换','blocks':'最终结算/实际支付、复制费用规则'},
 {'pack':'framework-086','kind':'正文/签署/有效期','sources':'F2047 p1–9; F3526','presence':'扫描正文/印章页及编辑副本','remaining':'正式编号、日期和权威版本、真实工单','blocks':'有效协议及实际历史维修案例发布'},
 {'pack':'framework-086','kind':'技术标准','sources':'F2047 p10–11; F3528','presence':'正文/附件候选','remaining':'DN50连接方式与价表适用条件','blocks':'连接方式等价套价'},
 {'pack':'framework-086','kind':'全价表/计价规则','sources':'F2047 p12–22; F3527/F3529','presence':'235行范围候选/229价格/6未知；规则候选','remaining':'逐字做法、分项组成与合并备注边界、版本/双人复核；8/9小时与费率口径','blocks':'正式自动结算；六行定价'}]
write_csv(OUT/'pilot-attachment-matrix.csv',attachments)

missing=[{'id':q['id'],'issue':q['issue'],'existing_evidence':q['evidence'],'required_evidence_or_decision':q['required_decision'],'blocked_use':q['blocks'],'status':'open','owner':'','decision':''} for q in read('data/gold/open-questions.json')]
missing += [
 {'id':'R05','issue':'同名招标文件工期不同；招标1245㎡与合同1381㎡不同','existing_evidence':'F2189; F2193-M017; F2140','required_evidence_or_decision':'确定招标/合同版本关系、面积边界及图纸计量','blocked_use':'按面积推价及权威招标版本','status':'open','owner':'','decision':''},
 {'id':'R06','issue':'报告说沿用合同综合单价，审计吊顶191.33与合同191.30不同，位置与做法也须核对','existing_evidence':'F2138-M005 K16/C16; F2145 4.7 G16/D16（以实际原单元格为准）','required_evidence_or_decision':'逐项核对原合同价引用及获批新价，禁止只按编号或名称判等价','blocked_use':'宣称审计所有价格都执行原合同价','status':'open','owner':'','decision':''},
 {'id':'R07','issue':'WPS/旧Word复合文档M007本地antiword无法读取；DWG/GSH6未导出','existing_evidence':'F2138-M007/M002; F2139-M001/M002','required_evidence_or_decision':'原生软件只读导出PDF/Excel并保留父哈希；确认是否与报告/工作簿对应','blocked_use':'该原生正文完整阅读、图纸数量验证；不阻塞存储已有明确事实','status':'open','owner':'','decision':''},
 {'id':'F06','issue':'价表同组备注合并范围、≤规格重叠和10m试验边界待核','existing_evidence':'F3529 p3/p4/p8; supplement-02/scope-candidates.json','required_evidence_or_decision':'逐行核全文、明确合并备注覆盖范围与区间选择；来源写DN70/DN325不自行纠正','blocked_use':'范围完整匹配与自动套价；不阻塞保存原文','status':'open','owner':'','decision':''}]
write_csv(OUT/'missing-evidence.csv',missing)

scope=read('data/gold/framework-086/supplement-02/scope-candidates.json')
price=read('data/gold/framework-086/price-facts.json')
check('all235 scope candidates retain original code set',{r['code'] for r in scope}=={r['code'] for r in price} and len(scope)==235)
check('no invented3.100',not any(r['code']=='3.100' for r in scope))
check('six missing prices remain null',sum(r['unit_price_candidate'] is None for r in scope)==6)
check('all supplements publication disabled',all(not r['publishable'] and not r['business_approved'] for r in scope+comparisons))
expected_pdf_units=sum(byid[r['source_id']].get('pages',0) for r in pilot if r['extension']=='.pdf')+sum(len(read(m['body_extract_path']).get('pages',[])) for m in files)
check('every known pilot PDF page has explicit reading status',sum(r['unit_type']=='page' for r in units)==expected_pdf_units)
check('every inventory file has disposition',all(r['disposition'] and r['body_review_status'] for r in coverage))
summary={'date':'2026-10-04','status':'technical_register_and_supplement_passed; full_reading_and_business_acceptance_pending',
    'global_files':3555,'core_pilot_originals':84,'related_separate_project_originals':11,'archive_parents':4,
    'archive_entries':len(members),'archive_files':len(files),'archive_directories':len(members)-len(files),
    'known_pdf_pages_registered':expected_pdf_units,'known_worksheets_registered':sum(r['unit_type']=='worksheet' for r in units),
    'other_file_or_container_units':sum(r['unit_type']=='file_body_or_container' or r['unit_type']=='file_body' for r in units),
    'member_extraction_statuses':dict(Counter(m['body_extraction_status'] for m in files)),
    'change_lines':9,'framework_scope_candidates':235,'missing_framework_prices':6,'originals_hash_verified':95,'member_hash_verified':25,
    'checks_passed':len(checks),'checks':checks,'t02_full_reading_accepted':False,'g1_passed':False,
    'limitations':['Known pages/sheets all have a state; state coverage is not complete business reading.',
        'Supported member extraction is not human approval; native formats/conversion/signatures remain pending.',
        'Same project bids, versions and archive copies never create independent comparable projects.']}
dump(OUT/'step-02-verification.json',summary)
print(json.dumps({k:v for k,v in summary.items() if k!='checks'},ensure_ascii=False,indent=2))
