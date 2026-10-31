"""Recheck the real T10 baseline without changing business rows or permissions."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import urllib.request
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));sys.stdout.reconfigure(encoding='utf8')
os.environ['WORKBENCH_MODE']='registry';os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_workbench'
import django
django.setup()
from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client
from backend.core import models
from backend.ingestion.storage import LocalStorage,digest_stream
from fingerprints import domain_fingerprints,original_fingerprints
checks=[]
def check(name,passed):
    assert passed,name
    checks.append(name)
baseline=json.loads((ROOT/'docs/workbench/real-baseline.json').read_text(encoding='utf8'))
check('13 domain tables unchanged',domain_fingerprints()==baseline['domain'])
check('27 original hashes and byte lengths unchanged',original_fingerprints(ROOT)==baseline['originals'])
store=LocalStorage(settings.WORKBENCH_ROOT/'evidence')
for source in models.SourceOccurrence.objects.select_related('asset'):
    with store.open_verified(source.asset.storage_key,source.asset.sha256,source.asset.size_bytes) as stream:sha,size=digest_stream(stream)
    check('controlled copy '+source.registry_id,(sha,size)==(source.asset.sha256,source.asset.size_bytes))
frozen=json.loads((ROOT/'docs/catalog/pilot-verification.json').read_text(encoding='utf8'))['frozen_input_sha256']
for path,sha in frozen.items():check('frozen input '+path,hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==sha)
user=User.objects.get(username='RK')
check('RK read-only identity',user.is_active and not user.is_superuser and not user.is_staff and not user.groups.exists() and not user.user_permissions.exists())
check('RK only 27 view grants',models.SourceGrant.objects.filter(user=user,revoked_at__isnull=True).count()==27 and not models.SourceGrant.objects.filter(user=user,can_review=True).exists())
check('no other real source grants',models.SourceGrant.objects.exclude(user=user).count()==0)
check('real prices, reviews and publications remain zero',all(getattr(models,n).objects.count()==0 for n in ['PriceLine','PriceRevision','ReviewDecision','PricePublication']))
check('real authority and association remain pending',not models.ContractVersion.objects.filter(authority_state='confirmed').exists() and not models.DocumentLinkRevision.objects.filter(next_revision__isnull=True,state='confirmed').exists())
client=Client(HTTP_HOST='127.0.0.1');client.force_login(user)
response=client.get('/')
check('real RK catalog 27',response.status_code==200 and '27 份结果' in response.content.decode())
for row in models.DocumentLinkRevision.objects.filter(next_revision__isnull=True).select_related('occurrence__asset'):
    response=client.get('/documents/'+str(row.id)+'/')
    check('RK detail '+row.occurrence.registry_id,response.status_code==200)
    check('no absolute path '+row.occurrence.registry_id,'F:\\' not in response.content.decode() and 'F:/' not in response.content.decode())
    proof=models.Evidence.objects.filter(occurrence=row.occurrence).first()
    response=client.get('/evidence/'+str(proof.id)+'/download/')
    sha=hashlib.sha256();size=0
    for chunk in response.streaming_content:sha.update(chunk);size+=len(chunk)
    response.close()
    check('HTTP download '+row.occurrence.registry_id,response.status_code==200 and (sha.hexdigest(),size)==(row.occurrence.asset.sha256,row.occurrence.asset.size_bytes))
for mode,port in [('registry',8765),('demo',8767)]:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/login/',timeout=15) as response:
        check('running loopback '+mode,response.status==200 and 'no-store' in response.headers['Cache-Control'])
    status=json.loads((ROOT/'runtime'/('registry' if mode=='registry' else 'workbench-demo')/'web-process.json').read_text(encoding='utf-8-sig'))
    check('managed port '+mode,status['port']==port and status['mode']==mode)
demo=sqlite3.connect('file:'+str(ROOT/'runtime/workbench-demo/demo.sqlite3').replace('\\','/')+'?mode=ro',uri=True)
check('isolated synthetic demo 12',demo.execute('SELECT count(*) FROM core_sourceoccurrence').fetchone()[0]==12)
check('demo prices zero',demo.execute('SELECT count(*) FROM core_pricepublication').fetchone()[0]==0)
demo.close()
check('business unchanged after HTTP reading',domain_fingerprints()==baseline['domain'])
report={'task':'T10-A','checks_passed':len(checks),'sources':27,'evidence':models.Evidence.objects.count(),'snapshots':models.ExtractionSnapshot.objects.count(),
    'real_source_grants':27,'real_review_grants':0,'real_price_publications':0,'real_business_rows_unchanged':True,
    'selected_originals_and_copies_unchanged':True,'frozen_inputs_unchanged':True,'PostgreSQL_executed':False,
    'registry_url':'http://127.0.0.1:8765/','demo_url':'http://127.0.0.1:8767/','checks':checks}
(ROOT/'docs/workbench/verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({k:v for k,v in report.items() if k!='checks'},ensure_ascii=False))
