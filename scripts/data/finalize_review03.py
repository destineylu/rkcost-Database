"""Create an unapproved evidence review packet, never a production price list."""
import bisect
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.stdout.reconfigure(encoding='utf8')
OUT = ROOT/'data/gold/framework-086/supplement-03'
OUT.mkdir(parents=True, exist_ok=True)

def read(path):
    return json.loads((ROOT/path).read_text(encoding='utf8'))

def rows(path):
    with (ROOT/path).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

def dump(path, value):
    (ROOT/path).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf8')

def write_csv(path, values):
    with (ROOT/path).open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f, fieldnames=list(values[0]))
        w.writeheader(); w.writerows(values)

def sha(path):
    h=hashlib.sha256()
    with (ROOT/path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024), b''): h.update(b)
    return h.hexdigest()

# Existing human decisions must not be replaced by a regenerated machine packet.
human_fields=['reviewer_1','reviewer_2','decision','approved_at','owner','corrected_name',
              'corrected_specification','corrected_unit','corrected_price','confirmed_note_scope','authority_evidence']
for path in ['data/gold/framework-086/supplement-03/review.csv', 'docs/data/business-review-03.csv', 'docs/data/missing-evidence.csv']:
    if (ROOT/path).exists() and any(any(r.get(k) for k in human_fields) for r in rows(path)):
        raise ValueError('Create a new revision instead of overwriting human review: '+path)
if (OUT/'row-review.json').exists() and any(r.get('business_approved') for r in read('data/gold/framework-086/supplement-03/row-review.json')):
    raise ValueError('Approved rows require a new packet revision')

checks=[]
def check(name, ok):
    checks.append({'check':name, 'passed':bool(ok)})
    if not ok: raise AssertionError(name)

inventory=read('docs/plans/evidence/inventory.json')
byid={r['id']:r for r in inventory}
pilot=rows('docs/data/pilot-file-register.csv')
for r in pilot: check('original unchanged '+r['source_id'], sha(r['path'])==r['sha256'])
members=[r for r in read('docs/data/archive-members.json') if r['kind']=='file']
for r in members:
    check('member unchanged '+r['member_id'], sha(r['copy_path'])==r['sha256'])
    check('member parent chain '+r['member_id'], r['parent_sha256']==byid[r['parent_source_id']]['sha256'])

