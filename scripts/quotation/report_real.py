"""Read back the actual STEP 4 quote; never create human review decisions."""
import hashlib,json,os,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.test import Client,override_settings
from backend.quotation import services
from backend.quotation.models import QuoteDraft
from backend.core.models import PriceDraftRevision
from scripts.authority_service.state import capture
OUT=ROOT/'docs/quotation-mvp'
quote=QuoteDraft.objects.get(pk=sys.argv[1]);result=services.summary(quote)
assert len(result['rows'])==3 and result['total']=='5109.14' and result['complete']
assert capture('registry')==json.loads((OUT/'historical-baseline.json').read_text(encoding='utf-8'))
client=Client();client.force_login(quote.owner)
lines=[]
with override_settings(ALLOWED_HOSTS=['testserver']):
    for row in result['rows']:
        data=row['data'];revision=PriceDraftRevision.objects.get(pk=row['line'].reference_id)
        assert revision.snapshot['real_review']['status']=='HUMAN_CONFIRMED'
        assert revision.snapshot_sha256==data['snapshot_sha256']
        assert data['unit_price']==revision.snapshot['real_review']['fields']['unit_price_raw']['value']
        evidence='/evidence/'+data['row_evidence_id']+'/'
        assert client.get(evidence).status_code==200
        download=client.get(evidence+'download/')
        assert download.status_code==200 and hashlib.sha256(b''.join(download.streaming_content)).hexdigest()==data['source_sha256']
        lines.append({'quote_line_id':str(row['line'].id),'name':data['name'],'unit':data['unit'],
            'quantity':row['quantity_input'],'unit_price':data['unit_price'],'amount':row['amount'],
            'discipline':row['discipline_label'],'reference':data,'evidence_url':'http://127.0.0.1:8765'+evidence})
baseline=json.loads((ROOT/'docs/file-human-review/baseline.json').read_text(encoding='utf-8'))
assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==sha for p,sha in baseline['originals'].items())
assert all(hashlib.sha256((ROOT/'runtime/registry/evidence'/p).read_bytes()).hexdigest()==sha for p,sha in baseline['controlled'].items())
report={'test_project':quote.name,'quote_id':str(quote.id),'owner':quote.owner.username,'building':quote.building,'floor':quote.floor,
    'notes':quote.notes,'created_at':quote.created_at.isoformat(),'version':quote.version,
    'url':f'http://127.0.0.1:8765/quotations/{quote.id}/','lines':lines,'subtotals':result['subtotals'],'grand_total':result['total'],
    'historical_business_data_unchanged':True,'originals_and_evidence_unchanged':True,
    'verification_checks':json.loads((OUT/'verification.json').read_text(encoding='utf-8'))['passed'],
    'limits':['测试工程量，不代表实测或正式报价。','历史单价税/供料/日期等未知条件原样保留。',
        '当前已确认装修子目1条、通风空调25条；暂无已确认拆除和电气单价。','合计只汇总本次选用子目，未另计措施、规费、税费。']}
(OUT/'running-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
text='# STEP 4 — 历史单价引用式报价草稿实际运行\n\n'+f"工程：{quote.name}\n\n[打开报价草稿]({report['url']})\n\n工程量为测试输入；未测量、未审批、未对外提交。历史数据与原始文件未改动。\n\n"
text+='|专业|真实历史子目|候选|单位|本次数量|引用单价|本次金额|原始位置|\n|---|---|---|---|---:|---:|---:|---|\n'
for row in lines:text+=f"|{row['discipline']}|{row['name']}|{row['reference']['candidate_id']}|{row['unit']}|{row['quantity']}|{row['unit_price']}|{row['amount']}|{row['reference']['row_position']}|\n"
text+='\n专业小计：装饰991.40元；通风空调4,117.74元；其余0.00元（未选择子目）。\n\n**合计5,109.14元**。按每行数量×引用单价计算，逐行按分四舍五入后汇总。\n\n'
text+=f"引用修订、价格与来源快照见 running-result.json。每行历史依据可回查原表；引用记录显示当时历史修订及保存人员时间。\n\n{report['verification_checks']}项隔离真实副本检查通过，实际网页完成建立、搜索、三次引用、工程量保存、重开；实际程序再读回金额和三份证据文件指纹。\n\n"
text+='范围：只用当前已确认历史价格。没有拆除和电气可引用价格，不补造。历史阶段为合同清单附件原始价格（候选归属），不能视为最终结算单价；供料、税务、日期仍未知。\n\n待人工检查：适用工艺和单位、本次数量、分类与小计、来源证据和局限；无AI/预测/调价/费用规则/正式结算。\n'
(OUT/'running-result.md').write_text(text,encoding='utf-8')
print(json.dumps({'quote_id':str(quote.id),'lines':len(lines),'total':result['total'],'historical_data_unchanged':True,'source_evidence_verified':3}))
