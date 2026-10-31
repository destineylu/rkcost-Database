"""Append technical dispositions to existing Registry evidence; never approve prices."""
import os,sys,json,argparse,re
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
OUT=ROOT/'runtime/registry/data-completion-continued'
ap=argparse.ArgumentParser();ap.add_argument('--apply',action='store_true');args=ap.parse_args()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
if not args.apply:
    from django.conf import settings
    settings.DATABASES['default']['NAME']=ROOT/'tmp/data-completion-continued/rehearsal.sqlite3'
import django;django.setup()
from backend.core.models import Evidence,SourceOccurrence
from backend.ingestion.native_excel_integration import review_roles
from scripts.ingest_native_reorganized_excel import iter_workbook,text,number,sha_file
from types import SimpleNamespace
from django.db import transaction
from backend.ingestion.completion import normalized_path
tag='main' if args.apply else 'rehearsal'
recovery=json.loads((OUT/(tag+'-recovery.json')).read_text(encoding='utf-8'))
bysha={r['sha256']:r for r in recovery['records']};results=[]
for probe in json.loads((OUT/'remaining-deep-probe.json').read_text(encoding='utf-8')):
    path=Path(probe['path']);assert sha_file(path)==probe['sha256']
    run=bysha[probe['sha256']];clues=[];header_count=0;text_rates=[];nonempty_sheets=[]
    for sheet,stream,error in iter_workbook(path):
        if error or stream is None:raise ValueError('read error: '+str(error))
        rates=set()
        for rid,values in stream:
            values=[text(v) for v in values[:120]]
            if any(values) and sheet not in nonempty_sheets:nonempty_sheets.append(sheet)
            roles=review_roles(values,SimpleNamespace(source_sha256=probe['sha256']))
            if roles.get('rate'):
                rates.update(roles['rate']);header_count+=1
            else:
                for c in rates:
                    if c<len(values) and number(values[c]) not in (None,0):
                        clues.append({'sheet':sheet,'row':rid,'column':c+1,'raw_value':values[c]})
            for c,v in enumerate(values):
                if re.search(r'\d+(?:\.\d+)?\s*元\s*[/／]\s*(?:工日|台|件|m²|㎡|小时)',v):
                    text_rates.append({'sheet':sheet,'row':rid,'column':c+1,'raw_text':v})
    names=' '.join(probe['sheets']);first=' '.join(str(x) for x in probe['leading_rows'])
    if run['partial_added']:
        status='RECOVERED_RATE_EVIDENCE_REVIEW';reason='已补提原格价格；组成、税费、频次及合同归属仍待业务确认'
    elif text_rates:
        status='TEXT_RATE_RULE_REVIEW';reason='文本中有按工日等计价条款；适用范围及计量规则需核实，未伪造成清单单价'
    elif clues:
        status='UNRESOLVED_PRICE_LAYOUT';reason='明确价格列存在非零数值，但尚不能安全确定清单行义；保留原格线索'
    elif header_count:
        status='BLANK_OR_ZERO_RATE_TEMPLATE';reason='全工作簿扫描：明确价格列无非零已缓存数值；不填造价格'
    elif re.search(r'移交|疑问|答疑|谈判纪要|样品|相关参数|横道图|点表|检查表|检测记录|风险漏洞|工程量确认|采购确认|清洗记录|材料清单|工程量统计|传感器.*明细|石材.*明细|苗木表|合同履约情况|保费明细|保额更新|使用率计算|设计装修需求|紧急维修服务工作单',path.name+' '+names+' '+first[:200]):
        status='SUPPORTING_NONPRICE_DOCUMENT';reason='原表属于技术、数量、交接或澄清资料；未发现可独立引用的单价列'
    elif nonempty_sheets and all(re.search(r'汇总|总价|措施|税金|规费|封面|扉页|其他项目|服务费|人机费用',s) for s in nonempty_sheets):
        status='SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE';reason='工作表均为汇总、取费或封面类；汇总金额不等同项目单价'
    elif re.search(r'汇总表|最终结算帐目表',first):
        status='SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE';reason='已扫描全表，无明确非零单价列；原文为汇总/结算帐目金额，不把分项总额倒推成单价'
    elif '含税设计费' in first:
        status='SUMMARY_OR_LUMP_SUM_NOT_UNIT_RATE';reason='设计阶段费用为总额证据，无独立工程量和单位价格，不虚设数量1'
    else:
        status='SOURCE_CONTEXT_REVIEW';reason='原生单元格已核查；未能可靠判定为可引用单价，保留来源待集中核查'
    results.append({'sha256':probe['sha256'],'path':probe['path'],'classification':status,'reason':reason,
        'recovered_rows':run['partial_added'],'rate_header_count':header_count,'numeric_rate_clues':clues,
        'text_rate_rules':text_rates,'formula_cache_missing':probe['missing_formula_cache_count'],
        'sheets':probe['sheets'],'original_preview':probe['leading_rows'],'business_approved':False})
added=0
occurrences={(o.asset.sha256,normalized_path(o.original_path)):o for o in SourceOccurrence.objects.select_related('asset')}
with transaction.atomic():
    for r in results:
        occurrence=occurrences.get((r['sha256'],normalized_path(r['path'])))
        assert occurrence is not None
        _,created=Evidence.objects.get_or_create(occurrence=occurrence,key='remaining-excel-native-disposition',extraction_version='REMAINING-EXCEL-NATIVE-20261026-v2',
            defaults={'locator':{'kind':'file'},'locator_raw':r['path'],'extraction_method':'native_cells_technical_disposition','raw_observation':r})
        added+=created
summary={'target_contents':len(results),'counts':dict(Counter(r['classification'] for r in results)),
    'evidence_added':added,'records':results,'business_approval':False,'no_new_ocr':True,'no_remote_model':True}
(OUT/(tag+'-dispositions.json')).write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
if args.apply:
    live=ROOT/'runtime/registry/data-completion/main-coverage.json';rows=json.loads(live.read_text(encoding='utf-8'));mapped={r['sha256']:r for r in results}
    for row in rows:
        if row['sha256'] in mapped:
            r=mapped[row['sha256']];row.update(pending_classification=r['classification'],classification_reason=r['reason'])
    live.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps({k:v for k,v in summary.items() if k!='records'},ensure_ascii=False))