facts=read('data/gold/framework-086/price-facts.json')
scopes={r['code']:r for r in read('data/gold/framework-086/supplement-02/scope-candidates.json')}
manifest=read('tmp/review03/quote-row-manifest.json')
check('470 distinct source/code images',len(manifest)==470 and len({(r['source_id'],r['code']) for r in manifest})==470)
check('16 page grids',len(read('tmp/review03/quote-grid-diagnostics.json'))==16)
check('all page row counts agree',all(r['status']=='row_count_agrees' for r in read('tmp/review03/quote-grid-diagnostics.json')))
fields=['code','description','unit','quantity_basis','labor_A','material_B','auxiliary_C','markup_D','unit_price_E','note_visible_in_row']
paired={}
stats={sid:Counter() for sid in ['F3529','F2047']}
for r in manifest:
    sid,code=r['source_id'],r['code']
    ocr_path=f'tmp/review03/quote-ocr/{sid}-{code}.json'
    ocr=read(ocr_path)
    check('row evidence exists '+sid+' '+code,(ROOT/r['image']).is_file() and ocr['width']>0 and ocr['height']>0)
    check('row source fingerprint '+sid+' '+code,r['sha256']==byid[sid]['sha256'])
    values=[[] for _ in fields]
    for line in ocr['lines']:
        grouped={}
        for word in line['words']:
            original_x=(word['x']+word['width']/2)/r['crop_scale']+r['rect_original_pixels'][0]
            col=bisect.bisect_right(r['column_borders_original_pixels'],original_x)-1
            if 0<=col<len(fields): grouped.setdefault(col,[]).append(word)
        for col,words in grouped.items():
            values[col].append(''.join(w['text'] for w in sorted(words,key=lambda w:w['x'])))
    raw={field:'\n'.join(value) or None for field,value in zip(fields,values)}
    # Punctuation normalization is a diagnostic, never a corrected source fact.
    def diagnostic_text(value):
        return unicodedata.normalize('NFKC',value or '').replace(' ','').replace(',','.').replace('、','.')
    code_agrees=diagnostic_text(raw['code'])==code
    previous=next(f for f in facts if f['code']==code)['unit_price_raw']
    price_agrees=previous is not None and diagnostic_text(raw['unit_price_E'])==previous
    stats[sid]['code_ocr_agreement']+=code_agrees
    stats[sid]['price_ocr_agreement']+=price_agrees
    stats[sid]['rows']+=1
    numeric={k:(diagnostic_text(raw[k]) if re.fullmatch(r'\d+\.\d{2}',diagnostic_text(raw[k])) else None)
             for k in ['labor_A','material_B','auxiliary_C','markup_D','unit_price_E']}
    paired.setdefault(code,{})[sid]={
        'source_id':sid,'source_sha256':r['sha256'],'page':r['page'],
        'row_image':r['image'],'row_image_sha256':sha(r['image']),
        'original_pixel_rectangle':r['rect_original_pixels'],
        'original_column_borders':r['column_borders_original_pixels'],
        'ocr_path':ocr_path,'ocr_sha256':sha(ocr_path),
        'page_image':f'tmp/gold/ocr-images/{sid}-p{r["page"]:02}.png',
        'raw_ocr_columns':raw,'numeric_ocr_candidates':numeric,
        'code_alignment':'ocr_agrees_with_expected_code' if code_agrees else 'geometry_only; source_code_visual_review_required',
        'price_ocr_agrees_with_previous_transcription':price_agrees,
        'original_transcription_approved':False,
        'warning':'OCR errors/empty fields and scan seals remain; equal OCR is not version or business approval. Merged notes require the full page.'}

manual={
 '3.146':{'visible_source_text':'墙面开孔（砖墙）（开孔直径100以…）',
          'finding':'可见直径是100；旧范围摘要的120不能继续使用。尾部文字须结合原页，不能将OCR当逐字定稿。'},
 '3.147':{'visible_source_text':'墙面开孔（混凝土墙300mm以下）（开孔直径101以下）',
          'finding':'原扫描可见101，不能自行改成100；归档原行亦须并排复核及业务澄清。'},
 '3.56':{'visible_source_text':'PP-R双活接球阀（DN50）；A29.29，B212.00，C0.00，D48.26，E289.55',
         'finding':'OCR价为289.50，原行可见289.55；保留T01价格候选，不用OCR覆盖。'},
 '3.188':{'visible_source_text':'计日工；工日；1；A450.00，B0.00，C0.00，D90.00，E540.00；9小时',
          'finding':'OCR价为510.00并混入9；原行可见540.00，备注9小时。8/9小时合同冲突仍未解决。'}}

packet=[];review=[]
for f in facts:
    code=f['code'];s=scopes[code];versions=paired[code]
    check('two source versions '+code,set(versions)=={'F3529','F2047'})
    record={'code':code,'name_summary_candidate':s['name_candidate'],
        'specification_summary_candidate':s['specification_candidate'],
        'unit_candidate_from_T01':f['unit_raw'],'unit_price_candidate_from_T01':f['unit_price_raw'],
        'price_stage':'framework_quote_attachment; not actual completed work',
        'versions':versions,'selected_visual_observation':manual.get(code),
        'note_status':'merged_note_scope_requires_full_page_review; no_forward_fill',
        'full_row_reconciliation_status':'pending_original_text_components_note_scope_and_authoritative_version',
        'reviewer_1':None,'reviewer_2':None,'decision':None,'business_approved':False,'publishable':False}
    if code=='3.146':record['specification_summary_candidate']='砖墙开孔；可见原行直径100；尾文与适用范围待复核（替代旧摘要120）'
    if code=='3.147':record['specification_summary_candidate']='混凝土墙300mm以下；原扫描开孔直径101以下；不得擅改100'
    packet.append(record)
    row={'code':code,'name_summary_candidate':s['name_candidate'],'unit_candidate':f['unit_raw'],
         'price_candidate_T01':f['unit_price_raw'],'selected_visual_observation':manual.get(code,{}).get('finding','')}
    for sid in ['F3529','F2047']:
        v=versions[sid]
        row[sid+'_page']=v['page'];row[sid+'_row_image']=v['row_image'];row[sid+'_code_alignment']=v['code_alignment']
        row.update({sid+'_'+k:v['raw_ocr_columns'][k] for k in fields})
    row.update(reviewer_1='',reviewer_2='',decision='',corrected_name='',corrected_specification='',
               corrected_unit='',corrected_price='',confirmed_note_scope='',authority_evidence='',approved_at='')
    review.append(row)
