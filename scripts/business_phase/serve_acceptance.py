"""Disposable copy and named test roles, no fake formal approvals or real DB writes."""
import os,sys,sqlite3,secrets,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/business-phase';TEST=ROOT/'tmp/business-phase-acceptance';TEST.mkdir(exist_ok=True)
db=TEST/'registry-test.sqlite3';first=not db.exists()
if first:
    source=sqlite3.connect(OUT/'registry-before-business-phase.sqlite3');target=sqlite3.connect(db);source.backup(target);target.close();source.close()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=db;settings.WORKBENCH_MODE='registry';settings.WORKBENCH_ROOT=TEST
settings.BUSINESS_SIMULATION_ONLY=True
import django;django.setup()
from django.core.management import call_command,execute_from_command_line
call_command('migrate',verbosity=0)
if first:
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from backend.workbench.business_roles import ROLES,READ
    people={};password=secrets.token_urlsafe(24)
    rolemap={'operator':['master','coordinator','source_manager'],'first':['price_reviewer','rule_confirmer'],'second':['price_reviewer'],
        'publisher':['price_publisher'],'quantity':['quantity'],'reviewer':['settlement_reviewer'],'approver':['settlement_approver']}
    admin=get_user_model().objects.create_superuser('business-fixture-admin',password=password);people['admin']={'id':admin.pk,'username':admin.username,'password':password}
    for name,roles in rolemap.items():
        user=get_user_model().objects.create_user('business-fixture-'+name,password=password)
        for code in sorted({code for role in roles for code in ROLES[role][1]}):
            app,codename=code.split('.');user.user_permissions.add(Permission.objects.get(content_type__app_label=app,codename=codename))
        people[name]={'id':user.pk,'username':user.username,'password':password}
    from backend.suppliers.models import BusinessMasterCandidate
    records=json.loads((OUT/'真实资料候选台账.json').read_text(encoding='utf8'))
    for record in records:BusinessMasterCandidate.objects.create(**record)
    # An explicitly synthetic source exercises the formal workflow without
    # claiming authority to approve a true contract in the copied corpus.
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    from backend.core.models import NativeExcelSource,NativeExcelPriceCandidate
    from backend.core.validation import canonical_digest
    import hashlib
    wb=Workbook();ws=wb.active;ws.title='协议清单';ws.append(['项目名称','规格型号','单位','工程量','单价','合价']);ws.append(['模拟风机维护','模拟规格一','台',3.25,12.34,40.11]);ws.append(['模拟阀门维护','模拟规格二','台',5,100,500])
    source_path=TEST/'模拟业务协议清单.xlsx';wb.save(source_path);sha=hashlib.sha256(source_path.read_bytes()).hexdigest()
    native=NativeExcelSource.objects.create(source_key=sha,relative_path=source_path.name,original_root=str(TEST),source_sha256=sha,size_bytes=source_path.stat().st_size,
        document_stage_candidate='CONTRACT_ATTACHMENT',project_group_candidate='模拟业务流程验收',business_directory='模拟',building_hint='A',parser_version='SIMULATION_ONLY',parsing_state='PARSED',findings={'simulation':True})
    for index,name,qty,rate,amount in [(2,'模拟风机维护','3.25','12.34','40.11'),(3,'模拟阀门维护','5','100','500')]:NativeExcelPriceCandidate.objects.create(source=native,worksheet='协议清单',source_row=index,table_header_row=1,item_name=name,specification='模拟规格一' if index==2 else '模拟规格二',unit='台',quantity_raw=qty,unit_price_raw=rate,amount_raw=amount,recomputed_amount=amount,amount_check='MONEY_MATCH',source_columns={'name':1,'spec':2,'unit':3,'qty':4,'rate':5,'amount':6},price_stage_candidate='CONTRACT_ATTACHMENT',row_fingerprint=str(index)*64)
    payload={'sources':[{'path':str(source_path),'sha256':sha,'native_id':str(native.pk),'observation_state':'SIMULATION_ONLY'}],
        'contract_codes':['SIMULATION-C-2026'],'supplier_names':[{'value':'模拟业务工程有限公司','source_path':str(source_path),'source_sha256':sha,'locator':{'kind':'excel','worksheet':'协议清单','cell_range':'A1:F3'},'method':'SIMULATION_ONLY'}],'is_supplement_candidate':False,'simulation':True}
    candidate=BusinessMasterCandidate.objects.create(source_key='f'*64,kind='contract',title='模拟业务流程验收框架协议资料包',payload=payload,snapshot_sha256=canonical_digest(payload))
    wb=Workbook();ws=wb.active;ws.title='实际工程量';ws.append(['项目名称','规格型号','单位','工程量']);ws.append(['模拟风机维护','本次原始规格一','台',4.5]);ws.append(['模拟阀门维护','本次原始规格二','台',2]);wb.save(OUT/'模拟工单工程量.xlsx')
    (OUT/'.browser-credentials.json').write_text(json.dumps({'people':people,'synthetic_candidate_id':str(candidate.pk),'synthetic_source_id':str(native.pk),'synthetic_path':str(source_path),'source_sha256':sha},ensure_ascii=False),encoding='utf8')
execute_from_command_line(['manage.py','runserver','127.0.0.1:8878','--noreload'])
