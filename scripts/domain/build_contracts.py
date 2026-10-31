"""T03 domain contracts and review inputs; no application or price publication."""
import csv
import hashlib
import json
import sys
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
for directory in ['docs/domain','data/domain']:(ROOT/directory).mkdir(parents=True,exist_ok=True)

def read(p):return json.loads((ROOT/p).read_text(encoding='utf8'))
def dump(p,v):
    target=ROOT/p
    if target.exists():
        old=json.loads('\n'.join(s for s in target.read_text(encoding='utf8').splitlines() if not s.startswith('#')))
        existing=old if isinstance(old,list) else [old]
        if any(r.get('business_approved') or r.get('reviewer') or r.get('reviewer_1') or r.get('reviewer_2') or r.get('decision') for r in existing):
            raise ValueError('Create a new version for human-reviewed contract')
    text=json.dumps(v,ensure_ascii=False,indent=2)+'\n'
    if target.suffix=='.yaml':text='# YAML 1.2 using the JSON subset; no additional parser dependency.\n'+text
    target.write_text(text,encoding='utf8')
def write_csv(p,values):
    target=ROOT/p
    if target.exists():
        with target.open(encoding='utf-8-sig',newline='') as f:
            if any(any(r.get(k) for k in ['reviewer_1','reviewer_2','decision','confirmed_value','approved_at']) for r in csv.DictReader(f)):
                raise ValueError('Do not overwrite human review: '+p)
    with target.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(values[0]));w.writeheader();w.writerows(values)
def sha(p):return hashlib.sha256((ROOT/p).read_bytes()).hexdigest()

meta={'version':'T03-draft-v1','date':'2026-10-04','technical_status':'draft; validation report separate',
      'business_approved':False,'reviewer':None,'publication_enabled':False}
business=[('restoration','装修恢复','pilot_reference'),('repair','维修','pilot_framework_draft'),
          ('alteration','装修改造','later'),('procurement','采购供货','later'),('maintenance','周期维保','later')]
professions=[('demolition','拆除'),('decoration','装饰'),('electrical','强电'),('low_voltage','弱电'),
             ('hvac','暖通'),('water','给排水/空调水维修'),('fire','消防（当前隔离）'),('unclassified','待分类')]
families=[
 ('decoration_demolition','原有装饰拆除','demolition',['area_basis','scope_boundary','pricing_mode']),
 ('mep_demolition','机电拆除','demolition',['scope_boundary','pricing_mode','protection_requirement']),
 ('conduit','电气配管','electrical',['material','size_spec','installation_method','supply_mode']),
 ('lighting','灯具安装','electrical',['fixture_type','supply_mode','installation_method','model_reference']),
 ('ceiling_new','新做吊顶','decoration',['material','brand_series','size_spec','thickness_mm','location_type','measurement_basis','supply_mode']),
 ('partition','隔墙','decoration',['material','size_spec','board_layers','thickness_mm','location_type','measurement_basis','supply_mode']),
 ('air_outlet','送回风口','hvac',['size_spec','filter_requirement','measurement_basis','supply_mode']),
 ('system_test','系统检测调试','hvac',['system_scope','test_scope']),
 ('pipe_install','管道安装','water',['material','nominal_diameter','system','connection_method','supply_mode','scope_boundary']),
 ('pipe_demolition','管道拆除','water',['material','nominal_diameter','system','scope_boundary']),
 ('ceiling_restore','吊顶恢复利旧','decoration',['material','reuse_mode','scope_boundary','measurement_basis']),
 ('valve','阀门更换','water',['valve_type','nominal_diameter','connection_method','supply_mode','scope_boundary']),
 ('fitting','管件更换','water',['material','fitting_type','nominal_diameter','scope_boundary']),
 ('penetration','开孔','water',['wall_material','wall_thickness_mm','hole_diameter_mm','scope_boundary']),
 ('insulation','橡塑保温','water',['nominal_diameter','grade','insulation_thickness_mm','measurement_basis','scope_boundary']),
 ('pressure_test','管道打压','water',['test_length_m','test_scope','scope_boundary']),
 ('daywork','计日工','water',['day_definition','labor_scope','no_double_count']),
 ('junction_box','接线盒','electrical',['device_type','installation_method','supply_mode']),
 ('electronic_device','弱电终端/控制设备','low_voltage',['device_type','model_reference','system_scope','supply_mode']),
 ('cable','电线/信号线敷设','electrical',['cable_type','size_spec','installation_method','supply_mode']),
 ('distribution_box','配电箱','electrical',['model_reference','installation_method','supply_mode','system_scope']),
 ('cable_tray','电缆桥架','electrical',['material','size_spec','supply_mode','scope_boundary']),
 ('switch_socket','开关/插座','electrical',['device_type','size_spec','installation_method','supply_mode']),
 ('surface_finish','天棚/墙/柱涂饰','decoration',['location_type','material','coat_spec','measurement_basis','supply_mode']),
 ('window_sill_finish','窗台铝板修复','decoration',['material','coat_spec','scope_boundary','measurement_basis']),
 ('door','门供货安装','decoration',['door_type','size_spec','material','hardware_scope','supply_mode']),
 ('floor_repair','地面修补','decoration',['material','scope_boundary','measurement_basis','location_type']),
 ('flexible_duct','柔性软风管','hvac',['size_spec','material','scope_boundary','supply_mode']),
 ('plenum','静压箱','hvac',['size_spec','scope_boundary','supply_mode']),
 ('flange','法兰供货安装','water',['nominal_diameter','connection_method','material','supply_mode','scope_boundary'])]
