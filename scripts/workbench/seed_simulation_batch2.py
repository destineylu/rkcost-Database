"""Second SIMULATED framework agreement left at the submitted stage so a human can run the two-reviewer + publisher UI flow.
Preview database only; reuses the 模拟-* role users created by seed_simulation_framework.py."""
import hashlib
import json
import os
import secrets
import sys
import uuid
from pathlib import Path

sys.path.insert(0, '.')
os.environ['WORKBENCH_MODE'] = 'registry'
os.environ['DJANGO_SETTINGS_MODULE'] = 'backend.settings_ui_preview'
import django
django.setup()
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from openpyxl import Workbook
from backend.core.models import NativeExcelSource, NativeExcelPriceCandidate
from backend.core.validation import canonical_digest
from backend.suppliers.models import BusinessMasterCandidate
from backend.suppliers import master_data
from backend.pricing import contract_release as release
from backend.settlement import services as formal

db_name = str(settings.DATABASES['default']['NAME']).replace('\\', '/')
assert '/tmp/uiux/' in db_name, 'refusing: not the preview database ' + db_name
root = (Path(settings.WORKBENCH_ROOT) / 'simulation').resolve()
root.mkdir(parents=True, exist_ok=True)
User = get_user_model()
users = {name: User.objects.get(username='模拟-' + name) for name in ('填报人', '审核人甲', '审核人乙', '发布人')}
owner = users['填报人']
assert not NativeExcelSource.objects.filter(parser_version='SIMULATION2').exists(), 'already seeded'
wb = Workbook()
ws = wb.active
ws.title = '清单'
ws.append(['项目名称', '规格型号', '单位', '工程量', '单价', '合价'])
ws.append(['模拟水泵', '模拟规格三', '台', 2, 800, 1600])
ws.append(['模拟配电箱', '模拟规格四', '个', 4, 250.5, 1002])
path = root / '模拟协议清单2.xlsx'
wb.save(path)
sha = hashlib.sha256(path.read_bytes()).hexdigest()
source = NativeExcelSource.objects.create(
    source_key=sha, relative_path=path.name, original_root=str(root), source_sha256=sha, size_bytes=path.stat().st_size,
    document_stage_candidate='CONTRACT_ATTACHMENT', project_group_candidate='模拟工程2', business_directory='模拟', building_hint='B',
    parser_version='SIMULATION2', parsing_state='PARSED', findings={'simulation': True})
rows = []
for n, name, qty, rate, amount in [(2, '模拟水泵', '2', '800', '1600'), (3, '模拟配电箱', '4', '250.5', '1002')]:
    rows.append(NativeExcelPriceCandidate.objects.create(
        source=source, worksheet='清单', source_row=n, table_header_row=1, item_name=name, specification='模拟规格', unit='台',
        quantity_raw=qty, unit_price_raw=rate, amount_raw=amount, recomputed_amount=amount, amount_check='MONEY_MATCH',
        source_columns={'name': 1, 'unit': 3, 'qty': 4, 'rate': 5, 'amount': 6}, price_stage_candidate='CONTRACT_ATTACHMENT',
        row_fingerprint=str(n + 4) * 64))
payload = {'sources': [{'path': str(path), 'sha256': sha, 'native_id': str(source.pk)}], 'supplier_names': [], 'simulation': True}
candidate = BusinessMasterCandidate.objects.create(
    kind='contract', title='【模拟2】业务资料包', source_key='c' * 64, payload=payload, snapshot_sha256=canonical_digest(payload))
decision = master_data.decide(
    owner, candidate.pk, outcome='confirmed',
    data={'supplier_name': '【模拟2】审核演示供应商有限公司', 'evidence_reference': '模拟签署文件清单及第1行附件依据', 'evidence_path': str(path),
          'contract_number': 'SIMULATION-ACCEPT-02', 'project_name': '【模拟2】水泵配电验收项目', 'title': '【模拟2】框架协议（仅供人工验收）',
          'signed_date': '2026-02-01', 'amount': '50000'},
    reason='模拟人工验收流程，非真实合同确权', expected_decision='', idempotency_key=uuid.uuid4())
agreement = release.create_contract_authority(
    owner, decision.contract, source, name='【模拟2】框架协议（仅供人工验收）', scope='模拟协议约定的水泵及配电箱维护工程',
    validity_from='2026-02-01', validity_to='2027-12-31', tax_basis='excluded', supply_mode='contractor_supplied',
    measurement_basis='按验收合格的实际工程量计量', framework=True, reason='模拟业务授权确认，所有数据仅供程序验收',
    primary_path=str(path), primary_sha=sha, primary_locator={'kind': 'excel', 'worksheet': '清单', 'cell_range': 'A1:F3'},
    grant_user_ids=[u.pk for u in User.objects.filter(username__startswith='模拟-')])
batch = release.submit_native(
    owner, agreement.pk, source.pk, member_ids=[r.pk for r in rows], stage='framework_quote_attachment', business_date='2026-02-01',
    reason='模拟清单来源及价格口径已经逐项核对', idempotency_key=uuid.uuid4(), checked=True)
print('submitted batch', batch.pk, '| agreement', agreement.pk)
