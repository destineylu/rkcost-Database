"""Isolated real-source acceptance, synthetic authority/rules, no price approval in setup."""
import os,sys,json,sqlite3,secrets,uuid,hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT));OUT=ROOT/'runtime/registry/full-compliance';TMP=ROOT/'tmp/full-compliance';TMP.mkdir(exist_ok=True)
db=TMP/'acceptance.sqlite3';first=not db.exists()
if first:
    src=sqlite3.connect(OUT/'private-backups/registry-before.sqlite3');dst=sqlite3.connect(db);src.backup(dst);src.close();dst.close()
os.environ['DJANGO_SETTINGS_MODULE']='backend.settings_web_test'
from django.conf import settings
settings.DATABASES['default']['NAME']=db;settings.WORKBENCH_ROOT=TMP;settings.WORKBENCH_MODE='registry';settings.BUSINESS_SIMULATION_ONLY=True
import django;django.setup()
from django.core.management import call_command,execute_from_command_line
call_command('migrate',verbosity=0)
if first:
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from backend.workbench.business_roles import ROLES,READ
    from backend.core.models import NativeExcelSource,PricePublication
    from backend.suppliers.models import BusinessMasterCandidate
    from backend.suppliers import master_data
    from backend.pricing import contract_release as release,framework_unit_rates as units
    from backend.core.validation import canonical_digest
    people={};password=secrets.token_urlsafe(28)
    rolemap={'operator':['master','coordinator','source_manager','indicator_preparer'],'first':['price_reviewer','rule_confirmer','indicator_confirmer'],'second':['price_reviewer'],'publisher':['price_publisher'],'quantity':['quantity'],'reviewer':['settlement_reviewer'],'approver':['settlement_approver']}
    for name,roles in rolemap.items():
        user=get_user_model().objects.create_user('full-simulation-'+name,password=password)
        for code in {code for role in roles for code in ROLES[role][1]}:
            app,codename=code.split('.');user.user_permissions.add(Permission.objects.get(content_type__app_label=app,codename=codename))
        people[name]={'id':user.pk,'username':user.username,'password':password}
    owner=get_user_model().objects.get(pk=people['operator']['id'])
    packet=json.loads((ROOT/'runtime/registry/production-readiness/首批合同审核材料.json').read_text(encoding='utf8'))['selected'][-1]
    source=NativeExcelSource.objects.get(pk=packet['native_sources'][0]['id']);primary=packet['sources'][0]
    payload={'simulation':True,'sources':packet['sources'],'supplier_names':[]}
    candidate=BusinessMasterCandidate.objects.create(kind='contract',title='模拟P0｜真实2026-086单价表测试，非真实确权',source_key='P0-SIMULATION-086',payload=payload,snapshot_sha256=canonical_digest(payload))
    decision=master_data.decide(owner,candidate.pk,outcome='confirmed',data={'supplier_name':'模拟P0供应商（非真实身份确认）','project_name':'模拟P0工程（真实原表技术验收）','title':'模拟P0框架合同，仅测试235原生单位价','contract_number':'SIM-P0-RK-GC-2026-086','signed_date':'2026-01-01','amount':'1','evidence_path':primary['path'],'evidence_reference':'模拟前提的签署/日期/金额1元，仅供隔离权限流程，不代表原合同金额或效力'},reason='模拟业务流程验收，真实主数据及审批不回写正式库',expected_decision='',idempotency_key=uuid.uuid4())
    agreement=release.create_contract_authority(owner,decision.contract,source,name='模拟P0｜2026-086真实单位价原表',scope='模拟验收范围：腐蚀管道相关装饰、片状材料和计日工',validity_from='2026-01-01',validity_to='2027-12-31',tax_basis='excluded',supply_mode='contractor_supplied',measurement_basis='按模拟验收附件明确的实际工程量计量',framework=True,reason='仅隔离模拟签署与适用前提，真实单位价表保持原始证据和原值',primary_path=primary['path'],primary_sha=primary['sha256'],primary_locator={'kind':'body','block':'p:7'},grant_user_ids=[p['id'] for p in people.values()])
    rows=units.preview(source);assert len(rows)==235 and not any(r.technical_error for r in rows)
    chosen=[rows[0],next(r for r in rows if r.unit_raw=='片'),rows[-1]]
    from scripts.ingest_native_reorganized_excel import load_workbook
    from openpyxl import Workbook
    book=Workbook();sheet=book.active;sheet.title='模拟完工计量';sheet.append(['项目名称','规格型号','单位','工程量'])
    measured=[]
    for row,quantity in zip(chosen,['3.5','2','1.25']):
        value=units.values(row);sheet.append([value['name'],'模拟现场计量，非真实完工确认',row.unit_raw,quantity]);measured.append({'candidate_id':str(row.pk),'name':value['name'],'unit':row.unit_raw,'quantity':quantity,'rate':value['rate'],'row':row.source_row})
    book.save(OUT/'模拟P0完工计量.xlsx')
    assert PricePublication.objects.count()==0
    (OUT/'private-backups/.acceptance-credentials.json').write_text(json.dumps({'people':people,'agreement':str(agreement.pk),'source':str(source.pk),'source_sha256':source.source_sha256,'measured':measured},ensure_ascii=False),encoding='utf8')
    (OUT/'原表235条受控提取.json').write_text(json.dumps({'source_id':str(source.pk),'source_sha256':source.source_sha256,'source_path':str(Path(source.original_root)/source.relative_path),'rows':[units.values(r) for r in rows],'actual_work_quantity_asserted':False,'business_approved':False,'profile':units.PROFILE},ensure_ascii=False,indent=2),encoding='utf8')
execute_from_command_line(['manage.py','runserver','127.0.0.1:8879','--noreload'])
