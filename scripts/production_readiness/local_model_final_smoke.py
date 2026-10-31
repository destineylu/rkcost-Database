import os,json,time,urllib.request
from pathlib import Path
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench';os.environ['WORKBENCH_MODE']='registry'
import django;django.setup()
from backend.analysis.model_runtime import understand,auth_headers,ENDPOINT
from backend.analysis.semantic import embed
text='查询融科中心近两年类似办公区域吊顶工程的历史单价，要求包含材料、人工，比较不同合同的价格。'
intent,meta=understand(text)
assert '吊顶' in intent['query'];assert intent['year_from']=='2025' and intent['year_to']=='2026';assert intent['tax_basis']==''
result={'actual_inference':True,'intent':intent,'meta':meta,'embedding_dimensions':len(embed(['本地模型服务验证：办公区域吊顶'])[0]),'unauthorized_statuses':{}}
for port in (8890,8891):
    try:
        urllib.request.urlopen(f'http://127.0.0.1:{port}/v1/models',timeout=5)
        raise AssertionError('unauthenticated access allowed')
    except urllib.error.HTTPError as exc:result['unauthorized_statuses'][str(port)]=exc.code;assert exc.code in (401,403)
root=Path(__file__).resolve().parents[2];(root/'runtime/registry/full-compliance/local-inference-final.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(result,ensure_ascii=False))
