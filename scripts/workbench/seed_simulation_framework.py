"""Seed a clearly labelled SIMULATED framework agreement into the isolated 8899 preview database only.

Refuses to run unless the database is the preview copy under tmp/. Creates role users 模拟-* (random passwords written to
tmp/uiux/simulation-login.json), a simulated agreement, a published price batch (two independent reviewers + a third publisher)
and an approved pricing rule. Work order, quantity check, calculation, settlement review and approval are left for the human
acceptance walkthrough.
"""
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
if User.objects.filter(username__startswith='模拟-').exists():
    sys.exit('simulation users already exist; restore tmp/uiux/registry-preview.before-sim.sqlite3 to reseed')

VIEW = ['core.view_business_settlement', 'suppliers.view_supplier', 'core.view_nativeexcelpricecandidate',
        'core.view_nativeexcelpartialpriceevidence', 'core.view_excelpriceintake', 'core.view_machinepriceintake']
ROLES = {
    '填报人': ['suppliers.review_business_master', 'core.confirm_contract_authority', 'core.manage_business_sources', 'core.add_catalogchange',
               'core.confirm_catalog_link', 'core.add_pricedraftrevision', 'core.confirm_framework_terms', 'core.submit_work_order'],
    '审核人甲': ['core.add_reviewdecision', 'core.confirm_framework_terms'],
    '审核人乙': ['core.add_reviewdecision'],
    '发布人': ['core.publish_price'],
    '工程量核查人': ['core.review_work_quantity'],
    '结算复核人': ['core.review_settlement'],
    '结算批准人': ['core.approve_settlement'],
}
users, logins = {}, {}
for role, perms in ROLES.items():
    name = '模拟-' + role
    password = secrets.token_urlsafe(12)
    user = User.objects.create_user(name, password=password)
    for code in perms + VIEW:
        app, codename = code.split('.')
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app, codename=codename))
    users[role] = user
    logins[name] = password
owner = users['填报人']

wb = Workbook()
ws = wb.active
ws.title = '清单'
ws.append(['项目名称', '规格型号', '单位', '工程量', '单价', '合价'])
ws.append(['模拟风机', '模拟规格一', '台', 3.25, 12.34, 40.11])
ws.append(['模拟阀门', '模拟规格二', '台', 5, 100, 500])
path = root / '模拟协议清单.xlsx'
wb.save(path)
sha = hashlib.sha256(path.read_bytes()).hexdigest()
source = NativeExcelSource.objects.create(
    source_key=sha, relative_path=path.name, original_root=str(root), source_sha256=sha, size_bytes=path.stat().st_size,
    document_stage_candidate='CONTRACT_ATTACHMENT', project_group_candidate='模拟工程', business_directory='模拟', building_hint='A',
    parser_version='SIMULATION', parsing_state='PARSED', findings={'simulation': True})
rows = []
for n, name, qty, rate, amount in [(2, '模拟风机', '3.25', '12.34', '40.11'), (3, '模拟阀门', '5', '100', '500')]:
    rows.append(NativeExcelPriceCandidate.objects.create(
        source=source, worksheet='清单', source_row=n, table_header_row=1, item_name=name, specification='模拟规格', unit='台',
        quantity_raw=qty, unit_price_raw=rate, amount_raw=amount, recomputed_amount=amount, amount_check='MONEY_MATCH',
        source_columns={'name': 1, 'unit': 3, 'qty': 4, 'rate': 5, 'amount': 6}, price_stage_candidate='CONTRACT_ATTACHMENT',
        row_fingerprint=str(n) * 64))
payload = {'sources': [{'path': str(path), 'sha256': sha, 'native_id': str(source.pk)}], 'supplier_names': [], 'simulation': True}
candidate = BusinessMasterCandidate.objects.create(
    kind='contract', title='【模拟】业务资料包', source_key='b' * 64, payload=payload, snapshot_sha256=canonical_digest(payload))
decision = master_data.decide(
    owner, candidate.pk, outcome='confirmed',
    data={'supplier_name': '【模拟】验收演示供应商有限公司', 'evidence_reference': '模拟签署文件清单及第1行附件依据', 'evidence_path': str(path),
          'contract_number': 'SIMULATION-ACCEPT-01', 'project_name': '【模拟】风机维护验收项目', 'title': '【模拟】框架协议（仅供人工验收）',
          'signed_date': '2026-01-01', 'amount': '100000'},
    reason='模拟人工验收流程，非真实合同确权', expected_decision='', idempotency_key=uuid.uuid4())
agreement = release.create_contract_authority(
    owner, decision.contract, source, name='【模拟】框架协议（仅供人工验收）', scope='模拟协议约定的风机及阀门维护工程',
    validity_from='2026-01-01', validity_to='2027-12-31', tax_basis='excluded', supply_mode='contractor_supplied',
    measurement_basis='按验收合格的实际工程量计量', framework=True, reason='模拟业务授权确认，所有数据仅供程序验收',
    primary_path=str(path), primary_sha=sha, primary_locator={'kind': 'excel', 'worksheet': '清单', 'cell_range': 'A1:F3'},
    grant_user_ids=[u.pk for u in users.values()])
batch = release.submit_native(
    owner, agreement.pk, source.pk, member_ids=[r.pk for r in rows], stage='framework_quote_attachment', business_date='2026-01-01',
    reason='模拟清单来源及价格口径已经逐项核对', idempotency_key=uuid.uuid4(), checked=True)
for role, slot in [('审核人甲', 'review_1'), ('审核人乙', 'review_2')]:
    release.review_native(users[role], batch.pk, slot=slot, outcome='accept', reason='模拟独立审核：对照原件完整核对批次清单',
                          snapshot_hash=batch.snapshot_sha256, idempotency_key=uuid.uuid4())
release.publish_native(
    users['发布人'], batch.pk, use_scope='仅模拟业务框架协议结算及历史参考使用', allow_settlement=True,
    reason='模拟第三人独立发布审核一致的清单', snapshot_hash=batch.snapshot_sha256, idempotency_key=uuid.uuid4())
proposed = formal.propose_rule(
    owner, agreement.pk, tax_mode='add', tax_rate='6', measurement_basis='按验收合格的实际工程量计量', rounding='ROUND_HALF_UP',
    rate_factor='1', fixed_adjustment='0', scope='模拟协议约定的风机及阀门维护工程', evidence_id=agreement.primary_evidence_id,
    reason='模拟约定逐行四舍五入，未税另计6%，系数1无另调', idempotency_key=uuid.uuid4())
formal.approve_rule(users['审核人甲'], proposed.pk, reason='模拟业务独立确认全部计价规则及依据', idempotency_key=uuid.uuid4())

# actual measurement workbook for the human to upload when creating the work order
mw = Workbook()
m = mw.active
m.title = '实际计量'
m.append(['项目名称', '规格型号', '单位', '工程量'])
m.append(['模拟风机', '模拟实际施工规格', '台', 4.5])
m.append(['模拟阀门', '模拟实际施工规格', '台', 2])
meas = Path('tmp/uiux/acceptance-files') / '【模拟】实际计量.xlsx'
mw.save(meas)
Path('tmp/uiux/simulation-login.json').write_text(json.dumps(logins, ensure_ascii=False, indent=1), encoding='utf8')
print('seeded agreement', agreement.pk, '| measurement file', meas)