taxonomy={**meta,'business_categories':[{'id':i,'label':n,'scope':s} for i,n,s in business],
 'professions':[{'id':i,'label':n} for i,n in professions],
 'work_families':[{'id':i,'label':n,'default_profession_for_suggestions_only':p,'required_for_compatible_match':attrs} for i,n,p,attrs in families],
 'synonyms':[{'terms':['PP-R','PPR'],'canonical':'PP-R','purpose':'recall_only; material confirmation required'},
             {'terms':['灯盘','荧光灯安装'],'canonical':'lighting','purpose':'recall_only; does not infer supply/model'},
             {'terms':['打压','压力试验'],'canonical':'pressure_test','purpose':'recall_only; test scope must match'}],
 'never_equivalent_by_name_only':[['新做吊顶','利旧恢复'],['矿棉板','铝扣板'],['手柄蝶阀','蜗轮蝶阀'],['耐水','防水'],['钢管','PP-R管']],
 'excluded_from_pilot':['annual_service_price_as_single_repair','equipment_procurement_as_installation','fire_in_A9_or_framework','whole_tenant_hvac_replacement'],
 'classification_is_not_price_authority':True}
dump('docs/domain/taxonomy.yaml',taxonomy)

unit_specs=[
 ('m','length','length',['m','米','延米'],'1'),('mm','length','length',['mm','毫米'],'0.001'),('cm','length','length',['cm','厘米'],'0.01'),
 ('m2','area','area',['m2','m²','㎡','平方米'],'1'),('cm2','area','area',['cm2','cm²','平方厘米'],'0.0001'),
 ('m3','volume','volume',['m3','m³','立方米'],'1'),('L','volume','volume',['L','升'],'0.001'),
 ('item','count','single_item',['个'],'1'),('equipment','count','equipment',['台'],'1'),('set','count','assembly_set',['套'],'1'),
 ('door','count','door_assembly',['樘'],'1'),('system','system_scope','system_scope',['系统'],'1'),
 ('job','job_scope','job_scope',['项'],'1'),('workday','labor_day','labor_day',['工日'],'1'),
 ('hour','time','elapsed_time',['h','小时'],'1'),('day','time','elapsed_time',['天','日历天'],'24'),
 ('month','service_period','calendar_month',['月'],'1'),('year','service_period','calendar_year',['年'],'1')]
