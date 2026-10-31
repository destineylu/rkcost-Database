"""Quotation workflow on a disposable copy of actual, human-confirmed data."""
import copy, hashlib, json, os, shutil, sqlite3, sys, tempfile, uuid
from contextlib import closing, ExitStack
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django;django.setup()
from django.conf import settings
from django.core.management import call_command
from django.contrib.auth import get_user_model
from django.db import connections,transaction
from django.test import Client,override_settings
from django.test.utils import setup_test_environment
from backend.quotation import services as quotes
from backend.quotation.models import QuoteDraft
from backend.core.models import PriceDraftRevision
from backend.core.validation import canonical_digest
from backend.pricing.access import authorized_candidate
from backend.pricing.real_loop import save_review
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture
OUT=ROOT/'docs/quotation-mvp';OUT.mkdir(parents=True,exist_ok=True)
checks=[]
def check(name,ok):
    assert ok,name
    checks.append({'check':name,'passed':True});print('PASS: '+name,flush=True)
def blocked(name,func):
    try:func()
    except IngestionError:check(name,True)
    else:check(name,False)
def current(quote):quote.refresh_from_db();return quote.version
def edit_values(quote,values):
    return {str(l.id):{'quantity':values.get(l.reference_snapshot['candidate_id'],''),'discipline':l.discipline} for l in quote.lines.all()}
