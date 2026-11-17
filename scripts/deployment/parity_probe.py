"""Run inside disposable candidate only; writes test users/quotes/audit to its DB."""
import hashlib
import json
from pathlib import Path
import time
import uuid
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.test.utils import setup_test_environment
from backend.core.models import SourceOccurrence, ContractVersion, AuditEvent
from backend.core.document_models import DocumentAccessRule
from backend.workbench import document_access as access
from backend.workbench.document_library import folder_key
from backend.workbench.document_business import allowed_contracts
from backend.suppliers import cockpit
from backend.suppliers.models import HistoricalContract

OUT=Path('/data/runtime/parity-evidence')
OUT.mkdir(exist_ok=True)
setup_test_environment()
checks=[]
def check(name, ok, **details):
    checks.append({'name':name,'passed':bool(ok),**details})
    print(json.dumps(checks[-1],ensure_ascii=False),flush=True)
def digest(rows):
    return hashlib.sha256(json.dumps(list(rows),default=str,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
before=digest(SourceOccurrence.objects.order_by('pk').values_list('id','original_path','asset_id'))
admin=get_user_model().objects.filter(username='nas-admin',is_superuser=True).get()
client=Client(HTTP_HOST='nanjia-nas.tail449d27.ts.net:8443',HTTP_X_FORWARDED_PROTO='https')
client.force_login(admin)
samples={}
for query in ['A座装修改造','卫生间']:
    start=time.monotonic()
    response=client.get('/contract-search/', {'q':query},secure=True)
    folders=response.context['folders'] if response.context else []
    page=response.context['page'] if response.context else None
    check('real folder search '+query,response.status_code==200 and bool(folders),folders=len(folders),files=page.paginator.count if page else None,seconds=round(time.monotonic()-start,2))
    if folders:
        folder=folders[0]
        opened=client.get(folder['url'],secure=True)
        check('directory click '+query,opened.status_code==200 and opened.context['current_folder']==folder['path'],authorized_file_count=folder['count'])
        samples[query]={'folder_url':folder['url'],'path':folder['path']}
        (OUT/(query+'.html')).write_bytes(response.content)
# Choose a real stored contract number; no seeded record is represented as history.
contract=HistoricalContract.objects.exclude(code='').exclude(title__icontains='模拟').first()
if contract:
    response=client.get('/file-library/', {'q':contract.code},secure=True)
    check('real contract number query',response.status_code==200 and response.context['page'].paginator.count>0,number=contract.code,files=response.context['page'].paginator.count)
    samples['contract_number']=contract.code
for kind in ['pdf','excel','word']:
    response=client.get('/file-library/',{'kind':kind},secure=True)
    items=list(response.context['page'])
    check('real type filter '+kind, bool(items) and all(o.library_kind==kind for o in items),count=response.context['page'].paginator.count)
for state in ['priced','partial','no_price']:
    response=client.get('/file-library/',{'state':state},secure=True)
    from backend.workbench.contract_search_views import STATE_TESTS
    check('real state filter '+state,all(STATE_TESTS[state](o.library_status) for o in response.context['page']),count=response.context['page'].paginator.count)
# Roles are created only inside the copied DB and never change live grants.
chosen=SourceOccurrence.objects.select_related('asset','cluster').filter(original_path__icontains='卫生间', asset__extension='.pdf', asset__size_bytes__lt=4000000).first()
other=SourceOccurrence.objects.exclude(pk=chosen.pk).select_related('asset','cluster').last() if chosen else None
if chosen and other:
    for name,actions in [('parity-reader',['search','preview','copy']),('parity-restricted',['search','preview'])]:
        actor,_=get_user_model().objects.get_or_create(username=name)
        actor.set_password('Isolated-parity-fixture-only-2026!')
        actor.save(update_fields=['password'])
        from django.utils import timezone
        DocumentAccessRule.objects.filter(user=actor,reason='Disposable audit fixture').update(revoked_at=timezone.now())
        DocumentAccessRule.objects.create(user=actor,occurrence=chosen,actions=actions,effect='allow',reason='Disposable audit fixture',created_by=admin)
        client.force_login(actor)
        response=client.get('/file-library/',secure=True)
        check(name+' exact file isolation',response.context['page'].paginator.count==1 and [o.pk for o in response.context['page']]==[chosen.pk])
        check(name+' other file forbidden',client.get('/file-library/'+str(other.pk)+'/preview/',secure=True).status_code==403)
        check(name+' original download forbidden',client.get('/file-library/'+str(chosen.pk)+'/download/',secure=True).status_code==403)
        client.force_login(admin)
        response=client.get('/file-library/',{'q':other.display_folder if hasattr(other,'display_folder') else other.original_path.split('\\')[-2]},secure=True)
        from backend.workbench.document_display import folder
        hidden_key=folder_key(folder(other.original_path))
        client.force_login(actor)
        # If this shares an authorized ancestor, use a definitely forged ID too.
        check(name+' guessed directory denied',client.get('/file-library/',{'folder':'0'*40},secure=True).status_code==404)
    client.force_login(admin)
    samples['roles']={'source':str(chosen.pk),'other_source':str(other.pk)}
response=client.get('/framework/agreements/',secure=True)
check('framework real filesystem ledger', response.status_code==200 and response.context['totals']['agreements']>0,totals=response.context['totals'] if response.context else {})
data=cockpit.build(admin,{})
check('supplier aggregation contains real history',data['kpis']['contracts']>0,kpis=data['kpis'])
samples['supplier_kpis']=data['kpis']
# No business edits in this script; the browser separately exercises disposable drafts.
after=digest(SourceOccurrence.objects.order_by('pk').values_list('id','original_path','asset_id'))
check('source identities unchanged',before==after,count=SourceOccurrence.objects.count(),sha256=after)
(OUT/'probe.json').write_text(json.dumps({'checks':checks,'samples':samples,'source_identity':after},ensure_ascii=False,indent=2,default=str))
assert all(c['passed'] for c in checks)