units={**meta,'normalization':'Unicode NFKC + trim; case-sensitive; no guessing unknown aliases',
 'units':[{'id':i,'dimension':d,'semantic_family':s,'aliases':a,'factor_to_family_base':f} for i,d,s,a,f in unit_specs],
 'conditional_conversions':[
  {'from':'hour','to':'workday','requires':['approved_rule_version','hours_per_workday','time_record_approved'],'issue':'F01'},
  {'from':'length','to':'insulation_volume','requires':['measured_length','actual_outer_diameter','insulation_thickness','approved_geometry_formula','parameter_evidence'],'issue':'DN is not outer diameter'},
  {'from':'count_to_set_or_system','to':'set_or_system','requires':['explicit_scope_or_bill_of_materials','approved_conversion'],'issue':'no automatic item/equipment/set/system equivalence'}],
 'price_conversion':'quantity factors are not unit-price multipliers; unit price conversion uses the reciprocal with preserved precision and approved rounding',
 'quantity_states':['unknown','provided_unconfirmed','confirmed','confirmed_zero','conflicted'],
 'unknown_is_null':True,'zero_requires_reason_and_confirmation':True,
 'negative_allowed_only_with_approved_adjustment':True,'fractional_count_requires_business_confirmation':True,
 'nominal_diameter_is_not_quantity_unit':True,'calendar_year_month_conversion_not_automatic':True}
dump('docs/domain/units.yaml',units)

rule_specs=[
 ('M01','permission','reject','无资料权限不返回该候选或其元数据'),
 ('M02','scope_category','reject','维修/恢复/采购/维保不能因名称类似跨类套价'),
 ('M03','stage','reject','投标/测算/送审不冒充合同/审定/支付；按允许阶段筛选'),
 ('M04','unit','reject','维度或语义族不同不直接换算；m2别名不代表面积口径相同'),
 ('M05','required_attributes','needs_information','必需属性缺失时展示待补，不推断规格和供材'),
 ('M06','attributes_conflict','reject','已知材质/规格/供材/做法/范围不兼容时明确排除'),
 ('M07','agreement_version','reject','框架核算必须单一协议/价格版本、明确有效期及工单归属'),
 ('M08','evidence_review','source_pending_review','未批准字段可复核展示，不能给可用参考价或计价'),
 ('M09','unknown_quantity_or_price','needs_information','量或价未知保持NULL；不计算合价/最低额'),
 ('M10','fixed_total_and_area','scope_limited','包干报价单价只用于原口径观察，不对新面积线性推总价'),
 ('M11','included_costs','needs_information','已含人工/拆除/辅材/20%加成不重复拆算；核包含关系'),
 ('M12','ambiguous_interval','needs_information','≤DN范围/10m边界/100与101开孔规格有歧义时不自动选择'),
 ('M13','single_price_reference','reject','一行只引用一个价格事实版本；多项拆成有单位的子行'),
 ('M14','case_independence','scope_limited','同项目版本、重复副本及投标人不增加独立成交案例'),
 ('M15','rule_approval','rule_pending_review','费用公式和金额舍入未批准时，不形成可批准的结算总额')]
rules={**meta,'decision_precedence':['reject','needs_information','source_pending_review','compatible_candidate'],
 'compatibility_is_separate_from_readiness':True,'candidate_rank_cannot_override_hard_filters':True,
 'rules':[{'id':i,'topic':t,'outcome':o,'description':desc} for i,t,o,desc in rule_specs],
 'reference_report_states':['needs_information','no_comparable_case','source_pending_review','single_case_observation','comparable_references_ready'],
 'settlement_states':['draft','measures_confirmed','pricing_pending','ready_for_review','submitted','returned','approved_frozen','superseded'],
 'fact_states':['extracted_candidate','review_1','review_2','approved_version','published','withdrawn','superseded'],
 'gates':{'reference_numbers':'price/unit/scope/tax/stage/version evidence and required approvals; access check',
         'settlement_approval':'all lines ready + approved quantities + approved fee/rounding rule + no unresolved total-blocking items',
         'business_scope_freeze':'product/engineering/cost responsible reviewers not yet designated'}}
dump('docs/domain/matching-rules.yaml',rules)

# Compact field dictionary: all price-bearing fields need field-level provenance.
dictionary=[]
def fields(entity,specs):
    for name,type_,required,policy,example in specs:
        dictionary.append({'entity':entity,'field':name,'type':type_,'required_when':required,
         'unknown_policy':policy,'evidence_requirement':'field source/value/locator/review; user input retains actor/time/raw text',
         'source_example':example,'validation':'see use-cases.md / matching-rules.yaml','status':'draft'})
