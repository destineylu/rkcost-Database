"""Read-only actual warm-index request timing, IDs and Django SQL origins."""
import argparse,collections,json,os,re,statistics,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from django.db import connection,reset_queries
from django.test.utils import CaptureQueriesContext
from backend.quotation import services as quotes
from backend.quotation.search_index import ensure_index

CASES=[('no_results','不存在的历史子目','',''),('fan_coil','风机盘管','',''),
       ('duct','风管','',''),('wide_26','','',''),('profession','','hvac',''),
       ('stage','','','contract_attachment_candidate')]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('phase',choices=['before','after']);parser.add_argument('--remeasure',action='store_true');args=parser.parse_args()
    out=ROOT/'docs/fast-search-rework';out.mkdir(exist_ok=True)
    target=out/(args.phase+'.json')
    if args.phase=='before' and target.exists() and not args.remeasure:raise SystemExit('Baseline already frozen.')
    actor=get_user_model().objects.get(username='RK');ensure_index(actor)
    results=[]
    for name,q,profession,stage in CASES:
        samples=[];groups=collections.Counter()
        for _ in range(3):
            reset_queries()
            with CaptureQueriesContext(connection) as sql:
                start=time.perf_counter();rows=quotes.search(actor,q,profession,stage);elapsed=(time.perf_counter()-start)*1000
            ids=sorted(r['revision_id'] for r in rows)
            samples.append({'ms':elapsed,'db_queries':len(sql),'ids':ids})
            for event in sql:
                match=re.search(r'(?:FROM|JOIN)\s+"([^"]+)"',event['sql'],re.I)
                groups[match[1] if match else 'other']+=1
        assert all(s['ids']==samples[0]['ids'] for s in samples)
        item={'case':name,'query':q,'profession':profession,'stage':stage,'count':len(ids),'ids':ids,
              'median_ms':statistics.median(s['ms'] for s in samples),
              'median_db_queries':statistics.median(s['db_queries'] for s in samples),
              'sql_origin_counts_3_runs':dict(groups),'samples':samples}
        results.append(item);print(json.dumps({k:v for k,v in item.items() if k not in ['ids','samples']},ensure_ascii=False),flush=True)
    target.write_text(json.dumps({'phase':args.phase,'method':'3 real warm-index runs per case, median, original authoritative validation retained. No business writes.',
        'results':results},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
if __name__=='__main__':main()
