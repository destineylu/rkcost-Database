"""Search regression on disposable real registry copies and isolated text only.

No generated fixture ever becomes a production confirmation or candidate.
"""
import copy, hashlib, json, os, shutil, sqlite3, sys, tempfile, uuid
from contextlib import closing, ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connections,transaction
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from django.utils import timezone
from backend.quotation import services as quotes,search_index as index
from backend.quotation.models import QuoteDraft
from backend.pricing.history_query import confirmed_records,query_terms
from backend.pricing.access import authorized_candidate
from backend.pricing.real_loop import save_review
from backend.core.models import PriceDraftRevision,SourceGrant
from backend.core.validation import canonical_digest
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture

OUT=ROOT/'docs/fast-search';checks=[]
def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True});print('PASS: '+name,flush=True)
def blocked(name,func):
    try:func()
    except IngestionError:check(name,True)
    else:check(name,False)
def ids(rows):return {r['revision_id'] for r in rows}
def version(quote):quote.refresh_from_db();return quote.version
def review(actor,key,fields,disposition='review'):
    entry=authorized_candidate(actor,key)
    latest=PriceDraftRevision.objects.get(candidate_key=key,next_revision__isnull=True)
    return save_review(actor,key,{'base_sha256':canonical_digest(entry['packet']),
        'expected_revision_id':str(latest.id),'idempotency_key':str(uuid.uuid4()),'fields':fields,
        'unresolved':latest.snapshot['real_review']['unresolved'],
        'reason':'仅隔离副本技术验证，不代表生产业务确认。','human_checked':True,'disposition':disposition})