fields('request',[
 ('request_id','uuid','save','generated identifier, not document F number','需求B18'),
 ('intent','enum','submit','unknown prompts choice: project reference / line reference / framework draft','需求B5/B7/B18'),
 ('raw_description','text','save','no fabricated fields','需求B18'),
 ('business_category','enum','match','unknown blocks category-specific matching','F2140/F3528'),
 ('site_location','structured','context','building/floor/zone separately nullable; no inheritance','F2140 B27'),
 ('work_family','enum','line_match','unknown asks clarification','F2145 4.7'),
 ('scope_boundary','structured','compatible_match','included/excluded/unknown/conflicted explicit','F2142 D8'),
 ('quantity_value','decimal_string','extension','NULL unknown; signed adjustments constrained','F2138-M005'),
 ('quantity_state','enum','quantity entered','unknown/provided_unconfirmed/confirmed/confirmed_zero/conflicted','F2139-M003'),
 ('unit_raw','text','quantity entered','preserve original; no DN as unit','F2146 E8:E11'),
 ('unit_id','enum','conversion','unknown alias blocks conversion','F2146'),
 ('measurement_basis','enum+text','area/system/job comparison','building/net/projection/repair-area cannot substitute','F2142 D8/F2145 D8'),
 ('attributes','typed_map','family-dependent','each attribute value has state/source; not plain unverified text','F2145 D8/D15'),
 ('work_date','date+state','framework applicability','no use directory year or planned date as actual','F2047 p3/F2140 B39'),
 ('agreement_version_id','uuid','framework draft','NULL cannot bind by directory code086','F2047 p3'),
 ('allowed_price_stages','enum_list','reference','no silently treating tender as executed price','F2191/F2137'),
 ('zero_reason','text','confirmed_zero','mandatory with confirmer','no source default0'),
 ('confirmation_actor_time','reference','field confirmation','system review and user measurement confirmation separate','G01')])
fields('price_fact',[
 ('fact_version_id','uuid','store','new revision for correction; code not global key','F2146 B8:B11'),
 ('case_cluster_id','uuid','index/evaluation','same project versions not independent cases','F2194–F2200'),
 ('source_occurrence_id','uuid','store','dedup content retains distinct occurrence/context','F2137/F2138-M001'),
 ('source_line_locator','text','store','sheet+cell or page+row/rectangle required','F2143 4.7 B13:H13'),
 ('code_raw','text','when present','nullable; preserve leading zeros and missing3.100','F3529/F2146'),
 ('name_raw','text','publish','OCR summary not complete original name','F3529'),
 ('specification_raw','text','publish','NULL unknown; do not correct source101 without versioned decision','F3529 3.147'),
 ('professional_context','enum','match','same code across weak/strong power not equivalent','F2141/F2143'),
 ('business_stage','enum','publish','tender_initial/tender_revised/contract_candidate/change_submitted/audit_opinion/final_approved/paid/frame_quote distinguished','F2191/F2137'),
 ('quantity_basis_kind','enum','store','quote_basis/original_contract_quantity/approved_actual separate','F3529数量1'),
 ('quantity_raw','text','when present','NULL not0; original string preserved','F2142 F8'),
 ('unit_raw_and_id','text+enum','publish','semantic family separate from physical dimension','F2146 E8:E11'),
 ('unit_price_raw','text','when present','NULL for six obscured; no derived fill','F3529 3.84'),
 ('unit_price_decimal','decimal_string','publish','finite; precision retained, rounding at approved layer','F2143 G13'),
 ('amount_raw_and_decimal','text+decimal','when present','source amount and reconstructed diagnostic separate','F2138-M003'),
 ('currency','enum','publish','must be evidenced; not globally default CNY','F3529页头单位元'),
 ('tax_basis','enum','publish','unknown/included/excluded with source; contract gross != line gross','F2047 p3/p13'),
 ('pricing_mode','enum','publish','fixed_total/unit_rate/service_period/not_confirmed','F2140 B52'),
 ('supply_and_service_scope','structured','compatible_match','owner supplied, supply+install, install-only not synonyms','F2143 D13'),
 ('components_raw','map','when present','labor/material/aux/markup kept separate, never extra price facts by default','F3529 A/B/C/D/E'),
 ('included_excluded_scope','structured','publish','merged note boundary evidence required','F3529 p3/p4'),
 ('business_date_and_kind','date+enum','temporal comparison','quotation/contract/work/audit/payment dates distinguished','F2191/F2137'),
 ('authority_version_state','enum','publish','file stamp alone not authoritative for all fields','F2137/F2138-M001'),
 ('field_review_state','map','publish','two reviewers + reason/decision evidence; no AI confidence approval','G01'),
 ('issue_ids','list','store','issues limit declared use; row vs total scope','R02/F01/F07'),
 ('publication_state','enum','retrieval','unapproved/withdrawn excluded from usable price pool','G1')])
