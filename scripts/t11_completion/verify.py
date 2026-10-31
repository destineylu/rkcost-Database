"""T11 gaps only: actual HTTP isolation and write responsibility, disposable real copy."""
import copy,hashlib,json,os,shutil,sqlite3,sys,tempfile,uuid
from contextlib import closing,ExitStack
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
from django.urls import resolve,Resolver404
from django.utils import timezone
from backend.core.models import SourceGrant,Evidence,PriceDraftRevision,AuditEvent
from backend.quotation import services as quotes,search_index as index
from backend.quotation.models import QuoteDraft,QuoteLine
from backend.pricing.history_query import confirmed_records
from backend.ingestion.storage import IngestionError
from scripts.authority_service.state import capture

OUT=ROOT/'docs/t11-completion';OUT.mkdir(exist_ok=True);checks=[];matrix=[]
def check(name,ok):
    checks.append({'check':name,'passed':bool(ok)});print(('PASS: ' if ok else 'FAIL: ')+name,flush=True)
def blocked(name,call):
    try:call()
    except IngestionError:check(name,True)
    else:check(name,False)
def body(response):
    if response.streaming:
        data=b''.join(response.streaming_content);response.close();return data
    return response.content
def pair(label,path,expected=200,params=None):
    allowed=a.get(path,params or {});denied=b.get(path,params or {})
    data=body(allowed);hidden=body(denied)
    check(label+' A allowed B denied HTTP',allowed.status_code==expected and denied.status_code==404)
    check(label+' denial does not disclose source or price',b'429.74' not in hidden and target['project_name'].encode() not in hidden)
    matrix.append({'operation':label,'USER-A':allowed.status_code,'USER-B':denied.status_code})
    return data
def own_state(q):
    q.refresh_from_db();return {'version':q.version,'lines':list(q.lines.order_by('created_at','id').values())}
def event_for(q,version):
    return AuditEvent.objects.filter(entity_type='QuoteDraft',entity_id=q.id,expected_version=version-1).first()

