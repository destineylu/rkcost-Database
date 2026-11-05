"""附件5《供应商管理台账及存量清理表》: export, import and the transition worksheet.

Import creates records only: an existing entity (same credit code) is never overwritten, and an
imported qualification starts as 申请中 with the sheet's status kept as a proposal. Turning a
proposal into a status is a 附件6 matter, submitted from the transition worksheet.
"""
import io
from datetime import date, datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from openpyxl import Workbook, load_workbook

from . import lifecycle, policy
from .models import STATUSES, Supplier, SupplierCategory, SupplierLicense, SupplierProfile, SupplierQualification

STATUS_BY_LABEL = {label: key for key, label in STATUSES}
RISK_BY_LABEL = {'高': 'high', '中': 'medium', '低': 'low'}

SHEETS = {
    '主体主档': ['供应商编码', '供应商名称', '统一社会信用代码', '法定代表人', '实际控制人', '注册地址', '联系人', '联系电话',
               '收款及税务信息', '来源', '建档日期', '最近更新时间', '内部唯一编码'],
    '品类资格': ['供应商编码', '供应商名称', '品类编码', '一级品类', '二级品类', '三级品类', '服务区域', '主办部门', '风险等级', '准入结论',
               '试用日期', '有效日期', '资质状态', '生命周期状态'],
    '证照记录': ['供应商编码', '供应商名称', '证照名称', '证照编号', '发证机关', '适用品类编码', '签发日', '到期日', '关键性',
               '证照附件/存档位置', '核验日期', '审核状态', '责任人', '状态'],
    '合作及评价': ['供应商编码', '供应商名称', '合同编号', '合同/项目', '金额', '服务范围', '起止日期', '质保期', '合同负责人',
                '评价触发日期', '评价日期', '评价分数', '单次档位', '整改及复核结论'],
    '生命周期及风险': ['供应商编码', '供应商名称', '品类', '状态', '变更原因', '临时执行', '审批事项', '变更时间'],
}


def text(value):
    if value is None:
        return ''
    if isinstance(value, (date, datetime)):
        return value.strftime('%Y-%m-%d')
    return str(value).strip()


def export_workbook(sensitive=False):
    book = Workbook()
    book.remove(book.active)
    sheets = {name: book.create_sheet(name) for name in SHEETS}
    for name, headers in SHEETS.items():
        sheets[name].append(headers)
    today = date.today()
    for s in Supplier.objects.all().prefetch_related('qualifications__category', 'licenses__categories', 'contracts__evaluations'):
        profile = SupplierProfile.objects.filter(supplier=s).first()
        finance = (f'{profile.tax_info} {profile.bank_name} {profile.bank_account}'.strip() if profile and sensitive else ('（受限，需敏感资料权限）' if profile and (profile.bank_account or profile.tax_info) else ''))
        sheets['主体主档'].append([s.supplier_code, s.name, s.unified_credit_code, profile.legal_representative if profile else '',
                                profile.actual_controller if profile else '', profile.registered_address if profile else '', s.contact_name, s.contact_phone,
                                finance, profile.get_source_display() if profile and profile.source else '', text(s.created_at.date()),
                                text(profile.updated_at.date()) if profile else '', '' if s.unified_credit_code else s.supplier_code])
        for q in s.qualifications.all():
            licenses = [l for l in s.licenses.all() if l.is_key]
            expired = any(l.expires_on and l.expires_on < today for l in licenses)
            sheets['品类资格'].append([s.supplier_code, s.name, q.category.code, q.category.level1, q.category.level2, q.category.level3,
                                    q.service_area, q.lead_department, q.get_risk_level_display(), q.admission_conclusion, text(q.trial_since),
                                    text(q.effective_since), '已失效' if expired else ('有效' if licenses else '未登记关键资质'), q.get_status_display()])
        for l in s.licenses.all():
            reminder = policy.license_reminder(l, today)
            sheets['证照记录'].append([s.supplier_code, s.name, l.license_type, l.number, l.issuer, '、'.join(c.code for c in l.categories.all()),
                                    text(l.issued_on), text(l.expires_on), '关键' if l.is_key else '非关键', l.file_reference, text(l.verified_on),
                                    l.get_review_state_display(), l.responsible.username if l.responsible else '', reminder['stage'] if reminder else '有效'])
        for c in s.contracts.exclude(record_state='void'):
            perf = getattr(c, 'performance', None)
            evaluations = list(c.evaluations.filter(state='confirmed')) or [None]
            for e in evaluations:
                rect = '；'.join(r.get_review_conclusion_display() or '未关闭' for r in e.rectifications.all()) if e else ''
                sheets['合作及评价'].append([s.supplier_code, s.name, c.contract_number, c.title, str(c.base_amount), perf.service_scope if perf else '',
                                          f'{text(perf.start_date)}～{text(perf.end_date)}' if perf else '', text(perf.warranty_until) if perf else '',
                                          perf.owner_name if perf else '', text(perf.evaluation_due) if perf else '', text(e.confirmed_at.date()) if e else '',
                                          str(e.total) if e else '', e.grade if e else '', rect])
        for change in s.status_changes.all().select_related('qualification__category', 'approval'):
            sheets['生命周期及风险'].append([s.supplier_code, s.name, str(change.qualification.category) if change.qualification else '主体',
                                       dict(STATUSES).get(change.to_status, change.to_status), change.reason, '是' if change.temporary else '',
                                       change.approval.title if change.approval else '', text(change.created_at)])
    for sheet in book.worksheets:
        for column in sheet.columns:
            sheet.column_dimensions[column[0].column_letter].width = 16
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def rows_of(sheet):
    values = list(sheet.iter_rows(values_only=True))
    if not values:
        return []
    headers = [text(h) for h in values[0]]
    return [dict(zip(headers, [text(v) for v in row])) for row in values[1:] if any(v not in (None, '') for v in row)]