fields('evidence',[
 ('source_id','uuid','store','F#### only current registry alias, not future durable ID','inventory.json'),
 ('content_sha256','sha256','store','hash validates bytes, not authority','F2137'),
 ('original_path_and_name','text','store','preserve original business file read-only','inventory.json'),
 ('parent_archive_chain','list','archive member','NULL allowed only for original independent source','F2138-M005'),
 ('locator','structured','field evidence','page/rectangle or sheet/cell plus coordinate basis','supplement-03'),
 ('extraction_method_and_version','text','candidate','manual/OCR/saved-value/formula distinct','Windows.Media.Ocr'),
 ('raw_value_and_normalized_value','structured','field evidence','normalization cannot overwrite original','F3529 3.147'),
 ('controlled_copy_uri','text','product ingestion','tmp is temporary; verify before migration','T02-B验收'),
 ('access_scope','reference','view','deny metadata/crops without source permission','R09'),
 ('review_record_ids','list','publish','actor/time/before/after/reason retained','G01')])
fields('settlement_line',[
 ('line_version_id','uuid','save','new version on edits after submission','T01规则'),
 ('request_item_id','uuid','save','keep raw requested scope','需求B11–B14'),
 ('measurement_record','reference','review','separate quantity confirmation/evidence from price approval','F2139-M003'),
 ('single_price_fact_version_id','uuid','pricing','exactly one; combined jobs split into independent measured rows','F3529'),
 ('measurement_derivation','typed_record','derived quantity','formula+dimensions+parameter provenance; DN never outer diameter','F3529 3.173'),
 ('line_amount','decimal_string','price ready','NULL if quantity/price/scope missing; no misleading total','F04'),
 ('missing_price_request','reference','out_of_list','separate price approval, not a zero-price subitem','R12'),
 ('applicable_rule_version','uuid','fees','approved scope/grouping/bands/rounding; unresolvedF01/F02/F03 block total','F2047 p12–p13'),
 ('readiness_reasons','enum_list','display','quantity confirmed != price complete != settlement approved','T24')])
write_csv('docs/domain/field-dictionary.csv',dictionary)

restoration=read('data/gold/restoration/price-facts.json')
framework=read('data/gold/framework-086/supplement-03/row-review.json')
R={r['fact_id']:r for r in restoration};F={r['code']:r for r in framework}
examples=[
 ('F2142-BOQ-r8','decoration_demolition','demolition',['area_basis','scope_boundary','pricing_mode']),
 ('F2142-BOQ-r9','mep_demolition','demolition',['scope_boundary','pricing_mode']),
 ('F2141-BOQ-r8','conduit','low_voltage',['size_spec','installation_method','supply_mode']),
 ('F2143-BOQ-r13','lighting','electrical',['supply_mode','model_reference']),
 ('F2145-BOQ-r8','ceiling_new','decoration',['brand_series','measurement_basis','location_type']),
 ('F2145-BOQ-r15','partition','decoration',['board_layers','measurement_basis','location_type']),
 ('F2145-BOQ-r16','ceiling_new','decoration',['material','thickness_mm','location_type']),
 ('F2146-BOQ-r8','air_outlet','hvac',['filter_requirement','unit_semantics']),
 ('F2146-BOQ-r9','air_outlet','hvac',['size_spec','unit_semantics']),
 ('F2146-BOQ-r14','system_test','hvac',['system_scope','test_scope']),
 ('3.50','pipe_install','water',['material','nominal_diameter','connection_method','scope_boundary']),
 ('3.49','pipe_install','water',['nominal_diameter','system']),
 ('2.18','pipe_demolition','water',['material','nominal_diameter']),
 ('1.7','ceiling_restore','decoration',['material','reuse_mode']),
 ('3.13','valve','water',['valve_type','connection_method']),
 ('3.84','fitting','water',['price_unknown','nominal_diameter']),
 ('3.146','penetration','water',['hole_diameter_mm','F07']),
 ('3.147','penetration','water',['hole_diameter_mm','F07']),
 ('3.173','insulation','water',['actual_outer_diameter_not_DN','insulation_thickness_mm','volume_measurement']),
 ('3.185','pressure_test','water',['test_scope','test_length_m','F06'])]