check('235 unique candidate rows',len(packet)==235 and len({r['code'] for r in packet})==235)
check('no fabricated 3.100','3.100' not in paired)
check('six unknown prices retained',{r['code'] for r in packet if r['unit_price_candidate_from_T01'] is None}=={'3.84','3.85','3.86','3.87','3.115','3.145'})
check('no publication or approval',all(not r['publishable'] and not r['business_approved'] and not r['decision'] for r in packet))
dump('data/gold/framework-086/supplement-03/row-review.json',packet)
write_csv('data/gold/framework-086/supplement-03/review.csv',review)
index=['# 框架价表逐行复核入口（T02-B）','',
       '状态：235条候选，两份扫描各235处行定位；尚未逐字/双人业务批准。下列价格只是T01视觉抄录候选，不是可发布价表。OCR不相等不能证明原件版本不同。', '',
       '先在原行图中核对编号，再核名称、单位、规格、费用组成及单价。合并备注必须查看整页确认覆盖边界；截取行内备注为空不能解释为不含任何约束。', '',
       '[填写逐行复核记录](../../data/gold/framework-086/supplement-03/review.csv) · [全部字段及证据指纹](../../data/gold/framework-086/supplement-03/row-review.json) · [问题与签认入口](business-review-03.md)', '',
       '3.146的新摘要已按可见原文由120改为100候选；3.147保留扫描原值101。六个遮挡价格均未知，不用组成公式反推。', '',
       '| 编号 | 名称摘要（待审） | 单位候选 | 单价候选 | 单独价表行/页 | 归档合同价表行/页 |',
       '|---|---|---|---:|---|---|']
for r in packet:
    a,b=r['versions']['F3529'],r['versions']['F2047']
    link=lambda v,k,label:f'[{label}](../../{v[k]})'
    index.append(f'| {r["code"]} | {r["name_summary_candidate"].replace("|","/")} | {r["unit_candidate_from_T01"]} | {r["unit_price_candidate_from_T01"] or "未知"} | '+
                 link(a,'row_image','行图')+' / '+link(a,'page_image',f'p{a["page"]}')+' | '+
                 link(b,'row_image','行图')+' / '+link(b,'page_image',f'p{b["page"]}')+' |')
(ROOT/'docs/data/framework-row-review-03.md').write_text('\n'.join(index)+'\n',encoding='utf8')