setup_test_environment();production={m:capture(m) for m in ['registry','demo']}
original=connections['default'].settings_dict['NAME'];failure=None
try:
 with tempfile.TemporaryDirectory(prefix='rk-t11-') as folder,ExitStack() as cleanup:
    cleanup.callback(connections.close_all);temp=Path(folder)
    with closing(sqlite3.connect(original)) as db,closing(sqlite3.connect(temp/'registry.sqlite3')) as dest:db.backup(dest)
    for sub in ['evidence','price-candidates','price-review-batch','ocr-images']:
        if (settings.WORKBENCH_ROOT/sub).exists():shutil.copytree(settings.WORKBENCH_ROOT/sub,temp/sub)
    connections.close_all();connections['default'].settings_dict['NAME']=temp/'registry.sqlite3';settings.DATABASES['default']['NAME']=temp/'registry.sqlite3'
    with override_settings(WORKBENCH_ROOT=temp,ALLOWED_HOSTS=['testserver','127.0.0.1']):
        rk=get_user_model().objects.get(username='RK')
        ua=get_user_model().objects.create_user(username='USER-A-T11-isolated')
        ub=get_user_model().objects.create_user(username='USER-B-T11-isolated')
        for grant in SourceGrant.objects.filter(user=rk,revoked_at__isnull=True):
            SourceGrant.objects.create(user=ua,occurrence_id=grant.occurrence_id,can_review=False)
        a=Client(enforce_csrf_checks=True);b=Client(enforce_csrf_checks=True)
        a.force_login(ua);b.force_login(ub);a.get('/quotations/');b.get('/quotations/')
        ca=a.cookies[settings.CSRF_COOKIE_NAME].value;cb=b.cookies[settings.CSRF_COOKIE_NAME].value
        anon=Client(enforce_csrf_checks=True)
        target=next(r for r in quotes.search(ua,'风机盘管') if r['candidate_id']=='F2219-BOQ-r8')
        draft=PriceDraftRevision.objects.get(pk=target['revision_id'])
        proof=Evidence.objects.select_related('occurrence__asset').get(pk=target['row_evidence_id'])
        quote=quotes.create(ua,'T11真实资料隔离报价');own_b=quotes.create(ub,'T11无来源授权报价')
        url=f'/quotations/{quote.id}/';burl=f'/quotations/{own_b.id}/'
        def post(client,where,data,csrf=None):
            return client.post(where,{'csrfmiddlewaretoken':csrf or (ca if client is a else cb),**data},HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        check('A quotation inline search returns authorized five',len(a.get(url,{'fragment':'search','q':'风机盘管'}).context['rows'])==5)
        empty=b.get(burl,{'fragment':'search','q':'风机盘管'})
        check('B own quotation search no authorized prices',empty.status_code==200 and empty.context['rows']==[] and target['candidate_id'].encode() not in empty.content)
        matrix.append({'operation':'historical search','USER-A':'5 authorized','USER-B':'0 / no disclosure'})
        check('direct price revision service ignores guessed known id for B',confirmed_records(ub,revision_ids=[target['revision_id']])==[])
        pair('association revision direct',f'/documents/{draft.association_id}/')
        pair('candidate direct',f'/price-candidates/{target["candidate_id"]}/')
        pair('candidate revision history',f'/price-candidates/{target["candidate_id"]}/history/')
        pair('Evidence text',f'/evidence/{proof.id}/')
        downloaded=pair('original Excel download',f'/evidence/{proof.id}/download/')
        check('download actual source hash',hashlib.sha256(downloaded).hexdigest()==proof.occurrence.asset.sha256)
        pair('Evidence hostile storage/path parameters',f'/evidence/{proof.id}/',params={'storage_key':proof.occurrence.asset.storage_key,'path':str(ROOT/'runtime/registry/evidence'),'occurrence_id':str(proof.occurrence_id)})
        ocr=Evidence.objects.filter(extraction_method='local_ocr_candidate').first()
        check('real OCR page and row source available',ocr is not None)
        pair('PDF original download',f'/evidence/{ocr.id}/download/')
        png=pair('PDF page',f'/evidence/{ocr.id}/page/',params={'page':'1'})
        check('PDF actual rendered page',png.startswith(b'\x89PNG'))
        rowpng=pair('derived row preview',f'/evidence/{ocr.id}/row/')
        check('derived actual row PNG',rowpng.startswith(b'\x89PNG'))
        pair('contract authority direct',f'/contracts/{draft.association.contract_id}/')
        for path in [url,f'/evidence/{proof.id}/',f'/evidence/{proof.id}/download/',f'/price-candidates/{target["candidate_id"]}/']:
            check('anonymous requires login '+path,anon.get(path).status_code==302)
        check('foreign origin and missing CSRF creation denied',a.post('/quotations/',{'name':'forged'}).status_code==403 and
              a.post('/quotations/',{'name':'forged','csrfmiddlewaretoken':ca},HTTP_ORIGIN='https://foreign.invalid').status_code==403)
        check('non-loopback denied',a.get(url,REMOTE_ADDR='192.0.2.1').status_code==403)
        check('source and price reads private no-store',a.get(f'/evidence/{proof.id}/')['Cache-Control']=='no-store, private')
        not_exposed=[]
        for label,path in [('price revision URL',f'/price-revisions/{draft.id}/'),('occurrence URL',f'/source-occurrences/{proof.occurrence_id}/'),
                           ('asset URL',f'/source-assets/{proof.occurrence.asset_id}/'),('storage key URL','/'+proof.occurrence.asset.storage_key),
                           ('runtime file URL','/runtime/registry/evidence/'+proof.occurrence.asset.storage_key),('derived storage URL','/ocr-images/any.png')]:
            try:resolve(path)
            except Resolver404:not_exposed.append(label);check(label+' NOT EXPOSED',True)
            else:check(label+' unexpectedly exposed',False)
        response=post(a,url,{'action':'reference','version':quote.version,'revision_id':target['revision_id']})
        check('A actual HTTP reference allowed',response.status_code==200 and response.json()['ok'])
        line=quote.lines.get();snapshot=copy.deepcopy(line.reference_snapshot)
        pair('quote owner read',url)
        check('B quotation list excludes A quote',quote.name.encode() not in b.get('/quotations/').content)
        for label,path,payload in [
            ('edit A quote',url,{'action':'save','version':quote.version,'qty_'+str(line.id):'7','discipline_'+str(line.id):'hvac'}),
            ('delete A line',url,{'action':'remove:'+str(line.id),'version':quote.version}),
            ('append to A quote',url,{'action':'reference','revision_id':target['revision_id'],'version':quote.version}),
            ('replace A line',url+'add/?replace='+str(line.id),{'action':'replace','replace':str(line.id),'revision_id':target['revision_id'],'version':quote.version})]:
            state=own_state(quote);events=AuditEvent.objects.count()
            denied=post(b,path,payload)
            check('HTTP IDOR '+label,denied.status_code==404 and own_state(quote)==state and AuditEvent.objects.count()==events)
        matrix.append({'operation':'quote line actions via parent quote','USER-A':'ALLOW','USER-B':'DENY / 404'})
        for label,path,payload in [
            ('foreign line removal',burl,{'action':'remove:'+str(line.id),'version':own_b.version}),
            ('foreign line save',burl,{'action':'save','version':own_b.version,'qty_'+str(line.id):'99','discipline_'+str(line.id):'hvac'}),
            ('foreign replacement target',burl+'add/?replace='+str(line.id),{'action':'replace','replace':str(line.id),'revision_id':target['revision_id'],'version':own_b.version}),
            ('known foreign price reference',burl,{'action':'reference','revision_id':target['revision_id'],'version':own_b.version})]:
            before=own_state(own_b);foreign=own_state(quote);events=AuditEvent.objects.count()
            denied=post(b,path,payload)
            check('HTTP direct parameter '+label,denied.status_code==400 and own_state(own_b)==before and own_state(quote)==foreign and AuditEvent.objects.count()==events)
        matrix.append({'operation':'historical reference to own quotation','USER-A':'ALLOW','USER-B':'DENY / 400'})
        # Deliberately poison B's own index with A's valid row; current DB authority must reject it.
        path,meta=index.ensure_index(ub);document=index.document(confirmed_records(ua,revision_ids=[draft.id])[0],'hvac',quotes.LABELS['hvac'],quotes.STAGES[target['stage']])
        path.unlink();index.create_projection(path,[document],index.state_token(ub))
        check('polluted B FTS cannot disclose A facts',b.get(burl,{'fragment':'search','q':'风机盘管'}).context['rows']==[])
        # Preserve an A index with the pre-revocation token and text, rather than relying on rebuild.
        apath,_=index.ensure_index(ua);saved_projection=apath.read_bytes()
        grant=SourceGrant.objects.get(user=ua,occurrence=proof.occurrence);grant.revoked_at=timezone.now();grant.save()
        apath.write_bytes(saved_projection)
        with closing(sqlite3.connect(apath)) as db:
            metadata=json.loads(db.execute('SELECT value FROM metadata').fetchone()[0]);metadata['state_token']=index.state_token(ua)
            db.execute('UPDATE metadata SET value=?',(json.dumps(metadata),));db.commit()
        check('stale A FTS cannot bypass revoked grant',a.get(url,{'fragment':'search','q':'风机盘管'}).context['rows']==[])
        for route in [f'/evidence/{proof.id}/',f'/evidence/{proof.id}/download/',f'/price-candidates/{target["candidate_id"]}/',f'/documents/{draft.association_id}/']:
            check('revoked A HTTP denied '+route,a.get(route).status_code==404)
        before=own_state(quote);events=AuditEvent.objects.count()
        denied=post(a,url,{'action':'reference','version':before['version'],'revision_id':target['revision_id']})
        check('search then revoke then HTTP reference denied without write',denied.status_code==400 and own_state(quote)==before and AuditEvent.objects.count()==events)
        line.refresh_from_db();check('revocation keeps frozen reference snapshot and owned quote',line.reference_snapshot==snapshot and a.get(url).status_code==200)
        SourceGrant.objects.filter(user=ua,occurrence=ocr.occurrence).update(revoked_at=timezone.now())
        for suffix in ['/','/download/','/page/','/row/']:
            check('PDF grant revocation immediate '+suffix,a.get(f'/evidence/{ocr.id}'+suffix).status_code==404)
        ua.is_active=False;ua.save(update_fields=['is_active'])
        blocked('stale active actor cannot search when disabled',lambda:quotes.search(ua))
        check('disabled authenticated session loses access',a.get(url).status_code==302)
        ua.is_active=True;ua.save(update_fields=['is_active']);a.force_login(ua)
        grant.revoked_at=None;grant.save();a.get('/quotations/');ca=a.cookies[settings.CSRF_COOKIE_NAME].value
        # Existing human-review receipts are independent of quote drafts.
        human=list(PriceDraftRevision.objects.filter(request__operation='human_review'))
        check('every real human revision has actor time audit fingerprint',all(AuditEvent.objects.filter(entity_type='PriceDraftRevision',entity_id=d.id,actor_id=d.actor_id,
            operation='price.real_loop.human_review',payload__state=d.snapshot['real_review']['status'],payload__snapshot_sha256=d.snapshot_sha256).exists() for d in human) and len(human)>0)
        states=sorted({d.snapshot['real_review']['status'] for d in human})
        # Inspect one receipt for every actual quotation mutation; failure is the minimal audit gap.
        quote.refresh_from_db();created=AuditEvent.objects.filter(entity_type='QuoteDraft',entity_id=quote.id,operation='quotation.create').first()
        check('quote creation has owner actor and audit receipt',bool(created and created.actor_id==ua.id and created.payload.get('after',{}).get('version')==1))
        referenced=event_for(quote,quote.version)
        check('quote reference receipt stores exact history and before after',bool(referenced and referenced.actor_id==ua.id and referenced.payload.get('after',{}).get('lines',[{}])[0].get('reference_snapshot')==snapshot))
        initial=own_state(quote)
        response=post(a,url,{'action':'save','version':initial['version'],'qty_'+str(line.id):'6','discipline_'+str(line.id):'hvac'})
        quote.refresh_from_db();receipt=event_for(quote,quote.version)
        check('quote quantity HTTP save remains correct',response.status_code==200 and quotes.summary(quote)['total']=='2578.44')
        check('quote edit receipt retains actor time old and new quantity',bool(receipt and receipt.actor_id==ua.id and receipt.created_at and receipt.payload['before']['lines'][0]['quantity'] is None and receipt.payload['after']['lines'][0]['quantity']=='6'))
        alternative=next(r for r in quotes.search(ua,'风管') if r['candidate_id']=='F2219-BOQ-r9')
        quote.refresh_from_db()
        replaced=post(a,url+'add/?replace='+str(line.id),{'action':'replace','replace':str(line.id),'version':quote.version,'revision_id':alternative['revision_id']})
        quote.refresh_from_db();receipt=event_for(quote,quote.version)
        check('replace audit preserves both historical snapshots',replaced.status_code==302 and bool(receipt and receipt.payload['before']['lines'][0]['reference_snapshot']==snapshot and receipt.payload['after']['lines'][0]['reference_snapshot']['revision_id']==alternative['revision_id']))
        # Audit failure must roll back the quote write, rather than merely logging best-effort.
        state=own_state(quote)
        with patch.object(AuditEvent.objects,'create',side_effect=RuntimeError('isolated audit failure')):
            try:quotes.remove(ua,quote.id,state['version'],line.id)
            except RuntimeError:rolled_back=True
            else:rolled_back=False
        check('audit failure atomically rolls back business mutation',rolled_back and own_state(quote)==state)
        if QuoteLine.objects.filter(pk=line.id).exists():
            quote.refresh_from_db();deleted=post(a,url,{'action':'remove:'+str(line.id),'version':quote.version});quote.refresh_from_db();receipt=event_for(quote,quote.version)
            check('delete audit retains removed source snapshot',deleted.status_code==200 and bool(receipt and receipt.payload['before']['lines'][0]['reference_snapshot']['revision_id']==alternative['revision_id'] and receipt.payload['after']['lines']==[]))
        else:check('delete audit retains removed source snapshot',False)
        owner_events=AuditEvent.objects.filter(entity_type='QuoteDraft',entity_id=quote.id)
        check('quote receipts contain no auth secrets',all(not ({'password','session','token','authorization','SourceGrant'}&set(e.payload)) for e in owner_events))
        check('no price/confirmation writes in new HTTP tests',PriceDraftRevision.objects.count()==sum(len(v) for k,v in production['registry']['rows'].items() if k=='core_pricedraftrevision'))
finally:
    connections.close_all();connections['default'].settings_dict['NAME']=original;settings.DATABASES['default']['NAME']=original
check('production registry demo unchanged by T11 verification',all(capture(m)==production[m] for m in production))
result={'passed':sum(c['passed'] for c in checks),'failed':sum(not c['passed'] for c in checks),'checks':checks,
        'cross_user_matrix':matrix,'not_exposed':not_exposed,'existing_review_states':states,'production_business_writes':0,
        'scope':'Disposable copy of actual registry, controlled originals and OCR previews. HTTP A/B sessions, no new production users or confirmations.'}
name='verification-before.json' if result['failed'] else 'verification.json'
(OUT/name).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({k:result[k] for k in ['passed','failed','production_business_writes']}))
assert not result['failed'],'T11 gaps reproduced; see saved report.'
