"""Seed only a disposable candidate with explicitly simulated browser fixtures."""
import io
import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from backend.core.models import CaseCluster, PricePublication, SourceOccurrence
from backend.core.document_models import DocumentAccessRule
from backend.core.validation import canonical_digest
from backend.suppliers.models import BusinessMasterCandidate, HistoricalContract
from backend.workbench.document_uploads import stage, review
from openpyxl import Workbook

assert Path('/data/NAS_BUSINESS_COPY').is_file()
root = Path(settings.WORKBENCH_ROOT)
assert root == Path('/data/runtime')
assert not (root/'parity-evidence/last-fixture.json').exists()
fixture=SimpleNamespace(addCleanup=lambda _:None, submit=lambda: FormalBusinessTests.submit(fixture))
with patch('tempfile.TemporaryDirectory', return_value=SimpleNamespace(name=str(root),cleanup=lambda:None)), override_settings(DOCUMENT_PERMISSIONS_ENABLED=False):
    FormalBusinessTests.setUp(fixture)
    FormalBusinessTests.publish(fixture)
    rule=FormalBusinessTests.approved_rule(fixture)
fixture.settings_override.disable()

User=get_user_model()
employee=User.objects.create_user('parity-last-employee', password='Isolated-parity-fixture-only-2026!')
reviewer=fixture.first
reviewer.set_password('Isolated-parity-fixture-only-2026!')
reviewer.save(update_fields=['password'])
reviewer.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier','manage_supplier_records','view_business_settlement','review_work_quantity']))
employee.user_permissions.add(*Permission.objects.filter(codename__in=['view_supplier','initiate_supplier_matters','view_business_settlement','submit_work_order','review_business_master','view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']))
outsider=User.objects.create_user('parity-last-other-project', password='Isolated-parity-fixture-only-2026!')
outsider.user_permissions.set(employee.user_permissions.all())
other=CaseCluster.objects.create(key='ISOLATED-LAST-OTHER',name='隔离验收其他项目',kind='project')
uploads=[]
for cluster,owner,folder_name in [(fixture.agreement.cluster,employee,'last-project-a'),(other,outsider,'last-project-b')]:
    folder=root/'document-library'/folder_name
    folder.mkdir(parents=True)
    SourceOccurrence.objects.create(asset=fixture.agreement.primary_evidence.occurrence.asset,cluster=cluster,
        original_path=str(folder/'isolated-anchor.xlsx'),registry_namespace='last-stage-fixture',registry_id=folder_name)
    for user in [owner,reviewer]:
        DocumentAccessRule.objects.create(user=user,cluster=cluster,actions=['search','preview','copy','upload','review_upload'],effect='allow',reason='隔离验收指定项目范围',created_by=fixture.owner)
    book=Workbook()
    book.active.title='实际计量'
    book.active.append(['项目名称','规格型号','单位','工程量'])
    book.active.append(['隔离风机计量 '+folder_name,'隔离规格','台',4.5])
    buffer=io.BytesIO()
    book.save(buffer)
    item=stage(owner,SimpleUploadedFile(folder_name+'.xlsx',buffer.getvalue()),str(folder),cluster)
    uploads.append(review(reviewer,item.pk,True,'隔离验收：独立检查资料，不批准正式工程量'))
for user in [employee,reviewer]:
    DocumentAccessRule.objects.create(user=user,occurrence=fixture.agreement.primary_evidence.occurrence,actions=['search','preview','copy'],effect='allow',reason='隔离验收指定协议原件',created_by=fixture.owner)
candidates=[]
for upload in uploads:
    payload={'sources':[{'path':upload.occurrence.original_path,'sha256':upload.sha256}],
        'package':'隔离验收','supplier_names':['隔离验收主体有限公司'],'contract_codes':['ISOLATED-PENDING']}
    candidates.append(BusinessMasterCandidate.objects.create(source_key=uuid.uuid4().hex*2,kind='contract',title='隔离待处理 '+upload.filename,payload=payload,snapshot_sha256=canonical_digest(payload)))
history_rows=[HistoricalContract.objects.create(key='ISOLATED-LAST-HISTORY-'+str(i),
    title='隔离历史待处理 '+u.filename,folder='隔离项目',kind='purchase',state='pending',
    sources=[{'path':u.occurrence.original_path,'sha256':u.sha256,'extension':'.xlsx'}],
    rule_version='isolated-browser') for i,u in enumerate(uploads)]
pub=PricePublication.objects.get(price__unit_price_raw='12.34',price__line__contract=fixture.agreement)
data={'work':'/business/contracts/'+str(fixture.agreement.pk)+'/work-orders/new/','upload':str(uploads[0].pk),
      'foreign_upload':str(uploads[1].pk),'reviewer':reviewer.username,'reviewer_id':reviewer.pk,'pub':str(pub.pk),
      'rule':str(rule.pk),'candidate':str(candidates[0].pk),'foreign_candidate':str(candidates[1].pk),
      'occurrence':str(uploads[0].occurrence_id),'employee':employee.pk,'history':str(history_rows[0].pk),'foreign_history':str(history_rows[1].pk)}
(root/'parity-evidence/last-fixture.json').write_text(json.dumps(data),encoding='utf-8')
print('Isolated fixtures prepared')