setup_test_environment();before={m:capture(m) for m in ['registry','demo']}
original_name=connections['default'].settings_dict['NAME']
try:
 with tempfile.TemporaryDirectory(prefix='rk-quote-real-') as folder, ExitStack() as cleanup:
    cleanup.callback(connections.close_all)
    temp=Path(folder)
    with closing(sqlite3.connect(original_name)) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as target:db.backup(target)
    for sub in ['evidence','price-candidates','price-review-batch']:shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    connections.close_all();connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        call_command('migrate','quotation',verbosity=0)
        rk=get_user_model().objects.get(username='RK');client=Client(enforce_csrf_checks=True)
        check('anonymous quote requires login',client.get('/quotations/').status_code==302)
        client.force_login(rk);page=client.get('/quotations/');csrf=client.cookies[settings.CSRF_COOKIE_NAME].value
        quote_count=QuoteDraft.objects.count()
        check('create page and registry navigation render',page.status_code==200 and '报价草稿' in page.content.decode())
        check('CSRF protects creation',client.post('/quotations/',{'name':'隔离验证'}).status_code==403)
        response=client.post('/quotations/',{'csrfmiddlewaretoken':csrf,'name':'A座5层506租区装修恢复（隔离验证）','building':'A座','floor':'5层','notes':'真实价格，测试工程量，不代表业务审批。'})
        check('create quote draft through actual HTTP',response.status_code==302 and QuoteDraft.objects.count()==quote_count+1)
        quote=QuoteDraft.objects.get(name='A座5层506租区装修恢复（隔离验证）');url=f'/quotations/{quote.id}/';add=url+'add/'
        results=quotes.search(rk);bykey={r['candidate_id']:r for r in results}
        check('search only latest real human confirmations',len(results)==26 and all(PriceDraftRevision.objects.get(pk=r['revision_id']).snapshot['real_review']['status']=='HUMAN_CONFIRMED' for r in results))
        check('no pending original gap or excluded price mixed',not {'F2219-BOQ-r35','F2218-BOQ-r10','F2141-BOQ-r9'} & set(bykey))
        for key,term in [('F2218-BOQ-r9','天棚 喷刷'),('F2219-BOQ-r8','风机盘管'),('F2219-BOQ-r9','风管 630mm')]:
            page=client.get(add,{'q':term})
            check('keyword name specification search '+key,page.status_code==200 and key in {r['candidate_id'] for r in page.context['rows']})
            response=client.post(add,{'csrfmiddlewaretoken':csrf,'revision_id':bykey[key]['revision_id'],'version':current(quote),'replace':''})
            check('reference real confirmed revision '+key,response.status_code==302)
        check('missing demolition says no reference without fake result',quotes.search(rk,'拆除吊顶')==[] and quotes.EMPTY in client.get(add,{'profession':'demolition'}).content.decode())
        check('discipline query uses existing source profession',len(quotes.search(rk,profession='decoration'))==1 and len(quotes.search(rk,profession='hvac'))==25)
        page=client.get(url)
        check('missing quantities not silently zero complete',page.status_code==200 and page.context['result']['pending']==3 and not page.context['result']['complete'])
        check('inline search on same quote page', '搜索历史子目' in page.content.decode() and 'quotation.js' in page.content.decode())
        inline=client.get(url,{'fragment':'search','q':'风机盘管'})
        check('inline search returns multiple compact historical rows',inline.status_code==200 and len(inline.context['rows'])==5 and 'quote-search-row' in inline.content.decode())
        check('inline no-result exact message', '当前没有已人工确认的历史价格。' in client.get(url,{'fragment':'search','q':'吊顶拆除'}).content.decode())
        original_line=quote.lines.get(reference_id=bykey['F2218-BOQ-r9']['revision_id'])
        duplicate=client.post(url,{'csrfmiddlewaretoken':csrf,'action':'reference','revision_id':bykey['F2218-BOQ-r9']['revision_id'],'version':current(quote)},HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        check('duplicate AJAX reference returns existing row no duplicate',duplicate.status_code==200 and duplicate.json()['focus_id']==str(original_line.id) and '已经加入' in duplicate.json()['message'] and quote.lines.count()==3)
        blocked('replacement cannot duplicate another historical item',lambda:quotes.reference(rk,quote.id,bykey['F2219-BOQ-r8']['revision_id'],current(quote),str(original_line.id)))
        revisions_before=PriceDraftRevision.objects.count()
        vals={'F2218-BOQ-r9':'20','F2219-BOQ-r8':'6','F2219-BOQ-r9':'10'}
        def form(values):
            data={'csrfmiddlewaretoken':csrf,'version':current(quote),'action':'save'}
            for key,item in edit_values(quote,values).items():data.update({'qty_'+key:item['quantity'],'discipline_'+key:item['discipline']})
            return data
        check('HTTP saves quantities and computes totals',client.post(url,form(vals)).status_code==302)
        auto=client.post(url,form(vals),HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        check('auto-save returns exact server amounts and refreshed subtotals',auto.status_code==200 and sorted(auto.json()['amounts'].values())==['1539.30','2578.44','991.40'] and '5109.14' in auto.json()['totals_html'] and auto.json()['lines_html'] is None)
        check('AJAX save still requires CSRF',client.post(url,{'action':'save','version':current(quote)},HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code==403)
        result=client.get(url).context['result']
        check('real three row amounts exact', [r['amount'] for r in result['rows']]==['991.40','2578.44','1539.30'])
        check('professional and grand sums exact',result['total']=='5109.14' and {r['key']:r['amount'] for r in result['subtotals']}=={'demolition':'0.00','decoration':'991.40','hvac':'4117.74','electrical':'0.00','other':'0.00'})
        def line_state():
            return list(quote.lines.order_by('created_at','id').values('id','reference_id','reference_snapshot','quantity','discipline','created_at'))
        saved_lines=line_state()
        html=client.get(url).content.decode()
        descriptions=[part.split('</details>',1)[0] for part in html.split('<summary>规格 / 工艺详情</summary>')[1:]]
        check('item details contain specification only, source remains accessible',len(descriptions)==3 and all('<p class="quote-spec">' in part and part.count('<p')==1 and '历史数量：' not in part and '未知条件：' not in part for part in descriptions) and '查看历史依据' in html and '引用记录' in html)
        check('each quotation line has a visible named delete button',html.count('class="button secondary compact quote-delete"')==3 and '删除第1行：天棚喷刷涂料新做' in html and html.count('>删除子目</button>')==3)
        new_revision=bykey['F2219-BOQ-r10']['revision_id']
        with transaction.atomic():
            appended=client.post(url,{'csrfmiddlewaretoken':csrf,'action':'reference','revision_id':new_revision,'version':current(quote)},HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            check('inline same-name different-spec reference appends last without changing prior rows',appended.status_code==200 and quote.lines.count()==4 and line_state()[:3]==saved_lines and line_state()[-1]['reference_snapshot']['candidate_id']=='F2219-BOQ-r10' and all(str(l['id']) in appended.json()['lines_html'] for l in saved_lines))
            check('new appended quantity is blank and previous total remains',line_state()[-1]['quantity'] is None and quotes.summary(quote)['total']=='5109.14')
            new_vals={**vals,'F2219-BOQ-r10':'20'}
            saved=client.post(url,form(new_vals),HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            check('new quantity updates exact total while earlier quantities prices and sources persist',saved.status_code==200 and quotes.summary(quote)['total']=='7912.54' and line_state()[:3]==saved_lines and client.get(url).context['result']['rows'][-1]['amount']=='2803.40')
            transaction.set_rollback(True)
        quote.refresh_from_db()
        original_target=str(saved_lines[2]['id']);replace_url=add+'?replace='+original_target
        replacement_page=client.get(add,{'replace':original_target,'q':'风管'})
        check('replace screen identifies original row and offers separate append action',replacement_page.status_code==200 and '替换第3行' in replacement_page.content.decode() and '引用并追加' in replacement_page.content.decode() and '153.93' in replacement_page.content.decode())
        for intent in [None,'append']:
            with transaction.atomic():
                payload={'csrfmiddlewaretoken':csrf,'revision_id':new_revision,'version':current(quote),'replace':original_target}
                if intent:payload['action']=intent
                response=client.post(replace_url,payload)
                check('stale replacement target cannot turn append into replacement '+str(intent),response.status_code==302 and quote.lines.count()==4 and line_state()[:3]==saved_lines and str(line_state()[-1]['reference_id'])==new_revision)
                transaction.set_rollback(True)
            quote.refresh_from_db()
        for target,url_with_target in [('',add),(str(saved_lines[0]['id']),replace_url)]:
            response=client.post(url_with_target,{'csrfmiddlewaretoken':csrf,'action':'replace','revision_id':new_revision,'version':current(quote),'replace':target})
            check('explicit replacement missing or mismatched target rejected '+target,response.status_code==400 and line_state()==saved_lines)
        with transaction.atomic():
            response=client.post(replace_url,{'csrfmiddlewaretoken':csrf,'action':'replace','revision_id':new_revision,'version':current(quote),'replace':original_target})
            after=line_state()
            check('only explicit matching replacement changes target and preserves other lines',response.status_code==302 and len(after)==3 and after[:2]==saved_lines[:2] and after[2]['id']==saved_lines[2]['id'] and str(after[2]['reference_id'])==new_revision and after[2]['quantity']=='10')
            transaction.set_rollback(True)
        quote.refresh_from_db()
        second=Client();second.force_login(rk)
        check('reopened other session identical',second.get(url).context['result']==result)
        check('quote writes do not create historical facts',PriceDraftRevision.objects.count()==revisions_before)
        for row in result['rows']:
            data=row['data'];line=row['line']
            check('snapshot revision and source retained '+data['candidate_id'],str(line.reference_id)==data['revision_id'] and data['unit_price']==bykey[data['candidate_id']]['unit_price'] and data['source_file'] and data['row_position'])
            check('original evidence reachable '+data['candidate_id'],client.get('/evidence/'+data['row_evidence_id']+'/').status_code==200)
            download=client.get('/evidence/'+data['row_evidence_id']+'/download/')
            check('original file fingerprint exact '+data['candidate_id'],download.status_code==200 and hashlib.sha256(b''.join(download.streaming_content)).hexdigest()==data['source_sha256'])
            check('unknown conditions stay unknown '+data['candidate_id'],all(v['state']=='unknown' and v['value'] is None for v in data['context']))
        bad=form(vals);bad['unit_price']='1'
        check('forged editable unit price rejected',client.post(url,bad).status_code==400 and quotes.summary(quote)['total']=='5109.14')
        rejected=client.post(url,bad,HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        check('AJAX failure explains unsaved inputs without technical fields',rejected.status_code==400 and rejected.json()['ok'] is False and '单价不可编辑' in rejected.json()['message'])
        bad=form(vals);bad['qty_'+str(quote.lines.order_by('created_at','id').last().id)]='-1'
        check('invalid row saves no partial edit',client.post(url,bad).status_code==400 and quotes.summary(quote)['total']=='5109.14')
        stale=current(quote)-1
        blocked('stale page does not overwrite',lambda:quotes.edit(rk,quote.id,stale,edit_values(quote,vals)))
        pending=PriceDraftRevision.objects.filter(candidate_key='F2219-BOQ-r35',next_revision__isnull=True).get()
        blocked('direct NEEDS_REVIEW reference denied',lambda:quotes.reference(rk,quote.id,str(pending.id),current(quote)))
        pending=PriceDraftRevision.objects.filter(candidate_key='F2218-BOQ-r10',next_revision__isnull=True).first()
        check('unconfirmed sample really exists',bool(pending))
        blocked('direct unconfirmed reference denied',lambda:quotes.reference(rk,quote.id,str(pending.id),current(quote)))
        quotes.edit(rk,quote.id,current(quote),edit_values(quote,{'F2218-BOQ-r9':'.5','F2219-BOQ-r8':'0','F2219-BOQ-r9':''}))
        check('round half up cents zero and missing distinct', [r['amount'] for r in quotes.summary(quote)['rows']]==['24.79','0.00',None])
        long_quantity='123456789012345678.1234567890'
        quotes.edit(rk,quote.id,current(quote),edit_values(quote,{'F2218-BOQ-r9':long_quantity}))
        check('long decimal survives SQLite without float rounding',quote.lines.get(reference_id=bykey['F2218-BOQ-r9']['revision_id']).quantity==long_quantity)
        check('long decimal amount uses exact multiplication',quotes.summary(quote)['rows'][0]['amount']=='6119753031341975264.58')
        quotes.edit(rk,quote.id,current(quote),edit_values(quote,vals))
        latest=PriceDraftRevision.objects.get(pk=bykey['F2218-BOQ-r9']['revision_id'])
        with transaction.atomic():
            entry=authorized_candidate(rk,'F2218-BOQ-r9');fields=copy.deepcopy(latest.snapshot['real_review']['fields']);fields['name']['state']='needs_review'
            save_review(rk,'F2218-BOQ-r9',{'base_sha256':canonical_digest(entry['packet']),'expected_revision_id':str(latest.id),'idempotency_key':str(uuid.uuid4()),'fields':fields,'unresolved':latest.snapshot['real_review']['unresolved'],'reason':'隔离副本验证报价冻结，不代表生产人工判断。','human_checked':True})
            blocked('superseded confirmation cannot be newly referenced',lambda:quotes.reference(rk,quote.id,str(latest.id),current(quote)))
            frozen=quotes.summary(quote)
            check('historical revision change preserves quote price amount and warning',frozen['total']=='5109.14' and frozen['rows'][0]['data']['unit_price']=='49.57' and frozen['rows'][0]['historical_changed'])
            check('no fallback to older human confirmed price',quotes.search(rk,'天棚 喷刷')==[])
            transaction.set_rollback(True)
        with transaction.atomic():
            entry=authorized_candidate(rk,'F2218-BOQ-r9')
            saved=save_review(rk,'F2218-BOQ-r9',{'base_sha256':canonical_digest(entry['packet']),'expected_revision_id':str(latest.id),'idempotency_key':str(uuid.uuid4()),'fields':copy.deepcopy(latest.snapshot['real_review']['fields']),'unresolved':latest.snapshot['real_review']['unresolved'],'reason':'隔离副本排除验证，非生产决定。','human_checked':True,'disposition':'exclude'})
            blocked('EXCLUDED direct reference denied',lambda:quotes.reference(rk,quote.id,str(saved.id),current(quote)))
            check('EXCLUDED search absent',quotes.search(rk,'天棚 喷刷')==[])
            transaction.set_rollback(True)
        quote.refresh_from_db();first=quote.lines.order_by('created_at','id').first()
        quotes.reference(rk,quote.id,bykey['F2219-BOQ-r13']['revision_id'],current(quote),str(first.id))
        check('replace price from different unit clears quantity',quotes.summary(quote)['rows'][0]['quantity_input']=='' and quotes.summary(quote)['rows'][0]['data']['unit']=='个')
        edits=edit_values(quote,vals);edits[str(first.id)]={'quantity':'2','discipline':'other'};quotes.edit(rk,quote.id,current(quote),edits)
        check('manual profession adjustment changes subtotal only',next(s['amount'] for s in quotes.summary(quote)['subtotals'] if s['key']=='other')=='371.86')
        count=quote.lines.count();before_remove=line_state();before_result=quotes.summary(quote)
        removed=client.post(url,{'csrfmiddlewaretoken':csrf,'action':'remove:'+str(first.id),'version':current(quote)},HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        check('delete button endpoint removes only selected quote line',removed.status_code==200 and quote.lines.count()==count-1 and line_state()==before_remove[1:] and PriceDraftRevision.objects.count()==revisions_before)
        check('delete recalculates subtotal total and survives reopen',quotes.summary(quote)['total']=='4117.74' and '4117.74' in removed.json()['totals_html'] and str(first.id) not in removed.json()['lines_html'] and second.get(url).context['result']['total']=='4117.74')
        other=get_user_model().objects.create_user(username='quote-isolated-test-only')
        blocked('another account cannot edit this quote',lambda:quotes.edit(other,quote.id,current(quote),{}))
        with override_settings(WORKBENCH_MODE='demo'):
            blocked('demo environment cannot search formal prices',lambda:quotes.search(rk))
        check('source business rows unchanged within quote-only workflow',PriceDraftRevision.objects.count()==revisions_before)
finally:
    connections.close_all();connections['default'].settings_dict['NAME']=original_name;settings.DATABASES['default']['NAME']=original_name
check('production core business rows accounts and demo untouched',all(capture(m)==before[m] for m in before))
baseline=json.loads((ROOT/'docs/file-human-review/baseline.json').read_text(encoding='utf-8'))
check('original business documents and controlled evidence unchanged',all(hashlib.sha256(Path(p).read_bytes()).hexdigest()==sha for p,sha in baseline['originals'].items()) and all(hashlib.sha256((ROOT/'runtime/registry/evidence'/p).read_bytes()).hexdigest()==sha for p,sha in baseline['controlled'].items()))
(OUT/'verification.json').write_text(json.dumps({'passed':len(checks),'checks':checks,'production_history_writes':0,'scope':'Disposable real database, actual human-confirmed source prices; test quantities only.'},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'passed':len(checks),'production_history_writes':0}))
