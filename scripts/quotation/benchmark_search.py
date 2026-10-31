"""Isolated search-size benchmark. Never creates business confirmations.

Scale fixtures are JSON rows in a temporary SQLite database, not Django facts.
The existing quotation search runs unchanged with its confirmed-record provider
replaced by this isolated loader. Real evidence validation is measured separately
and is NOT extrapolated from these scale fixtures.
"""
import argparse, copy, json, os, sqlite3, statistics, sys, tempfile, time
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from backend.quotation import services as quotes
from backend.pricing.history_query import confirmed_records

OUT=ROOT/'docs/fast-search';OUT.mkdir(parents=True,exist_ok=True)
WORDS=['风机盘管','吊顶','吊顶 拆除','隔墙','石膏板','灯具','插座','风管','空调 风管']

def fixture(seed,i):
    # Keep the exact fields consumed by the original quotation matcher/formatter;
    # do not replicate unused review structures or evidence payloads at 50k scale.
    used=['candidate_id','revision_id','revision','snapshot_sha256','project_name','contract_id',
          'profession','stage','source_file','source_sha256','row_evidence_id','row_position',
          'contract_evidence_id','contract_position','confirmed_by','confirmed_at','context','unresolved']
    record={key:copy.deepcopy(seed[key]) for key in used}
    record['prices']=[{'key':p['key'],'value':p['value']} for p in seed['prices']]
    record['unresolved']=[]
    name=['风机盘管','吊顶拆除','隔墙','石膏板','灯具','插座','碳钢风管','普通项目'][i%8]
    record.update(candidate_id=f'BENCH-{i}',revision_id=f'bench-revision-{i}',project_name='隔离性能数据，不是业务事实',
                  profession='通风空调工程' if i%8 in [0,6] else '装饰工程',source_file='隔离/性能测试.xlsx',stage='contract_attachment_candidate')
    for f in record['prices']:
        if f['key']=='name':f['value']=name
        if f['key']=='specification':f['value']='空调 风管 镀锌薄钢板 630mm' if i%8==6 else '原文样式长度验证 '+('测试工艺内容 '*12)
    return record