walkthroughs=[]
for i,(key,family,profession,focus) in enumerate(examples,1):
    if key in R:
        source=R[key];ev=source['evidence'];unit=source['unit_raw']
        name=source['name_raw'];spec=source['specification_raw'];stage=source['stage']
        text_kind='original_boq_saved_name_and_specification';unit_price=source['unit_price_raw']
    else:
        source=F[key];v=source['versions']['F3529'];ev={'source_id':'F3529','sha256':v['source_sha256'],'locator':f'PDF p{v["page"]} 原编号{key}','row_image':v['row_image']}
        unit=source['unit_candidate_from_T01'];name=source['name_summary_candidate'];spec=source['specification_summary_candidate']
        stage='framework_quote_attachment_candidate';text_kind='visual_summary_candidate_not_verbatim';unit_price=source['unit_price_candidate_from_T01']
    walkthroughs.append({'id':f'T03-S{i:02}','basis':'source_boq_or_quote_walkthrough; not a real submitted work order',
       'source_fact_id':key,'source_text_kind':text_kind,'source_name':name,'source_specification':spec,'source_unit_raw':unit,
       'source_unit_price_candidate':unit_price,'stage':stage,'business_category':'restoration' if key in R else 'repair',
       'work_family_candidate':family,'profession_candidate':profession,'confirmation_focus':focus,'evidence':ev,
       'expected_current_output':'source_pending_review; show evidence and missing conditions; no usable price or settlement total',
       'business_approved':False,'publishable':False})
dump('data/domain/source-walkthroughs.json',walkthroughs)
index=['# 20条源描述走查入口','',
       '这是原清单/价表的描述走查，不是20份真实提报工单。恢复描述取保存值原文；框架描述使用未批准的视觉摘要，完整原文应看行图。全部用于字段与未知条件走查，不发布单价。','',
       '[完整原文/摘要、单位、来源及确认点](../../data/domain/source-walkthroughs.json) · [场景与规则](use-cases.md)','',
       '| 编号 | 来源行 | 名称（框架为摘要） | 工艺候选 | 单位原值 | 要确认的条件 | 原文入口 |',
       '|---|---|---|---|---|---|---|']
for r in walkthroughs:
    e=r['evidence'];link=f'[行图](../../{e["row_image"]})' if e.get('row_image') else '[43条原清单及单元格](../../data/gold/restoration/price-facts.json)'
    index.append(f'| {r["id"]} | {r["source_fact_id"]} | {r["source_name"]} | {r["work_family_candidate"]} | {r["source_unit_raw"]} | '+', '.join(r['confirmation_focus'])+' | '+link+' |')
(ROOT/'docs/domain/source-walkthroughs.md').write_text('\n'.join(index)+'\n',encoding='utf8')

selected=restoration+[F[c] for c in ['3.50','3.49','2.18','1.7','3.161','3.173','3.185']]
rest_family={
 'F2141':dict(zip(range(8,20),['conduit','junction_box','electronic_device','electronic_device','cable','cable','cable','electronic_device','electronic_device','electronic_device','system_test','penetration'])),
 'F2142':{8:'decoration_demolition',9:'mep_demolition'},
 'F2143':dict(zip(range(8,20),['distribution_box','cable_tray','conduit','cable','switch_socket','lighting','lighting','switch_socket','junction_box','system_test','penetration','system_test'])),
 'F2145':dict(zip(range(8,18),['ceiling_new','surface_finish','surface_finish','surface_finish','window_sill_finish','door','door','partition','ceiling_new','floor_repair'])),
 'F2146':dict(zip(range(8,15),['air_outlet','air_outlet','air_outlet','air_outlet','flexible_duct','plenum','system_test']))}
