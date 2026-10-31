"""Existing SQLite Registry and genuine Excel, explicitly isolated review trial."""
import os,sys,json,sqlite3,secrets,uuid,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/review-launch';BASE=ROOT/'tmp/review-launch'
if '--resume' in sys.argv:
    fixture=json.loads((OUT/'private/fixture.json').read_text(encoding='utf-8'));existing=Path(fixture['runtime']).resolve()
    if not existing.is_relative_to(BASE.resolve()) or fixture.get('simulation_only') is not True:raise RuntimeError('Not an isolated review fixture')
    os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
    from django.conf import settings
    settings.DATABASES['default']={'ENGINE':'django.db.backends.sqlite3','NAME':existing/'registry.sqlite3','OPTIONS':{'timeout':15,'transaction_mode':'IMMEDIATE'}}
    settings.WORKBENCH_ROOT=existing;settings.WORKBENCH_MODE='registry';settings.BUSINESS_SIMULATION_ONLY=True;settings.DEPLOYMENT_REHEARSAL=True
    settings.SESSION_COOKIE_NAME='review_trial_session';settings.CSRF_COOKIE_NAME='review_trial_csrf'
    import django;django.setup()
    from django.core.wsgi import get_wsgi_application
    from waitress import serve
    serve(get_wsgi_application(),host='127.0.0.1',port=8878,threads=8,connection_limit=64,expose_tracebacks=False)
    raise SystemExit
run=BASE/('trial-'+time.strftime('%Y%m%dT%H%M%S'));run.mkdir(parents=True,exist_ok=False)
db=run/'registry.sqlite3';src=sqlite3.connect((ROOT/'runtime/registry/registry.sqlite3').resolve().as_uri()+'?mode=ro',uri=True);dst=sqlite3.connect(db);src.backup(dst);src.close();dst.close()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']={'ENGINE':'django.db.backends.sqlite3','NAME':db,'OPTIONS':{'timeout':15,'transaction_mode':'IMMEDIATE'}}
settings.WORKBENCH_ROOT=run;settings.WORKBENCH_MODE='registry';settings.BUSINESS_SIMULATION_ONLY=True;settings.DEPLOYMENT_REHEARSAL=True
settings.SESSION_COOKIE_NAME='review_trial_session';settings.CSRF_COOKIE_NAME='review_trial_csrf'
import django;django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from backend.workbench.business_roles import ROLES,READ
from backend.core.models import NativeExcelSource,PricePublication
from backend.suppliers.models import BusinessMasterCandidate
from backend.suppliers import master_data
from backend.pricing import contract_release as release
from backend.core.validation import canonical_digest
people={};password=secrets.token_urlsafe(30)
mapping={'operator':['master','coordinator','source_manager'],'writer1':['coordinator'],'writer2':['coordinator'],
    'first':['price_reviewer'],'second':['price_reviewer'],'publisher':['price_publisher'],'readonly':['cost_analyst'],'outsider':[]}
for i in range(42):mapping['reader'+str(i)]=['cost_analyst']
for name,roles in mapping.items():
    user=get_user_model().objects.create_user('review-simulation-'+name,password=password)
    codes={c for role in roles for c in ROLES[role][1]}
    if name in ('operator','writer1','writer2'):codes.add('core.review_integration_evidence')
    for code in codes:
        app,codename=code.split('.');user.user_permissions.add(Permission.objects.get(content_type__app_label=app,codename=codename))
    people[name]={'id':user.pk,'username':user.username,'password':password}
assert len(people)==50
owner=get_user_model().objects.get(pk=people['operator']['id'])
source=NativeExcelSource.objects.get(pk='9f18b3a7af1445ff8906b1630a07dd0e');path=Path(source.original_root)/source.relative_path
payload={'simulation':True,'sources':[{'path':str(path),'sha256':source.source_sha256,'native_id':str(source.pk)}]}
candidate=BusinessMasterCandidate.objects.create(kind='contract',title='模拟审核上线｜真实2025-010清单，非真实合同确权',source_key='REVIEW-TRIAL-'+str(uuid.uuid4()),payload=payload,snapshot_sha256=canonical_digest(payload))
decision=master_data.decide(owner,candidate.pk,outcome='confirmed',data={'supplier_name':'模拟审核供应商（非真实身份）','project_name':'模拟审核项目','title':'模拟审核合同前提','contract_number':'SIM-REVIEW-2025-010','signed_date':'2025-01-01','amount':'1','evidence_path':str(path),'evidence_reference':'仅隔离模拟签署前提及1元占位金额；真实原表核验不等同合同确权'},reason='模拟审核上线流程，主数据前提不回写正式库',expected_decision='',idempotency_key=uuid.uuid4())
first=source.price_rows.order_by('worksheet','source_row').first()
agreement=release.create_contract_authority(owner,decision.contract,source,name='模拟审核上线｜2025-010原生清单',scope='模拟审核资料准备、独立复核及发布；不代表真实合同批准',validity_from='2025-01-01',validity_to='2027-12-31',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='模拟核验前提，原单位及数量保持',framework=False,reason='仅模拟合同签署与适用前提；真实金额及税费待企业确认',primary_path=str(path),primary_sha=source.source_sha256,primary_locator={'kind':'excel','worksheet':first.worksheet,'cell_range':'A1:F3'},grant_user_ids=[p['id'] for k,p in people.items() if k!='outsider'])
clean=[];errors=[]
for row in source.price_rows.select_related('technical_resolution').order_by('worksheet','source_row'):
    try:release.source_values(row);clean.append(str(row.pk))
    except Exception as exc:errors.append({'id':str(row.pk),'row':row.source_row,'error_type':type(exc).__name__})
fixture={'people':people,'agreement':str(agreement.pk),'source':str(source.pk),'source_sha256':source.source_sha256,
    'runtime':str(run),'clean_ids':clean,'errors':errors,'simulation_only':True}
(OUT/'private/fixture.json').write_text(json.dumps(fixture,ensure_ascii=False),encoding='utf-8')
assert PricePublication.objects.count()==0
from django.core.wsgi import get_wsgi_application
from waitress import serve
serve(get_wsgi_application(),host='127.0.0.1',port=8878,threads=8,connection_limit=64,expose_tracebacks=False)
