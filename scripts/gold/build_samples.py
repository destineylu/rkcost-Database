"""Build T01 review packs from read-only sources; no product/database/network code.

Run with the bundled Python runtime. JSON amounts retain decimal text, Excel
formula/cache pairs stay separate, and no record is published by this script.
"""
import csv
import hashlib
import json
import sys
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import openpyxl
from docx import Document
from pypdf import PdfReader
from quote_transcription import ROWS

sys.stdout.reconfigure(encoding='utf-8')
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'data/gold'
INDEX = {r['id']:r for r in json.loads((ROOT/'docs/plans/evidence/inventory.json').read_text(encoding='utf-8'))}
REST_IDS = ['F2137','F2140',*[f'F{i}' for i in range(2141,2148)],'F2165']
FRAME_IDS = ['F2047','F3526','F3527','F3528','F3529']
D = Decimal

def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')

def write_csv(path, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        with path.open(encoding='utf-8-sig',newline='') as previous:
            for record in csv.DictReader(previous):
                if any(record.get(key) for key in ('reviewer_1','reviewer_2','decision','decision_evidence','owner')):
                    raise ValueError(f'Review entries exist; do not overwrite: {path}')
    with path.open('w',encoding='utf-8-sig',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def evidence(source, locator):
    return {'source_id':source,'sha256':INDEX[source]['sha256'],'locator':locator}

def text_number(value):
    return None if value is None else str(value)

def decimal_candidate(value):
    if value is None or isinstance(value,bool): return False
    try:
        return D(str(value)).is_finite()
    except Exception:
        return False

def manifest(ids):
    result=[]
    for source in ids:
        indexed=INDEX[source]; path=ROOT/indexed['path']
        before=sha(path)
        if before != indexed['sha256']:
            raise ValueError(f'Original changed since inventory: {source}')
        entry={'source_id':source,'path':indexed['path'],'sha256':before,
               'bytes':path.stat().st_size,'authority':'pending_business_confirmation',
               'source_is_modified':False}
        if path.suffix.lower()=='.pdf': entry['pages']=len(PdfReader(path).pages)
        result.append(entry)
    return result

def sheet_named(workbook, prefix):
    matches=[name for name in workbook.sheetnames if name.startswith(prefix+' ')]
    if len(matches)!=1: raise ValueError((prefix,matches))
    return workbook[matches[0]]

rest_dir=OUT/'restoration'; frame_dir=OUT/'framework-086'
if (OUT/'review-status.json').exists():
    previous=json.loads((OUT/'review-status.json').read_text(encoding='utf-8'))
    if previous.get('g1_passed') or previous.get('business_approved') or previous.get('reviewer_1') or previous.get('reviewer_2'):
        raise ValueError('Business review recorded; regeneration needs a new version directory')
# Preflight every review CSV before any output write.
for review_path in OUT.glob('*/**/*review.csv'):
    with review_path.open(encoding='utf-8-sig',newline='') as stream:
        if any(any(record.get(key) for key in ('reviewer_1','reviewer_2','decision','decision_evidence','owner')) for record in csv.DictReader(stream)):
            raise ValueError(f'Review entries exist; no regeneration: {review_path}')
rest_manifest=manifest(REST_IDS);frame_manifest=manifest(FRAME_IDS)
dump(rest_dir/'source-manifest.json',rest_manifest)
dump(frame_dir/'source-manifest.json',frame_manifest)

prices=[]; workbook_coverage=[]; arithmetic=[]; discipline_sums={}
for source in ['F2141','F2142','F2143','F2145','F2146']:
    path=ROOT/INDEX[source]['path']
    formulas=openpyxl.load_workbook(path,read_only=True,data_only=False)
    cached=openpyxl.load_workbook(path,read_only=True,data_only=True)
    for sheet in formulas:
        workbook_coverage.append({'source_id':source,'worksheet':sheet.title,
            'rows':sheet.max_row,'cols':sheet.max_column,
            'read_status':'prior_full_cell_extract_hash_validated; BOQ_reopened_this_step; business_review_pending',
            'price_table':sheet.title.startswith('4.7 ')})
    sheet=sheet_named(formulas,'4.7'); values=cached[sheet.title]
    for row in range(1,sheet.max_row+1):
        code=values.cell(row,2).value;unit=values.cell(row,5).value
        if not code or not unit or not decimal_candidate(values.cell(row,6).value):
            continue
        raw={}
        for col in range(1,13):
            cell=sheet.cell(row,col);cache=values.cell(row,col)
            if cell.value is not None:
                raw[cell.coordinate]={'value':cell.value,'cached_value':cache.value,
                                     'formula':cell.value if cell.data_type=='f' else None,
                                     'number_format':cell.number_format}
        qty=values.cell(row,6).value;price=values.cell(row,7).value;amount=values.cell(row,8).value
        spec=values.cell(row,4).value or ''
        record={'fact_id':f'{source}-BOQ-r{row}', 'source_id':source,
            'worksheet':sheet.title,'row':row,'code_raw':str(code),
            'name_raw':values.cell(row,3).value,'specification_raw':spec,'unit_raw':str(unit),
            'quantity_raw':text_number(qty),'unit_price_raw':text_number(price),
            'amount_raw':text_number(amount),'stage':'contract_attachment_candidate',
            'pricing_mode':'fixed_total_with_fixed_component_prices',
            'supply_mode':'owner_supplied_explicit' if '甲供' in spec else 'not_confirmed',
            'scope_review':'pending','review_status':'excel_extracted_not_dual_reviewed',
            'business_approved':False,'publishable':False,'raw_cells':raw,
            'evidence':evidence(source,f"'{sheet.title}'!B{row}:L{row}")}
        prices.append(record)
        if price is not None and amount is not None:
            multiplied=(D(str(qty))*D(str(price))).quantize(D('.01'),rounding=ROUND_HALF_UP)
            arithmetic.append({'fact_id':record['fact_id'],'source_amount':str(amount),
                'quantity_times_displayed_unit_price':str(multiplied),
                'difference':str(D(str(amount))-multiplied),
                'meaning':'diagnostic_only; retain source amount; source rounding/precision requires review'})
    controls=sheet_named(cached,'4.6')
    discipline_sums[source]=text_number(controls['C6'].value)
    formulas.close();cached.close()
dump(rest_dir/'price-facts.json',prices)
write_csv(rest_dir/'price-review.csv',[{k:r[k] for k in ['fact_id','source_id','worksheet','row','code_raw','name_raw','unit_raw','quantity_raw','unit_price_raw','amount_raw','supply_mode','review_status','business_approved','publishable']}|{'reviewer_1':'','reviewer_2':'','decision':'','decision_evidence':''} for r in prices])
dump(rest_dir/'worksheet-coverage.json',workbook_coverage)
dump(rest_dir/'line-arithmetic-diagnostics.json',arithmetic)

controls=[]
for source, prefix, coordinates in [
    ('F2144','4.5',['C5','C6','C7','C8','C9','C10','C18','H5']),
    ('F2147','4.4',['C6','C7','C8','C10','C11','C17','C23','G6','G23']),
    ('F2147','4.11',['D5','E5','F5','G5','H5'])]:
    workbook=openpyxl.load_workbook(ROOT/INDEX[source]['path'],read_only=True,data_only=True)
    sheet=sheet_named(workbook,prefix)
    for coordinate in coordinates:
        controls.append({'source_id':source,'worksheet':sheet.title,'cell':coordinate,
                         'value_raw':sheet[coordinate].value,
                         'evidence':evidence(source,f"'{sheet.title}'!{coordinate}"),
                         'business_approved':False})
    workbook.close()
dump(rest_dir/'control-facts.json',controls)

rest_facts=[
    {'name':'project_identity','raw':'融科资讯中心A座9层901-907租区装修恢复工程',
     'evidence':[evidence('F2140','B27'),evidence('F2137','PDF p3 工程概况')],
     'meaning':'正文与审核报告名称一致；南翼清单作为关联候选，不由目录自动批准'},
    {'name':'contract_area_m2','raw':'约1381','evidence':[evidence('F2140','B32')],
     'meaning':'合同范围面积；非核验后归一化造价分母'},
    {'name':'demolition_area_m2','raw':'791.55','evidence':[evidence('F2142','4.7 清单 F8:F9')],
     'meaning':'拆除报价工程量；不能取代合同面积'},
    {'name':'contract_price_including_tax','raw':'475385.66','evidence':[evidence('F2140','B47–B50'),evidence('F2147','4.4 C23')]},
    {'name':'contract_price_excluding_tax','raw':'436133.63','evidence':[evidence('F2140','B49')]},
    {'name':'reported_submission_total','raw':'498825.62','evidence':[evidence('F2137','PDF p2/p6')]},
    {'name':'reported_review_total','raw':'497462.38','evidence':[evidence('F2137','PDF p2/p5/p6')],
     'meaning':'报告记载的审定价，尚未证明双方签认/最终付款'},
    {'name':'reported_change_submission','raw':'23439.96','evidence':[evidence('F2137','PDF p6/p7')]},
    {'name':'reported_change_review','raw':'22076.72','evidence':[evidence('F2137','PDF p6/p7')]},
    {'name':'reported_reduction','raw':'1363.24','evidence':[evidence('F2137','PDF p6/p7')],
     'meaning':'报告正文排印为1.363.24；不静默改写原文，按表格另存明确数值'},
    {'name':'planned_dates','raw':'2022-12-03–2023-03-05；92日历天',
     'evidence':[evidence('F2140','B39–B41')],'meaning':'计划工期，非实际开竣工日期'},
    {'name':'review_report_date','raw':'2024-10-31','evidence':[evidence('F2137','PDF p1/p2')]},
    {'name':'owner_supplied_lamps','raw':'松下灯具甲供；灯盘/筒灯安装价格',
     'evidence':[evidence('F2140','B34'),evidence('F2143','4.7 D13:G14')]},
    {'name':'fixed_total_scope','raw':'合同施工范围内固定总价包干',
     'evidence':[evidence('F2140','B52–B56'),evidence('F2142','4.7 D8:D9')]},
    {'name':'standard_applicability','raw':'走廊/办公区做法有别；以原始图纸、单元验收及特殊说明为准',
     'evidence':[evidence('F2165','B2/B20–B21/B37–B38/B82–B86')],
     'meaning':'仅记录历史附件，未查验现行规范；不能全库默认同做法'}]
for fact in rest_facts: fact.update(business_approved=False,publishable=False,review_status='source_checked_pending_business_review')
dump(rest_dir/'project-facts.json',rest_facts)

framework_prices=[]
for row in ROWS:
    framework_prices.append({'fact_id':'F3529-'+row['code'],**row,
        'source_id':'F3529','stage':'framework_quote_attachment',
        'tax_basis_raw':'不含增值税','quantity_in_quote':'1; quotation basis, not actual work quantity',
        'description_status':'label_for_review is a summary, not complete original specification',
        'review_status':'price_unit_visually_transcribed_not_dual_reviewed' if row['unit_price_raw'] is not None else 'price_obscured_pending_original_review',
        'scope_review':'pending_full_original_description_and_technical_constraints',
        'business_approved':False,'publishable':False,
        'evidence':evidence('F3529',f"PDF p{row['page']} 子目{row['code']} 综合单价/单位列"),
        'related_scan':evidence('F2047',f"PDF p{row['page']+13} 对应页；逐行一致性尚未全部确认")})
dump(frame_dir/'price-facts.json',framework_prices)
write_csv(frame_dir/'price-review.csv',[{k:r[k] for k in ['fact_id','code','page','label_for_review','specification_for_review','unit_raw','unit_price_raw','review_status','business_approved','publishable']}|{'reviewer_1':'','reviewer_2':'','full_description_checked':'','scan_version_checked':'','decision':'','decision_evidence':''} for r in framework_prices])

rules={
    'rule_id':'framework-086-candidate-v1','approved':False,'executable_for_payment':False,
    'candidate_identity':'RK-F-GC-2026-086 from archive path; printed contract number blank',
    'identity_evidence':[evidence('F2047','PDF p3 合同编号/第1条'),evidence('F3526','B1/B11')],
    'validity_candidate':{'from':'2026-09-01','to':'2027-08-31','evidence':[evidence('F2047','PDF p3 1.5'),evidence('F3526','B15')]},
    'scope':{'includes':'ABC座室内给排水/空调水腐蚀管道更换及相关保温阀门',
             'excludes':['租区空调整体更换','消防管道','通风系统'],
             'evidence':[evidence('F2047','PDF p10 施工范围'),evidence('F3528','施工范围')],'business_approved':False},
    'symbols':{'S':'除税分部分项总额，不含计日工','D':'除税计日工总额','P':'除税成品保护费','M':'除税其他措施费','V':'税费'},
    'formula_candidates':[
        {'expression':'S = sum(quantity × printed_ex_VAT_unit_price)','evidence':[evidence('F2047','PDF p13 1.5(1)')]},
        {'expression':'D = day_count × 540.00','evidence':[evidence('F2047','PDF p13 1.5(2)'),evidence('F3529','PDF p8 3.188')]},
        {'expression':'P = S × 0.05','evidence':[evidence('F2047','PDF p13 1.5(3)'),evidence('F3529','PDF p8 四 成品保护费')]},
        {'expression':'M = (S + D) × applicable_band_rate','evidence':[evidence('F2047','PDF p12–p13 1.4'),evidence('F3529','PDF p8–p9 五 其他措施费')]},
        {'expression':'V = (S + D + P + M) × 0.09','evidence':[evidence('F2047','PDF p13 1.5(5)')]},
        {'expression':'T = S + D + P + M + V','evidence':[evidence('F2047','PDF p13 1.5')]}],
    'band_candidates':[
        {'lower_exclusive':'0','upper_inclusive':'10000','rate':'0.15'},
        {'lower_exclusive':'10000','upper_inclusive':'20000','rate':'0.12'},
        {'lower_exclusive':'20000','upper_inclusive':'50000','rate':'0.09'},
        {'lower_exclusive':'50000','upper_inclusive':'100000','rate':'0.07'},
        {'lower_exclusive':'100000','upper_inclusive':None,'rate':'0.05'}],
    'band_evidence':[evidence('F2047','PDF p13 范围及p21–p22费率'),evidence('F3529','PDF p8–p9')],
    'daywork_hours_conflict':{'description':'8','quotation_remark':'9',
        'evidence':[evidence('F2047','PDF p12 1.2'),evidence('F2047','PDF p21 3.188'),evidence('F3527','B7'),evidence('F3529','PDF p8 3.188')]},
    'rounding_policy':None,'zero_base_policy':None,'band_method_approved':False,
    'unit_overhead_20_percent':'Already included in printed E column per header; no extra 20% multiplication.',
    'unit_overhead_evidence':[evidence('F3529','PDF p1 综合费率20%及D/E列标题')],
    'warning':'These are source rule candidates. Contract main text includes measures/tax; attachment formulas add fees. Resolve inclusion/precedence before payment calculation.'}
dump(frame_dir/'rules-candidate.json',rules)

conflicts=[
    {'id':'R01','pack':'restoration','issue':'合同约1381㎡与拆除清单791.55㎡口径不一致',
     'evidence':'F2140 B32；F2142 4.7 F8:F9','blocks':'面积归一化参考及按面积直接推价；不阻塞保存原始合同总价',
     'required_decision':'核图纸/测量及适用范围，说明差异，不擅选一个面积'},
    {'id':'R02','pack':'restoration','issue':'报告正文说变更不计措施费，但审核附件计措施1173.56元',
     'evidence':'F2140 B70；F2137 PDF p5(2)、p7/p8','blocks':'复制变更计价规则、将附件金额解释为已符合合同；不阻塞分别登记报告数值',
     'required_decision':'提供措施费获批依据或更正版本，核对是否其他约定'},
    {'id':'R03','pack':'restoration','issue':'编辑合同签署栏空白，审核报告不能独自证明双方最终签认',
     'evidence':'F2140 B127–B129；F2137 PDF p2/p6','blocks':'发布为已签合同/双方最终结算/实际支付价',
     'required_decision':'确认权威签署合同、结算协议、变更签证及审批链'},
    {'id':'R04','pack':'restoration','issue':'合同附件序号与目录标签不同，清单天花品牌与恢复标准品牌也不同',
     'evidence':'F2140 B119–B121；目录附件2图纸/附件3标准；F2145 4.7 D8；F2165 B86',
     'blocks':'自动认定完整附件关系与品牌等价/范围全覆盖',
     'required_decision':'核合同附件对应关系、具体做法优先级、替代品牌同意记录'},
    {'id':'F01','pack':'framework-086','issue':'同一归档包亦存在8小时/9小时工日冲突',
     'evidence':'F2047 PDF p12 1.2、p21 3.188；F3527 B7；F3529 PDF p8',
     'blocks':'工时转工日及正式计日工计价',
     'required_decision':'双方确认工日定义、零碎工时/加班及记录审核方式'},
    {'id':'F02','pack':'framework-086','issue':'整档取费、零基数、“本次”分组、边界和舍入待签认',
     'evidence':'F2047 PDF p12–p13/p21–p22；F3529 PDF p8–p9',
     'blocks':'正式结算总价和缺项的所谓最低金额',
     'required_decision':'确认整档/累进、任务合并拆分、0元、每项/每费/总额舍入；确认跨档下降'},
    {'id':'F03','pack':'framework-086','issue':'正文固定综合单价含措施及税；附件除税单价另算保护/措施/税',
     'evidence':'F2047 PDF p3 2.1/2.2、p12–p13；F3526 B18/B20',
     'blocks':'正式费用公式发布',
     'required_decision':'确认附件优先及各层已含费用，避免重复加20%/措施/税'},
    {'id':'F04','pack':'framework-086','issue':'价表3.99后为3.101，未见3.100；六行印章遮挡未录价格',
     'evidence':'F3529 PDF p5/p6/p7；F2047 PDF p18',
     'blocks':'六行定价、声称完整已核价表；编号跳号本身不授权生成补行',
     'required_decision':'提供清晰原版或业务逐行核验；确认跳号是原表错误还是遗漏'},
    {'id':'F05','pack':'framework-086','issue':'合同正文编号空白，全部扫描包/附件逐行一致性与权威性待确认',
     'evidence':'F2047 PDF p3编号空白、p7有双方印章但日期空白；路径086；F3526/F3529',
     'blocks':'权威协议版本发布；自动关联真实工单',
     'required_decision':'确认归档包有效签署页、编号、有效期、全部附件版本及真实工单'},
    {'id':'G01','pack':'both','issue':'尚未指定工程/造价双人复核与业务批准责任人',
     'evidence':'T01执行计划；本次机器提取和视觉核对不是双人业务签认',
     'blocks':'G1通过与任何价格/规则生产发布',
     'required_decision':'明确两位复核人员或正式复核及仲裁流程并留下批准依据'}]
for conflict in conflicts:
    conflict.update(status='open',decision=None,decision_evidence=None,owner=None)
dump(OUT/'open-questions.json',conflicts)
for pack in ('restoration','framework-086'):
    write_csv(OUT/pack/'conflict-review.csv',[c for c in conflicts if c['pack'] in (pack,'both')])

def case(identifier, expected, evidence_ids, **extras):
    return {'id':identifier,'expected':expected,'evidence':evidence_ids,
            'business_approved':False,'purpose':'review/test fixture, not payment authorization',**extras}

rest_cases=[
    case('R-C01','475385.66',['F2147 4.4 C6/C8/C17/C23'],
         input={'subitems':'405805.28','measures':'30328.35','tax':'39252.03'},
         calculation='405805.28 + 30328.35 + 39252.03',input_kind='source_recorded'),
    case('R-C02','497462.38',['F2137 PDF p6'],input={'contract':'475385.66','reviewed_change':'22076.72'},
         calculation='475385.66 + 22076.72',input_kind='source_reported'),
    case('R-C03','1363.24',['F2137 PDF p6'],input={'submitted':'498825.62','reviewed':'497462.38'},
         calculation='498825.62 - 497462.38',input_kind='source_reported'),
    case('R-C04','22076.72',['F2137 PDF p7/p8'],input={'subitems':'19080.31','measures':'1173.56','tax':'1822.85'},
         calculation='19080.31 + 1173.56 + 1822.85',input_kind='source_reported_with_rule_conflict_R02'),
    case('R-N01','BLOCK_AREA_UNIT_PRICE',['F2140 B32','F2142 4.7 F8'],input_kind='synthetic_negative',
         input={'request':'按项目总额自动给一个每平方米价格'},reason='面积口径及范围差异未解决'),
    case('R-N02','BLOCK_OWNER_MATERIAL_AS_SUPPLY_AND_INSTALL',['F2143 4.7 D13:G14'],
         input_kind='synthetic_negative',input={'request':'把117.87元/套当灯盘供货安装价'},reason='灯盘甲供'),
    case('R-N03','KEEP_DISTINCT_ITEMS',['F2146 4.7 B8:H11'],input_kind='source_derived_negative',
         input={'code':'030703011002'},reason='同码不同规格及个/米；不能按编码合并'),
    case('R-N04','BLOCK_STATISTICAL_RANGE',['one restoration case'],input_kind='synthetic_negative',
         input={'request':'输出恢复工程市场造价区间'},reason='只有一独立案例且可比口径未核定')]
dump(rest_dir/'reference-cases.json',rest_cases)

# Illustrations use a clearly named, unapproved rounding convention.
def trial(base, daywork):
    base=D(base);daywork=D(daywork);q=lambda n:n.quantize(D('.01'),rounding=ROUND_HALF_UP)
    combined=base+daywork
    if combined<=0: return None
    rate=next(D(band['rate']) for band in rules['band_candidates'] if combined>D(band['lower_exclusive']) and (band['upper_inclusive'] is None or combined<=D(band['upper_inclusive'])))
    protection=q(base*D('.05'));measures=q(combined*rate);tax=q((combined+protection+measures)*D('.09'))
    return {'S':str(base),'D':str(daywork),'rate':str(rate),'P':str(protection),'M':str(measures),'V':str(tax),'total':str(q(combined+protection+measures+tax))}

frame_cases=[]
for identifier, base, daywork in [('F-C01','207.75','0'),('F-C02','0','1080')]:
    result=trial(base,daywork)
    frame_cases.append(case(identifier,result,['F3529 PDF p4 3.50 / p8 3.188','F2047 PDF p12–p13/p21–p22'],
        input_kind='synthetic_illustration_not_real_work_order',
        input={'S':base,'D':daywork,'description':'12.5m PP-R DN20' if identifier=='F-C01' else '2 directly specified workdays; no hours conversion'},
        assumption='whole-band; ROUND_HALF_UP each P/M/V to cents; not approved',production_outcome='BLOCK_RULE_APPROVAL'))
for boundary in ['10000','20000','50000','100000']:
    for delta in ['-0.01','0','0.01']:
        base=D(boundary)+D(delta)
        frame_cases.append(case(f'F-B{boundary}-{delta}',trial(str(base),'0'),['F2047 PDF p13/p21–p22'],
            input_kind='synthetic_boundary',input={'S':str(base),'D':'0'},
            assumption='whole-band; ROUND_HALF_UP each fee to cents; not approved',production_outcome='BLOCK_RULE_APPROVAL'))
for identifier, expected, reason in [
    ('F-N01','BLOCK_DAYWORK_CONVERSION','8h/9h冲突'),
    ('F-N02','BLOCK_MISSING_PRICE','缺项可能改变费用档位，部分试算不能称最低应付款'),
    ('F-N03','BLOCK_DOUBLE_OVERHEAD','综合单价E已包含20%组成费'),
    ('F-N04','BLOCK_OUT_OF_SCOPE','消防管道不在框架范围'),
    ('F-N05','BLOCK_ZERO_BASE','0基数政策未定义'),
    ('F-N06','BLOCK_OBSCURED_PRICE','印章遮挡不得用A+B+C推补E或填0')]:
    frame_cases.append(case(identifier,expected,['rules-candidate.json / open-questions.json'],input_kind='synthetic_negative',reason=reason))
dump(frame_dir/'reference-cases.json',frame_cases)

review={'task':'T01','date':'2026-10-04','status':'technical_review_pack_delivered_business_gate_not_passed',
        'business_approved':False,'g1_passed':False,'reviewer_1':None,'reviewer_2':None,
        'production_publication_allowed':False,
        'source_verification':'hashes matched original inventory before and after extraction',
        'remaining':'dual business review; authority/version; six obscured prices; full framework descriptions/components/scan-row reconciliation; conflict decisions'}
dump(OUT/'review-status.json',review)

page_coverage=[]
visual_scan_pages=set(range(3,14))|{18,21,22}
for source in ('F2047','F3529','F2137'):
    total=next(m['pages'] for m in rest_manifest+frame_manifest if m['source_id']==source)
    for page in range(1,total+1):
        visual=(source=='F2047' and page in visual_scan_pages) or source=='F3529' or (source=='F2137' and page==6)
        textual=source=='F2137' and page<=8
        ocr_path=ROOT/f'tmp/gold/ocr/{source}-p{page:02}.json'
        page_coverage.append({'source_id':source,'page':page,
            'local_ocr':'candidate_available' if ocr_path.exists() else 'not_done',
            'visual_read':'reference_review_with_field_limits' if visual else 'not_full_resolution_reviewed_this_step',
            'text_read':'extracted_text_reviewed' if textual else 'OCR_candidate_not_word_by_word_verified',
            'double_business_review':'pending','original_row_version_reconciliation':'pending',
            'image':f'tmp/gold/ocr-images/{source}-p{page:02}.png',
            'note':'Visual inspection is not complete line/column verification; publication remains blocked.'})
write_csv(OUT/'page-coverage.csv',page_coverage)

verification=[]
def check(name, actual, expected):
    passed=actual==expected
    verification.append({'check':name,'actual':actual,'expected':expected,'passed':passed})
    if not passed: raise AssertionError((name,actual,expected))

check('restoration five discipline controls',str(sum(D(v) for v in discipline_sums.values())),'405805.28')
check('restoration project total',str(D('405805.28')+D('30328.35')+D('39252.03')),'475385.66')
check('restoration review total',str(D('475385.66')+D('22076.72')),'497462.38')
check('restoration reduction',str(D('498825.62')-D('497462.38')),'1363.24')
check('restoration change appendix',str(D('19080.31')+D('1173.56')+D('1822.85')),'22076.72')
check('restoration change tax',str(((D('19080.31')+D('1173.56'))*D('.09')).quantize(D('.01'),rounding=ROUND_HALF_UP)),'1822.85')
check('framework source rows',len(framework_prices),235)
check('framework no invented 3.100',any(r['code']=='3.100' for r in framework_prices),False)
check('framework obscured values left missing',sum(r['unit_price_raw'] is None for r in framework_prices),6)
check('framework PP-R DN20 anchor',next(r['unit_price_raw'] for r in framework_prices if r['code']=='3.50'),'16.62')
check('framework trial hand total',trial('207.75','0')['total'],'271.74')
check('framework daywork illustration',trial('0','1080')['total'],'1353.78')
check('framework boundary at 10000',trial('10000','0')['total'],'13080.00')
check('framework boundary above 10000',trial('10000.01','0')['total'],'12753.01')
check('all facts unpublished',any(r['publishable'] for r in prices+framework_prices),False)
check('no duplicate restoration evidence rows',len({r['fact_id'] for r in prices}),len(prices))
for source in rest_manifest+frame_manifest:
    check('original unchanged '+source['source_id'],sha(ROOT/source['path']),source['sha256'])
summary={'date':'2026-10-04','technical_checks_passed':len(verification),
         'restoration_price_rows':len(prices),'restoration_discipline_counts':dict(Counter(r['source_id'] for r in prices)),
         'framework_price_rows':len(framework_prices),'framework_prices_transcribed':229,
         'framework_missing_price_codes':[r['code'] for r in framework_prices if r['unit_price_raw'] is None],
         'source_files_verified':len(rest_manifest+frame_manifest),
         'restoration_line_amount_differences':[r for r in arithmetic if D(r['difference'])!=0],
         'reference_cases':len(rest_cases)+len(frame_cases),'open_questions':len(conflicts),
         'g1_passed':False,'checks':verification}
dump(OUT/'verification.json',summary)
print(json.dumps({k:v for k,v in summary.items() if k not in ('checks','restoration_line_amount_differences')},ensure_ascii=False,indent=2))