source_profession={'F2141':'low_voltage','F2142':'demolition','F2143':'electrical','F2145':'decoration','F2146':'hvac'}
frame_family={'3.50':'pipe_install','3.49':'pipe_install','2.18':'pipe_demolition','1.7':'ceiling_restore','3.161':'flange','3.173':'insulation','3.185':'pressure_test'}
priority=[]
for i,s in enumerate(selected,1):
    is_rest='fact_id' in s
    if is_rest:
        key=s['fact_id'];ev=s['evidence'];unit=s['unit_raw'];price=s['unit_price_raw'];name=s['name_raw']
    else:
        key='F3529-'+s['code'];v=s['versions']['F3529'];ev={'source_id':'F3529','sha256':v['source_sha256'],'locator':f'PDF p{v["page"]} {s["code"]}'}
        unit=s['unit_candidate_from_T01'];price=s['unit_price_candidate_from_T01'];name=s['name_summary_candidate']
    priority.append({'priority':i,'fact_candidate_id':key,'cluster':'restoration-A9' if is_rest else 'framework-086',
       'profession_candidate':source_profession[s['source_id']] if is_rest else ('decoration' if s['code']=='1.7' else 'water'),
       'work_family_candidate':rest_family[s['source_id']][s['row']] if is_rest else frame_family[s['code']],
       'name_candidate':name,'unit_candidate':unit,'price_candidate':price,'source_id':ev['source_id'],'sha256':ev['sha256'],'locator':ev['locator'],
       'why_selected':'完整43主行覆盖五专业及包干/甲供/重复编码' if is_rest else '清楚定位的七个维修子目；同时覆盖DN/利旧/米与体积/试验范围',
       'remaining_review':'单位/价格/税/规格/范围/阶段/权威版本；框架还需合并备注及规则适用性',
       'usable_for_price_reference':False,'reviewer_1':'','reviewer_2':'','decision':'','approved_at':''})
write_csv('data/domain/review-priority-50.csv',priority)

confirmation=[
 ('C01','首批业务和发起/复核/批准角色','产品/工程/成本','暂按恢复历史参考+限定框架草稿；人员未知','范围冻结'),
 ('C02','每个价格的阶段/权威版本','工程/成本','保留候选和具体阶段，不冒充最终成交','价格发布'),
 ('C03','专业、工艺、供材、做法和测量口径','工程','原文与规范词并存，关键属性缺失需补全','可比性批准'),
 ('C04','单位和条件转换','工程/成本','跨维度不转换；8/9小时和DN外径不得默认','参数/公式发布'),
 ('C05','五十条优先复核记录','工程/成本','本步只选取50候选，可按证据强弱替换，已批准0条','G2数据门槛'),
 ('C06','真实需求走查及独立评测项目','产品/工程','已有20源清单走查，无20真实提报工单；当前仅两簇','T03业务走查/T04评测声明')]
write_csv('docs/domain/request-confirmation-template.csv',[{'id':i,'item':n,'responsible_role':role,'proposed_value':value,
   'blocks':blocks,'confirmed_value':'','reviewer_1':'','reviewer_2':'','decision':'','evidence':'','approved_at':''} for i,n,role,value,blocks in confirmation])
manifest={**meta,'input_files':[{'path':p,'sha256':sha(p)} for p in [
 'docs/plans/evidence/inventory.json','data/gold/restoration/price-facts.json','data/gold/framework-086/supplement-03/row-review.json',
 'data/gold/framework-086/rules-candidate.json','docs/data/missing-evidence.csv']],
 'walkthrough_count':len(walkthroughs),'real_submitted_request_count':0,'review_priority_count':len(priority),'business_approved_price_count':0,
 'independent_source_clusters':['restoration-A9','framework-086'],'field_count':len(dictionary),
 'limitations':['scope freeze pending business confirmation','20 source descriptions are not 20 real work orders','selected50 != approved50','two different-category clusters insufficient for robust same-category holdout; three-way split optional until model training']}
dump('data/domain/build-manifest.json',manifest)
print(json.dumps({'fields':len(dictionary),'units':len(unit_specs),'families':len(families),'source_walkthroughs':len(walkthroughs),'review_candidates':len(priority)},ensure_ascii=False))