observations=[
 {'id':'V06','finding':'单独扫描的三家清标回复p1有单位盖章，并答复已调整矿棉板为阿姆斯壮雅顿/龙骨阿姆斯壮；报告F2197 p14–16的回复栏空白不能代表没有实际回复。',
  'sources':['F2198 p1 第4项','F2199 p1 第3项','F2200 p1 第4项'],'meaning':'支持招标阶段品牌调整及投标人答复；仍不单独证明签署合同附件版本。'},
 {'id':'V07','finding':'首次报价扫描为中泰527760.06、万泰490869.94、中安551162.03；单独回复p2修正价依次479262.97、475385.66、541957.68；F2191两次开标记录有手写签字。',
  'sources':['F2194–F2196 p1','F2198–F2200 p2','F2191 p1/p2'],'meaning':'同一项目不同投标阶段，不是六个成交案例；签字印章观察不代替批准和实际支付证明。'},
 {'id':'V08','finding':'外层招标F2168有18条消防子目，但F2193归档ZIP仅五专业，没有消防清单；原合同五专业亦无独立消防专业。',
  'sources':['F2168 全表','F2193 成员清单','F2144 全表'],'meaning':'消防在何阶段删除/另行实施未确认，不推断为漏项待补价；MVP默认排除该专业自动套价。'},
 {'id':'V09','finding':'F2147两个安全文明施工表中21602.38是同一费用的不同明细口径，不能重复相加；F2146材汇中风口按个而分项长风口按米；F2143配电箱材料标签与分项型号不一致。',
  'sources':['F2147 4.9-1/4.9-1-1','F2146 4.7/主材汇总表','F2143 4.7/主材汇总表'],
  'meaning':'汇总控制量、材料组成和计价主行分层存储；只以明确清单行单位匹配，不混用材料单位或设备型号。'},
 {'id':'V10','finding':'235行的两份扫描已生成470处行定位与列级OCR候选。原表格短行和表头易导致错位，已改为明确页内起点/小节边界，并保留OCR编号不一致状态。',
  'sources':['tmp/review03/quote-grid-diagnostics.json','data/gold/framework-086/supplement-03/row-review.json'],
  'meaning':'行数一致只是完整性检查；OCR同价或同编号不等于全部名称、组成、合并备注、版本逐字一致。'}]
for o in observations:
    o.update(business_approved=False,publishable=False)
dump('docs/data/version-observations-03.json',observations)

missing=rows('docs/data/missing-evidence.csv')
for q in missing:
    if q['id']=='R04':
        if '补证F2198' not in q['existing_evidence']:
            q['existing_evidence']+='；补证F2198 p1第4项/F2199 p1第3项/F2200 p1第4项均盖章答复已调整'
        q['required_evidence_or_decision']='招标阶段品牌调整已有盖章回复；仍需确定签署合同附件对应关系及具体做法优先级，不扩大为全部C座标准'
missing += [
 {'id':'R08','issue':'外层消防18子目与归档五专业范围不同','existing_evidence':'F2168；F2193成员清单；F2144',
  'required_evidence_or_decision':'说明消防是否取消、另包或未进入该合同；提供范围确认记录',
  'blocked_use':'该案例消防自动套价/宣称完整含消防；不阻塞其他五专业结构化与工作台开发','status':'open','owner':'','decision':''},
 {'id':'F07','issue':'开孔3.146旧范围摘要误作120，原行可见100；3.147原扫描写101以下',
  'existing_evidence':'F3529 p7 3.146/3.147 行图；supplement-03',
  'required_evidence_or_decision':'3.146使用原文候选100并复核尾文；双方澄清3.147的101是否实际约定，保留原值',
  'blocked_use':'两条开孔规格自动匹配；不阻塞保留原文和其他子目','status':'open','owner':'','decision':''}]
# Idempotent regeneration of new questions.
missing=list({r['id']:r for r in missing}.values())
write_csv('docs/data/missing-evidence.csv',missing)
write_csv('docs/data/business-review-03.csv',[{'id':q['id'],'issue':q['issue'],'evidence':q['existing_evidence'],
 'required_decision':q['required_evidence_or_decision'],'blocked_use':q['blocked_use'],
 'recommended_current_action':'限制所列用途；保留原文候选，不自动补价/更改版本',
 'reviewer_1':'','reviewer_2':'','decision':'','authority_evidence':'','approved_at':''} for q in missing])