def parse_date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10].replace('/', '-').replace('.', '-'))
    except ValueError:
        raise ValidationError(f'日期“{value}”格式应为 2026-01-31')


@transaction.atomic
def import_workbook(actor, upload):
    """Creates entities, qualifications and licences from an 附件5 workbook; reports what it skipped and why."""
    actor = lifecycle.need(actor, 'manage_supplier_records')
    try:
        book = load_workbook(upload, read_only=True, data_only=True)
    except Exception as exc:
        raise ValidationError('不是可读取的 .xlsx 工作簿') from exc
    report = {'created': [], 'skipped': [], 'qualifications': 0, 'licenses': 0}
    by_code = {}
    if '主体主档' in book.sheetnames:
        for n, row in enumerate(rows_of(book['主体主档']), 2):
            name, credit = row.get('供应商名称', ''), row.get('统一社会信用代码', '')
            if not name:
                report['skipped'].append(f'主体主档第{n}行：缺供应商名称')
                continue
            existing = Supplier.objects.filter(unified_credit_code=credit).first() if credit else None
            if existing:
                report['skipped'].append(f'主体主档第{n}行：{name} 的统一社会信用代码已存在（{existing.name}），未覆盖')
                by_code[row.get('供应商编码') or existing.supplier_code] = existing
                continue
            if not credit and Supplier.objects.filter(name=name).exists():
                report['skipped'].append(f'主体主档第{n}行：{name} 无信用代码且名称已存在，须先人工核查是否同一主体')
                continue
            code = row.get('供应商编码') or row.get('内部唯一编码') or ''
            if not code or Supplier.objects.filter(supplier_code=code).exists():
                code = 'SUP-' + __import__('uuid').uuid4().hex[:10].upper()
            supplier = Supplier.objects.create(supplier_code=code, name=name, unified_credit_code=credit,
                                               contact_name=row.get('联系人', '')[:100], contact_phone=row.get('联系电话', '')[:80])
            SupplierProfile.objects.create(supplier=supplier, legal_representative=row.get('法定代表人', '')[:100],
                                           actual_controller=row.get('实际控制人', '')[:200], registered_address=row.get('注册地址', '')[:300],
                                           tax_info=row.get('收款及税务信息', ''))
            lifecycle.log(actor, 'supplier_ledger_import', supplier, {'row': n, 'source': '附件5导入'})
            by_code[row.get('供应商编码') or code] = supplier
            report['created'].append(name)
    def find(row):
        return by_code.get(row.get('供应商编码')) or Supplier.objects.filter(supplier_code=row.get('供应商编码')).first() or \
            Supplier.objects.filter(name=row.get('供应商名称')).first()
    if '品类资格' in book.sheetnames:
        for n, row in enumerate(rows_of(book['品类资格']), 2):
            supplier, category = find(row), SupplierCategory.objects.filter(code=row.get('品类编码')).first()
            if not supplier or not category:
                report['skipped'].append(f'品类资格第{n}行：' + ('找不到供应商' if not supplier else f"品类编码“{row.get('品类编码')}”不在附件1目录中"))
                continue
            if SupplierQualification.objects.filter(supplier=supplier, category=category).exists():
                report['skipped'].append(f'品类资格第{n}行：{supplier.name} 已有该品类资格，未覆盖')
                continue
            proposed = STATUS_BY_LABEL.get(row.get('生命周期状态', ''), '')
            SupplierQualification.objects.create(supplier=supplier, category=category, service_area=row.get('服务区域', ''),
                                                 lead_department=row.get('主办部门') or category.lead_department,
                                                 risk_level=RISK_BY_LABEL.get(row.get('风险等级'), category.default_risk), status='applying',
                                                 admission_conclusion=('导入建议状态：' + row['生命周期状态'] if proposed else '') + ('；' + row['准入结论'] if row.get('准入结论') else ''))
            report['qualifications'] += 1
    if '证照记录' in book.sheetnames:
        for n, row in enumerate(rows_of(book['证照记录']), 2):
            supplier = find(row)
            if not supplier or not row.get('证照名称'):
                report['skipped'].append(f'证照记录第{n}行：' + ('找不到供应商' if not supplier else '缺证照名称'))
                continue
            expires = parse_date(row.get('到期日'))
            if SupplierLicense.objects.filter(supplier=supplier, license_type=row['证照名称'][:120], number=row.get('证照编号', '')[:120], expires_on=expires).exists():
                report['skipped'].append(f"证照记录第{n}行：{supplier.name} 已登记相同证照（{row['证照名称'][:20]} {row.get('证照编号', '')}），未重复登记")
                continue
            license = SupplierLicense.objects.create(supplier=supplier, license_type=row['证照名称'][:120], number=row.get('证照编号', '')[:120],
                                                     issuer=row.get('发证机关', '')[:200], issued_on=parse_date(row.get('签发日')),
                                                     expires_on=expires, is_key=row.get('关键性') == '关键',
                                                     file_reference=row.get('证照附件/存档位置', '')[:500], source_note='附件5导入，待核验')
            codes = [c for c in row.get('适用品类编码', '').replace('，', '、').replace(',', '、').split('、') if c]
            license.categories.set(SupplierCategory.objects.filter(code__in=codes))
            report['licenses'] += 1
    return report