def run_baseline():
    actor=get_user_model().objects.get(username='RK')
    start=time.perf_counter()
    with CaptureQueriesContext(connection) as sql:
        real=confirmed_records(actor)
    real_build={'rows':len(real),'confirmed_records_ms':(time.perf_counter()-start)*1000,'database_queries':len(sql)}
    assert real
    # Snapshot the original matcher so later production changes cannot change baseline.
    old_source=(ROOT/'backend/quotation/services.py').read_text(encoding='utf-8')
    source=old_source[old_source.index('def search('):old_source.index('\ndef create(')]
    (OUT/'original-search.txt').write_text(source,encoding='utf-8')
    real_profile={}
    def timed_real(user):
        t=time.perf_counter();records=confirmed_records(user)
        real_profile['confirmed_records_ms']=(time.perf_counter()-t)*1000
        return records
    with patch.object(quotes,'confirmed_records',timed_real),CaptureQueriesContext(connection) as sql:
        t=time.perf_counter();matches=quotes.search(actor,'风机盘管');elapsed=(time.perf_counter()-t)*1000
    real_query={'query':'风机盘管','matches':len(matches),'search_ms':elapsed,
                'python_match_and_format_ms':elapsed-real_profile['confirmed_records_ms'],
                'database_queries':len(sql),**real_profile}
    scales=[]
    for count in [100,1000,10000,50000]:
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE bench_input (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            db.executemany('INSERT INTO bench_input VALUES (?,?)',((i,json.dumps(fixture(real[0],i),ensure_ascii=False,default=str)) for i in range(count)))
            db.commit();queries=[]
            def loader(_actor):
                t=time.perf_counter()
                records=[json.loads(row[0]) for row in db.execute('SELECT payload FROM bench_input ORDER BY id')]
                profile['build_ms']=(time.perf_counter()-t)*1000
                return records
            for query in WORDS:
                samples=[]
                for _ in range(3):
                    profile={};trace=[];db.set_trace_callback(trace.append)
                    with patch.object(quotes,'actor_for',lambda a:a),patch.object(quotes,'confirmed_records',loader):
                        t=time.perf_counter();hits=quotes.search(actor,query);elapsed=(time.perf_counter()-t)*1000
                    db.set_trace_callback(None)
                    samples.append({'search_ms':elapsed,'confirmed_records_build_ms':profile['build_ms'],
                                    'python_match_and_format_ms':elapsed-profile['build_ms'],'database_queries':len(trace)})
                queries.append({'query':query,'matches':len(hits),**{key:statistics.median(s[key] for s in samples) for key in samples[0]}})
            scales.append({'rows':count,'queries':queries})
            print(json.dumps({'baseline_rows_completed':count,'example':queries[0]},ensure_ascii=False),flush=True)
    report={'method':'Isolated SQLite JSON fixtures replace only confirmed_records provider; original Python quotation matcher/formatting unchanged. No business rows inserted. Scale build timings exclude business identity/evidence validation, measured separately on actual real data.',
            'sqlite_version':sqlite3.sqlite_version,'real_record_build':real_build,'real_search':real_query,'scales':scales}
    (OUT/'baseline.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'real_record_build':real_build,'real_search':real_query,'scales':[{'rows':s['rows'],'query':s['queries'][0]} for s in scales]},ensure_ascii=False),flush=True)

def run_indexed():
    from backend.quotation import search_index as index
    actor=get_user_model().objects.get(username='RK')
    seeds=confirmed_records(actor);assert seeds
    scales=[]
    for count in [100,1000,10000,50000]:
        with tempfile.TemporaryDirectory(prefix='rk-search-bench-') as directory:
            path=Path(directory)/'text-only.sqlite3'
            records=[fixture(seeds[0],i) for i in range(count)]
            t=time.perf_counter()
            index.create_projection(path,(index.document(r,quotes.discipline_for(r),quotes.LABELS[quotes.discipline_for(r)],quotes.STAGES.get(r['stage'],r['stage'])) for r in records),'isolated-benchmark')
            build_ms=(time.perf_counter()-t)*1000
            with closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE bench_input (revision_id TEXT PRIMARY KEY,payload TEXT)')
                db.executemany('INSERT INTO bench_input VALUES (?,?)',((r['revision_id'],json.dumps(r,ensure_ascii=False,default=str)) for r in records));db.commit()
                del records
                queries=[]
                for query in WORDS:
                    measurements=[]
                    for _ in range(3):
                        trace=[];db.set_trace_callback(trace.append);t=time.perf_counter()
                        hits=index.query_projection(db,query.split());sql_ms=(time.perf_counter()-t)*1000
                        t=time.perf_counter();loaded={}
                        for start in range(0,len(hits),500):
                            ids=[h[0] for h in hits[start:start+500]]
                            loaded.update({row[0]:json.loads(row[1]) for row in db.execute('SELECT revision_id,payload FROM bench_input WHERE revision_id IN ('+','.join('?' for _ in ids)+')',ids)})
                        load_ms=(time.perf_counter()-t)*1000
                        t=time.perf_counter();formatted=[quotes.reference_data(loaded[h[0]]) for h in hits];format_ms=(time.perf_counter()-t)*1000
                        queries_count=len(trace);db.set_trace_callback(None)
                        t=time.perf_counter();page=index.query_projection(db,query.split(),limit=index.PAGE_SIZE);page_ms=(time.perf_counter()-t)*1000
                        measurements.append({'sql_filter_ms':sql_ms,'targeted_record_build_ms':load_ms,'format_ms':format_ms,'search_ms':sql_ms+load_ms+format_ms,'database_queries':queries_count,'page_50_sql_ms':page_ms})
                    queries.append({'query':query,'matches':len(formatted),'page_matches':len(page),**{k:statistics.median(m[k] for m in measurements) for k in measurements[0]}})
                plan={query:db.execute('EXPLAIN QUERY PLAN '+index.query_sql(query.split(),limit=50)[0],index.query_sql(query.split(),limit=50)[1]).fetchall() for query in ['风机盘管','风管','空调 风管']}
            baseline=json.loads((OUT/'baseline.json').read_text(encoding='utf-8'))
            old=next(s for s in baseline['scales'] if s['rows']==count)
            assert {q['query']:q['matches'] for q in queries}=={q['query']:q['matches'] for q in old['queries']}
            scales.append({'rows':count,'index_build_ms':build_ms,'queries':queries,'query_plans':plan})
            print(json.dumps({'indexed_rows_completed':count,'index_build_ms':build_ms,'example':queries[0]},ensure_ascii=False),flush=True)
    real=[]
    for query in ['风机盘管','风管','不存在的历史子目']:
        samples=[]
        for _ in range(3):
            with CaptureQueriesContext(connection) as sql:
                t=time.perf_counter();hits=quotes.search(actor,query);elapsed=(time.perf_counter()-t)*1000
            samples.append({'search_ms':elapsed,'business_database_queries':len(sql)})
        real.append({'query':query,'matches':len(hits),**{k:statistics.median(s[k] for s in samples) for k in samples[0]}})
    report={'method':'Same isolated SQLite JSON fixtures and complete matching results as baseline; no business facts. SQL filtering + matched JSON hydration + original price formatting measured. Real business validation reported separately. Page-of-50 SQL timings are NOT full request timings.',
            'sqlite_version':sqlite3.sqlite_version,'scales':scales,'real_search':real}
    (OUT/'indexed-benchmark.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'real_search':real},ensure_ascii=False))

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['baseline','indexed'],default='baseline');args=parser.parse_args()
    if args.mode=='indexed':run_indexed()
    else:
        if (OUT/'baseline.json').exists():raise SystemExit('Baseline already frozen; use --mode indexed. Do not overwrite original measurements.')
        run_baseline()
