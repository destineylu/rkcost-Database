"""Read-only 75-line ordinary-contract human-review package, no submissions."""
import csv,json,sqlite3,hashlib,uuid
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/framework-unit-rate-p0';PACKET=json.loads((ROOT/'runtime/registry/production-readiness/首批合同审核材料.json').read_text(encoding='utf8'))
db=sqlite3.connect('file:'+(ROOT/'runtime/registry/registry.sqlite3').as_posix()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row
records=[];contracts=[]
for packet in PACKET['selected']:
    if not packet['eligible']:continue
    code=packet['codes'][0];checks=[]
    for source in packet['sources']:
        path=Path(source['path']);actual=hashlib.sha256(path.read_bytes()).hexdigest();assert actual==source['sha256'];checks.append({'path':str(path),'sha256':actual,'match':True})
    for check in packet['price_cell_checks']:
        row=dict(db.execute('select * from core_nativeexcelpricecandidate where id=?',(check['candidate_id'].replace('-',''),)).fetchone());quantity=Decimal(row['quantity_raw']);rate=Decimal(row['unit_price_raw']);amount=Decimal(row['amount_raw']);assert (quantity*rate).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)==amount
        records.append({'合同候选编号':code,'候选详情':packet['candidate_url'],'原价格候选ID':str(uuid.UUID(row['id'])),'名称':row['item_name'],'规格':row['specification'],'单位':row['unit'],'原数量':row['quantity_raw'],'原单价':row['unit_price_raw'],'原合价':row['amount_raw'],'精确到分技术核算':'一致；不是业务批准','原始文件':check['path'],'工作表':row['worksheet'],'物理行':row['source_row'],'单元格列映射':row['source_columns'],'来源SHA256':next(s['sha256'] for s in packet['sources'] if s['path']==check['path']),'合同签署及归属':'待授权人员确认','阶段及生效日':'待授权人员确认','税费供料计量':'待授权人员确认','第一审核人及依据':'','第二独立审核人及依据':'','独立发布人及使用范围':'','正式审批状态':'准备材料，未提交、未批准、未发布'})
    contracts.append({'code':code,'title':packet['title'],'candidate_url':packet['candidate_url'],'complete_rows':len(packet['price_cell_checks']),'source_hash_checks':checks,'additional_partial_rows_excluded':len(packet['partial_prices']),'required_business_confirmations':packet['required_business_confirmations']})
assert len(records)==75
with (OUT/'首批75条普通合同价格人工审核准备.csv').open('w',encoding='utf-8-sig',newline='') as stream:
    writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
(OUT/'首批75条普通合同价格人工审核准备.json').write_text(json.dumps({'count':75,'contracts':contracts,'rows':records,'submitted':False,'reviewed':False,'published':False},ensure_ascii=False,indent=2),encoding='utf8')
lines=['# 首批75条普通合同价格：正式人工审核准备材料','本文件、CSV及JSON均是准备材料，不是已提交审批、批准价格或批准结算。填写CSV不回写系统。','|合同候选|完整价格行|未纳入的不完整证据|','|---|---:|---:|']
for item in contracts:lines.append(f"|[{item['code']}]({item['candidate_url']})|{item['complete_rows']}|{item['additional_partial_rows_excluded']}|")
lines+=['','所选全部原件哈希重新核对一致，75行数量×单价精确到分等于原合价。2025-132的24条不完整证据未纳入这75行，需另外确认清单覆盖范围。补充2024-184-01须关联已确认主合同2024-184及明确增减金额。','依次由真实人员确认身份/项目/签署/金额、Excel归属、阶段/生效日、税费/供料/计量，再从既有合同价格界面提交。两位实际人员独立审核，第三人明确发布用途。主数据未确认之前不能为了提交而虚构正式合同。','CSV保留原候选ID、单元格行列、来源SHA256及独立人员待填栏；审核决定必须在原系统由本人登录办理。本轮没有代填审核人或伪造日期。']
(OUT/'05-首批75条普通价格人工审核准备.md').write_text('\n\n'.join(lines)+'\n',encoding='utf8');db.close();print('75 original complete prices and four evidence bundles prepared; no approvals submitted.')