def transition_rows(today=None):
    """制度 11.2 存量清理：每个供应商的现状和建议的过渡处理。建议不是结论，要按附件6提交审批。"""
    today = today or date.today()
    rows = []
    for s in Supplier.objects.all().prefetch_related('qualifications__category', 'licenses', 'contracts'):
        qualifications = list(s.qualifications.all())
        key = [l for l in s.licenses.all() if l.is_key]
        key_ok = bool(key) and not any(l.expires_on and l.expires_on < today for l in key)
        last = policy.last_cooperation(s)
        months = policy.months_between(last, today) if last else None
        evaluated = s.evaluations.filter(state='confirmed').exists()
        duplicate = (not s.unified_credit_code) or Supplier.objects.filter(name=s.name).exclude(pk=s.pk).exists()
        if not qualifications:
            suggestion, kind = '先登记品类资格（附件1分类）', ''
        elif months is not None and months >= 36:
            suggestion, kind = '长期未合作，建议休眠', 'dormant'
        elif months is not None and months < 36 and key_ok:
            suggestion, kind = '材料完整且仍合作，建议转为有效', 'transition'
        elif months is not None and months < 36:
            suggestion, kind = '正在合作但材料不完整，建议待补正或限期整改，不得未评估即停用', 'pending_fix'
        else:
            suggestion, kind = '尚未合作或无履约数据，按储备和N级管理', ''
        rows.append({'supplier': s, 'qualifications': qualifications, 'duplicate': duplicate, 'key_ok': key_ok, 'last': last, 'months': months,
                     'evaluated': evaluated, 'suggestion': suggestion, 'kind': kind})
    return rows
