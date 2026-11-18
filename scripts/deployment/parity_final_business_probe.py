"""Run only in disposable final copy: account fixtures, no business fact writes."""
import json
from pathlib import Path
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client
from django.test.utils import setup_test_environment
from backend.core.models import ContractVersion,SourceOccurrence,RuleVersion,PricePublication,WorkOrder,SettlementDraft
from backend.core.document_models import DocumentAccessRule
from backend.suppliers.models import SupplierContract,HistoricalContract,SupplierEvaluation,SupplierApproval,SupplierAdmission,SupplierApprovalStep
from backend.workbench import document_access as access
from backend.workbench.document_business import contract_sources
from backend.workbench.business_scope import complete_suppliers
assert Path(settings.WORKBENCH_ROOT).as_posix().startswith('/data/')
assert Path('/data/NAS_BUSINESS_COPY').is_file(), 'Disposable copy required'
setup_test_environment()
admin=get_user_model().objects.get(username='nas-admin',is_superuser=True)
actor,_=get_user_model().objects.get_or_create(username='parity-business-employee')
assert not actor.is_superuser and not actor.groups.exists()
actor.set_password('Isolated-parity-fixture-only-2026!');actor.save(update_fields=['password'])
actor.user_permissions.set(Permission.objects.filter(codename__in=['view_supplier','manage_supplier_records','evaluate_supplier','view_business_settlement',
    'view_nativeexcelpricecandidate','view_nativeexcelpartialpriceevidence','view_excelpriceintake','view_machinepriceintake']))
ledger=SupplierContract.objects.exclude(supplier__name__contains='模拟').exclude(contract_number__startswith='SIMULATION-').first()
versions=ContractVersion.objects.filter(supplier_contract=ledger) if ledger else ContractVersion.objects.none()
scoped={o.pk:o for version in versions for o in contract_sources(version)}
# Only declared sources of this one supplier, exact path + SHA. No global/project grant.
if ledger:
    identities={(access.canonical_path(o.original_path),o.asset.sha256):o for o in SourceOccurrence.objects.select_related('asset')}
    for row in HistoricalContract.objects.filter(supplier_id=ledger.supplier_id):
        for item in row.sources:
            found=identities.get((access.canonical_path(item.get('path','')),item.get('sha256')))
            if found:scoped[found.pk]=found
for occurrence in scoped.values():
    DocumentAccessRule.objects.get_or_create(user=actor,occurrence=occurrence,effect='allow',reason='Final isolated one-supplier business fixture',
        defaults={'actions':['search','preview','copy','ai'],'created_by':admin})
client=Client(HTTP_HOST='nanjia-nas.tail449d27.ts.net:8443',HTTP_X_FORWARDED_PROTO='https');client.force_login(actor)
paths=['/','/suppliers/records/','/suppliers/performance/','/suppliers/evaluations/','/suppliers/evaluations/new/','/analytics/','/framework/agreements/']
if ledger:paths+=['/suppliers/records/'+str(ledger.supplier_id)+'/', '/suppliers/performance/'+str(ledger.pk)+'/']
if versions.exists():paths+=['/business/contracts/'+str(versions.first().pk)+'/controls/']
routes=[]
for path in paths:
    result=client.get(path,secure=True)
    routes.append({'path':path,'status':result.status_code,'templates':[t.name for t in result.templates if t.name]})
from backend.assistant.config import current
try:
    config=current()
    from backend.assistant.llm import api_key
    try:configured=bool(api_key(config));key_reason=None
    except Exception as key_error:configured=False;key_reason=type(key_error).__name__
    ai_config={'enabled':bool(config.get('assistant_enabled')),'configured':configured,'key_validation':key_reason,'inference_called':False}
except Exception as exc:ai_config={'read_error_type':type(exc).__name__}
output={'isolated_account_fixture_only':True,'global_grants_created':False,'granted_sources':len(scoped),'ledger_id':str(ledger.pk) if ledger else None,
    'supplier_id':str(ledger.supplier_id) if ledger else None,'version_id':str(versions.first().pk) if versions.exists() else None,
    'ledger_authorized':ledger.pk in __import__('backend.workbench.business_scope',fromlist=['ledger_ids']).ledger_ids(actor) if ledger else False,'complete_supplier_authorized':bool(ledger and complete_suppliers(actor).filter(pk=ledger.supplier_id).exists()),'routes':routes,
    'real_business_counts':{m.__name__:m.objects.count() for m in [SupplierContract,SupplierEvaluation,SupplierApproval,SupplierAdmission,SupplierApprovalStep,ContractVersion,RuleVersion,PricePublication,WorkOrder,SettlementDraft]},
    'external_ai_configuration':ai_config,
    'approval_chain_steps':SupplierApprovalStep.objects.count(),
    'approved_excel_uploads':__import__('backend.core.document_models',fromlist=['DocumentUpload']).DocumentUpload.objects.filter(status='approved',filename__iregex=r'\.(xlsx|xls|xlsm)$').count(),
    'formal_non_simulated_agreements':sum(not __import__('backend.workbench.home_data',fromlist=['is_simulated_contract']).is_simulated_contract(v) for v in ContractVersion.objects.all())}
Path('/data/runtime/parity-evidence/final-business.json').write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(output,ensure_ascii=False))