# Actual reading additions, separately from machine extraction and human business sign-off.
body_read={f'F{i}' for i in range(2141,2148)} | {f'F{i}' for i in range(2166,2173)}
visual_read={'F2191','F2194','F2195','F2196','F2198','F2199','F2200'}
log=[]
for sid in sorted(body_read):
    log.append({'source_id':sid,'sha256':byid[sid]['sha256'],'scope':'all extracted worksheets/saved nonempty cells',
                'method':'agent_text_read','limitation':'embedded graphics not reviewed; values not recalculated; not business approval'})
for sid in sorted(visual_read):
    log.append({'source_id':sid,'sha256':byid[sid]['sha256'],'scope':f'all {byid[sid]["pages"]} scan pages',
                'method':'agent_visual_read','limitation':'handwritten names/date not transcribed as verified facts; no contract/settlement authority inference'})
for sid in ['F2047','F3529']:
    log.append({'source_id':sid,'sha256':byid[sid]['sha256'],'scope':'235 row crops / OCR columns; selected four F3529 rows visually read',
                'method':'machine_candidates_plus_selected_visual_read','limitation':'complete verbatim/component/merged-note/version reconciliation still pending'})
dump('docs/data/reading-log-03.json',log)

hash_read={byid[sid]['sha256']:sid for sid in body_read}
coverage=rows('docs/data/coverage-register.csv')
for r in coverage:
    sid=r['source_id']
    if sid in body_read:r['body_review_status']='all_extracted_saved_cell_text_read; graphics_and_business_review_pending'
    elif r['sha256'] in hash_read:r['body_review_status']='byte_identical_saved_cell_read_via_'+hash_read[r['sha256']]+'; graphics_and_business_review_pending'
    elif sid in visual_read:r['body_review_status']='all_scan_pages_visual_read; authority_and_business_review_pending'
    elif sid in {'F2047','F3529'}:r['body_review_status']='235_rows_paired_image_and_ocr_candidates; full_verbatim_reconciliation_and_business_review_pending'
write_csv('docs/data/coverage-register.csv',coverage)
write_csv('docs/data/pilot-file-register.csv',[r for r in coverage if r['pilot_pack']])
units=rows('docs/data/pilot-page-sheet-coverage.csv')
member_byid={m['member_id']:m for m in members}
for u in units:
    sid=u['source_id'];record=byid.get(sid) or member_byid[sid]
    if u['unit_type']=='worksheet' and record['sha256'] in hash_read:
        u['reading_status']='saved_nonempty_cells_text_read'+('' if sid in body_read else '; byte_identical_to_'+hash_read[record['sha256']])
        u['visual_status']='embedded_graphics_not_claimed_reviewed'
    elif sid in visual_read and u['unit_type']=='page':
        u['reading_status']='page_visual_read';u['visual_status']='bid_reply_price_and_seal_fields_read; handwritten_details_not_certified'
    elif sid in {'F2047','F3529'} and u['unit_type']=='page':
        page=int(u['locator']);quote_page=page if sid=='F3529' else page-13
        if 1<=quote_page<=8:
            u['reading_status']='all_row_ocr_columns_extracted; full_verbatim_manual_review_pending'
            u['note']='235 paired row packet available; merged notes remain page-level context.'
write_csv('docs/data/pilot-page-sheet-coverage.csv',units)
check('all business unit states pending',all(u['business_review']=='pending' for u in units))
check('16 distinct unresolved questions',len(missing)==16 and len({r['id'] for r in missing})==16)
result={'date':'2026-10-04','checks':checks,'passed':sum(c['passed'] for c in checks),'failed':0,
 'original_files_rehashed':len(pilot),'member_files_rehashed':len(members),'row_count':235,'row_evidence_count':470,
 'ocr_diagnostics':{sid:dict(c) for sid,c in stats.items()},'open_questions':len(missing),
 'full_original_verbatim_review_complete':False,'G1_passed':False,'publishable_price_count':0,
 'limitation':'Machine completeness and integrity checks do not certify OCR accuracy, version authority, signature validity or prices. No full-library rehash/read claim.'}
dump('docs/data/step-02b-verification.json',result)
print(json.dumps({k:v for k,v in result.items() if k!='checks'},ensure_ascii=False,indent=2))