setup_test_environment();before={m:capture(m) for m in ['registry','demo']}
original_name=connections['default'].settings_dict['NAME']
try:
 with tempfile.TemporaryDirectory(prefix='rk-search-real-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all);temp=Path(folder)
    with closing(sqlite3.connect(original_name)) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    connections.close_all();connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK');records=confirmed_records(rk)
        bykey={r['candidate_id']:r for r in records}
        check('real confirmation sample exists without generated facts',len(records)==26)
        path,meta=index.ensure_index(rk)
        check('projection contains only current real confirmed revision pointers',meta['rows']==len(records))
        namespace=vars(quotes).copy();exec((OUT/'original-search.txt').read_text(encoding='utf-8'),namespace)
        old=namespace['search']
        words=['风机盘管','吊顶','吊顶 拆除','隔墙','石膏板','灯具','插座','风管','空调 风管',
               '天棚','喷刷','FCU-03','fcu-03','630mm','刷油','通风','融科','%','_','"','AND']
        # Same authoritative records, exact old keyword conditions; compare every ID, not counts alone.
        with patch.dict(namespace,confirmed_records=lambda a:records):
            for word in words:
                previous=ids(old(rk,word));current=ids(quotes.search(rk,word))
                if word in ['_','AND']:
                    expected={r['revision_id'] for r in records if word.casefold() in index.document(r,quotes.discipline_for(r),quotes.LABELS[quotes.discipline_for(r)],quotes.STAGES.get(r['stage'],r['stage']))[-1]}
                    check('literal stage keyword remains safe '+word,previous<=current and current==expected)
                else:check('old/new same real match set '+word,previous==current)
        with closing(index.read_projection(path)) as db:
            columns={r[1] for r in db.execute('PRAGMA table_info(documents)')}
            check('projection has no monetary or quantity facts',not {'unit_price','quantity','amount','reference_snapshot'}&columns)
            sql,args=index.query_sql(['风机盘管'])
            plan=' '.join(str(r) for r in db.execute('EXPLAIN QUERY PLAN '+sql,args))
            check('long Chinese keyword uses FTS virtual table', 'VIRTUAL TABLE INDEX' in plan)
            check('two-character keyword uses exact SQL substring',len(index.query_projection(db,['风管']))==4)
            page=index.query_projection(db,['风机盘管'],limit=2)
            rest=index.query_projection(db,['风机盘管'],limit=20,offset=2)
            check('projection pagination has no overlap or lost matches',len(page)==2 and len(page+rest)==5 and len({r[0] for r in page+rest})==5)
        with patch.object(index,'confirmed_records',side_effect=AssertionError('warm index must not scan facts')),patch.object(quotes,'confirmed_records',wraps=confirmed_records) as selective:
            hits=quotes.search(rk,'风机盘管')
            check('warm query validates only matched revisions',len(hits)==5 and len(selective.call_args.kwargs['revision_ids'])==5)
            check('no-result query requests no business records',quotes.search(rk,'无此真实清单子目')==[] and selective.call_args.kwargs['revision_ids']==[])
        check('profession filter remains strict',len(quotes.search(rk,'风机盘管',profession='hvac'))==5 and not quotes.search(rk,'风机盘管',profession='decoration'))
        check('stage keyword and filter use real current fact',len(quotes.search(rk,'合同清单附件',stage='contract_attachment_candidate'))==26 and not quotes.search(rk,stage='settlement'))
        check('name hits rank ahead of specification hits',quotes.search(rk,'风机盘管')[0]['name']=='风机盘管')
        client=Client();client.force_login(rk)
        quote=QuoteDraft.objects.first();url=f'/quotations/{quote.id}/'
        if quote.owner_id!=rk.pk:quote=QuoteDraft.objects.filter(owner=rk).first();url=f'/quotations/{quote.id}/'
        page=client.get(url,{'fragment':'search','q':'风机盘管'})
        check('real quote inline search renders five compact results',page.status_code==200 and len(page.context['rows'])==5 and 'quote-search-row' in page.content.decode())
        check('invalid pagination produces understandable feedback', '搜索页码无效' in client.get(url,{'fragment':'search','q':'风管','offset':'bad'}).content.decode())
        # Bound hydration to 50 and exercise next/previous links without making 51 business facts.
        with patch.object(index,'lookup',return_value=[(r['revision_id'],r['snapshot_sha256']) for r in records]*2):
            page=client.get(url,{'fragment':'search','q':''})
            check('first page bounds validation to 50 and renders next link',page.status_code==200 and page.context['has_next'] and len(page.context['rows'])<=50 and 'offset=50' in page.context['next_url'])
        with closing(sqlite3.connect(path)) as db:
            pointer=bykey['F2218-BOQ-r9']['revision_id']
            db.execute('UPDATE documents SET name=?,full_text=? WHERE revision_id=?',('伪造索引关键词','伪造索引关键词',pointer));db.commit()
        check('projection text cannot impersonate authoritative field',quotes.search(rk,'伪造索引关键词')==[])
        index.ensure_index(rk,force=True)
        pending=PriceDraftRevision.objects.get(candidate_key='F2219-BOQ-r35',next_revision__isnull=True)
        unconfirmed=PriceDraftRevision.objects.filter(candidate_key='F2218-BOQ-r10',next_revision__isnull=True).first()
        # Inject bad index references ONLY in the isolated copy; never change facts to make them searchable.
        with closing(sqlite3.connect(path)) as db:
            for draft in [pending,unconfirmed]:
                db.execute('INSERT INTO documents(revision_id,snapshot_sha256,candidate_id,discipline,stage,name,specification,profession,background,full_text) VALUES (?,?,?,?,?,?,?,?,?,?)',
                    (str(draft.id),draft.snapshot_sha256,draft.candidate_key,'other','unknown','隔离注入待核','', '', '', '隔离注入待核'))
            db.execute("INSERT INTO terms(terms) VALUES ('rebuild')");db.commit()
        check('NEEDS_REVIEW and awaiting price denied even with stale index row',quotes.search(rk,'隔离注入待核')==[])
        with closing(sqlite3.connect(path)) as db:
            db.execute('UPDATE documents SET revision_id=? WHERE candidate_id=?',('invalid-pointer','F2219-BOQ-r8'));db.commit()
        blocked('corrupt pointer returns safe searchable error',lambda:quotes.search(rk,'风机盘管'))
        check('corrupt pointer does not crash inline request', '请重建' in client.get(url,{'fragment':'search','q':'风机盘管'}).content.decode())
        index.ensure_index(rk,force=True)
        # A missing original must be rejected by authoritative verification even while the index is unchanged.
        evidence=authorized_candidate(rk,'F2219-BOQ-r8')['proof']
        asset_path=temp/'evidence'/evidence.occurrence.asset.storage_key
        saved=asset_path.read_bytes();token=index.state_token(rk)
        try:
            asset_path.unlink()
            check('missing source excluded without trusting warm index',index.state_token(rk)==token and quotes.search(rk,'风机盘管')==[])
            blocked('missing source cannot be referenced',lambda:quotes.reference(rk,quote.id,bykey['F2219-BOQ-r8']['revision_id'],version(quote)))
        finally:asset_path.write_bytes(saved)
        check('restored unchanged source can be queried again',len(quotes.search(rk,'风机盘管'))==5)
        with transaction.atomic():
            SourceGrant.objects.filter(user=rk,occurrence=evidence.occurrence).update(revoked_at=timezone.now())
            check('grant revocation invalidates projection and removes inaccessible price',index.state_token(rk)!=token and not quotes.search(rk,'风机盘管'))
            transaction.set_rollback(True)
        check('restored grant rebuilds safely',len(quotes.search(rk,'风机盘管'))==5)
        # Create a quote only in the temporary database using real confirmed prices.
        draft=quotes.create(rk,'搜索安全隔离验证');token=index.state_token(rk)
        for key in ['F2218-BOQ-r9','F2219-BOQ-r8','F2219-BOQ-r9']:
            quotes.reference(rk,draft.id,bykey[key]['revision_id'],version(draft))
        quantities={'F2218-BOQ-r9':'20','F2219-BOQ-r8':'6','F2219-BOQ-r9':'10'}
        quotes.edit(rk,draft.id,version(draft),{str(l.id):{'quantity':quantities[l.reference_snapshot['candidate_id']],'discipline':l.discipline} for l in draft.lines.all()})
        check('quote writes do not rebuild historical projection',index.state_token(rk)==token)
        frozen=list(draft.lines.order_by('created_at','id').values('reference_snapshot'))
        check('verified three historical amounts remain 5109.14',quotes.summary(draft)['total']=='5109.14' and [r['amount'] for r in quotes.summary(draft)['rows']]==['991.40','2578.44','1539.30'])
        original=PriceDraftRevision.objects.get(pk=bykey['F2218-BOQ-r9']['revision_id'])
        fields=copy.deepcopy(original.snapshot['real_review']['fields'])
        with transaction.atomic():
            altered=copy.deepcopy(fields);altered['name']['state']='needs_review'
            review(rk,'F2218-BOQ-r9',altered)
            check('new NEEDS_REVIEW automatically removes old confirmation',not quotes.search(rk,'天棚 喷刷'))
            blocked('superseded revision cannot be newly referenced',lambda:quotes.reference(rk,draft.id,str(original.id),version(draft)))
            new=review(rk,'F2218-BOQ-r9',fields)
            rows=quotes.search(rk,'天棚 喷刷')
            check('new HUMAN_CONFIRMED automatically appears with current ID',len(rows)==1 and rows[0]['revision_id']==str(new.id) and rows[0]['revision_id']!=str(original.id))
            check('new historical revision never changes quotation snapshot',frozen==list(draft.lines.order_by('created_at','id').values('reference_snapshot')) and quotes.summary(draft)['total']=='5109.14')
            review(rk,'F2218-BOQ-r9',fields,'exclude')
            check('new EXCLUDED automatically disappears without fallback',not quotes.search(rk,'天棚 喷刷'))
            transaction.set_rollback(True)
        check('rolled-back isolation revisions rebuild original index',ids(quotes.search(rk,'天棚 喷刷'))=={str(original.id)})
        path.write_bytes(b'disposable damaged index only')
        check('damaged projection rebuilds safely and repeatably',len(quotes.search(rk,'风机盘管'))==5)
        _,meta1=index.ensure_index(rk,force=True);_,meta2=index.ensure_index(rk,force=True)
        check('explicit rebuild is repeatable and writes no facts',meta1['state_token']==meta2['state_token'] and meta1['rows']==meta2['rows']==26)
        with override_settings(WORKBENCH_MODE='demo'):
            blocked('demo cannot participate in formal search',lambda:quotes.search(rk,'风管'))
finally:
    connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production and demo authority rows never changed',all(capture(m)==before[m] for m in before))
(OUT/'search-verification.json').write_text(json.dumps({'passed':len(checks),'checks':checks,
    'scope':'Disposable real registry copy, independent temporary projection; production business writes = 0.'},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_business_writes':0}))
