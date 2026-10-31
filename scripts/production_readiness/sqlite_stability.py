"""Bounded concurrent and crash checks on an isolated backup copy only."""
import sqlite3,json,time,tempfile,subprocess,sys,statistics
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
ROOT=Path(__file__).resolve().parents[2];OUT=ROOT/'runtime/registry/production-readiness'
with tempfile.TemporaryDirectory(prefix='rongke-concurrency-') as temp:
    path=Path(temp)/'isolated.sqlite3';source=sqlite3.connect(OUT/'private-backups/registry-before-readiness.sqlite3');db=sqlite3.connect(path);source.backup(db);source.close()
    original_tables=db.execute("select count(*) from sqlite_master where type='table'").fetchone()[0]
    db.execute('create table readiness_probe (id integer primary key,writer integer,value integer)');db.commit();mode=db.execute('pragma journal_mode').fetchone()[0];db.close()
    def writer(index):
        conn=sqlite3.connect(path,timeout=15);latencies=[]
        try:
            for n in range(20):
                start=time.perf_counter()
                with conn:conn.execute('insert into readiness_probe(writer,value) values(?,?)',(index,n))
                latencies.append(time.perf_counter()-start)
            return latencies
        finally:conn.close()
    def reader(index):
        conn=sqlite3.connect(path,timeout=15)
        try:
            for _ in range(100):conn.execute('select count(*) from quotation_quotedraft').fetchone()
            return 100
        finally:conn.close()
    start=time.perf_counter()
    with ThreadPoolExecutor(max_workers=10) as pool:
        writes=[pool.submit(writer,n) for n in range(6)];reads=[pool.submit(reader,n) for n in range(4)]
        durations=[d for job in writes for d in job.result()];read_count=sum(job.result() for job in reads)
    seconds=time.perf_counter()-start
    blocker=sqlite3.connect(path);blocker.execute('begin immediate');blocker.execute('insert into readiness_probe(writer,value) values(-1,-1)')
    contender=sqlite3.connect(path,timeout=.2);lock_error=None;start=time.perf_counter()
    try:contender.execute('insert into readiness_probe(writer,value) values(-2,-2)');contender.commit()
    except sqlite3.OperationalError as exc:lock_error=str(exc);contender.rollback()
    waited=time.perf_counter()-start;contender.close();blocker.rollback();blocker.close();assert lock_error and 'locked' in lock_error
    # Abrupt exit leaves an uncommitted transaction; SQLite must recover it.
    code="import sqlite3,sys,os;d=sqlite3.connect(sys.argv[1]);d.execute('begin immediate');d.execute('insert into readiness_probe(writer,value) values(-3,-3)');os._exit(23)"
    crashed=subprocess.run([sys.executable,'-c',code,str(path)],capture_output=True);assert crashed.returncode==23
    conn=sqlite3.connect(path);count=conn.execute('select count(*) from readiness_probe').fetchone()[0];assert count==120
    assert conn.execute('select count(*) from readiness_probe where writer<0').fetchone()[0]==0
    integrity=conn.execute('pragma integrity_check').fetchone()[0];foreign=list(conn.execute('pragma foreign_key_check'));conn.close();assert integrity=='ok' and not foreign
    result={'scope':'isolated backup copy; 6 writers x20 atomic inserts, 4 readers x100 queries; no human approval or load certification','journal_mode':mode,'writer_operations':120,'reader_operations':read_count,'successful_writes':count,'seconds':round(seconds,3),'maximum_write_seconds':round(max(durations),3),'p95_write_seconds':round(sorted(durations)[int(len(durations)*.95)-1],3),'intentional_lock_error':lock_error,'intentional_lock_wait_seconds':round(waited,3),'failed_write_not_committed':True,'uncommitted_crash_recovered':True,'restored_integrity':integrity,'foreign_key_violations':len(foreign),'main_database_opened':False,'sqlite_select_for_update_supported':False,'multiuser_production_certified':False}
    (OUT/'sqlite-stability.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8');print(json.dumps(result,ensure_ascii=False))
