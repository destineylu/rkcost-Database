"""Read-only warm-search guardrail, not another optimization or scale benchmark."""
import json,os,statistics,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from django.db import connection,reset_queries
from django.test.utils import CaptureQueriesContext
from backend.quotation import services as quotes
from backend.quotation.search_index import ensure_index

actor=get_user_model().objects.get(username='RK');ensure_index(actor)
prior=json.loads((ROOT/'docs/fast-search-rework/after.json').read_text(encoding='utf-8'))
expected={row['case']:row['ids'] for row in prior['results']}
results=[]
for case,query in [('fan_coil','风机盘管'),('wide_26',''),('no_results','不存在的历史子目')]:
    samples=[]
    for _ in range(3):
        reset_queries()
        with CaptureQueriesContext(connection) as sql:
            start=time.perf_counter();rows=quotes.search(actor,query);ms=(time.perf_counter()-start)*1000
        ids=sorted(row['revision_id'] for row in rows)
        assert ids==expected[case],case+' result IDs changed'
        samples.append({'ms':ms,'db_queries':len(sql),'ids':ids})
    result={'case':case,'query':query,'count':len(ids),'ids_identical':True,
            'median_ms':statistics.median(s['ms'] for s in samples),
            'median_db_queries':statistics.median(s['db_queries'] for s in samples),'samples':samples}
    assert result['median_db_queries']<100,case+' N+1 regression'
    results.append(result)
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},ensure_ascii=False))
(ROOT/'docs/t11-completion/performance.json').write_text(json.dumps({'scope':'actual RK warm service search, excludes HTTP/session/template/browser; no business writes','results':results},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
