"""Repair report ("维修提报"): fill a short form instead of preparing an Excel first.

The form is turned into a small Excel original that is stored and registered exactly like an uploaded quantity sheet, so
provenance, independent quantity review and calculation stay on the existing controls. Suggestions never pick for the person.

Saving is all-or-nothing: the number is assigned by the server inside the save transaction, database records roll back together,
and files written for an attempt are removed when that attempt fails.
"""
import hashlib
import logging
import os
import stat
import time
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import OperationalError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from backend.core.models import BusinessAction, PricePublication, RuleVersion, WorkOrder
from backend.ingestion.storage import LocalStorage
from backend.pricing import contract_release as prices
from backend.settlement import services as settlement
from backend.settlement.recommend import recommend
from .business_views import EXPECTED, contract_queryset, issue_text

logger = logging.getLogger('backend.workbench.repair')
SUPPLEMENT_SLOTS = 3
RETRY_DELAYS = (0.3, 0.8, 1.5)  # seconds between attempts; four attempts in total
# (field, label, permission, always required). Every role later has to open the original, so each one needs a grant.
# The program calculates the amount from reviewed inputs, so there is no separate settlement reviewer.
ROLES = (('quantity', '工程量核查人', 'core.review_work_quantity', True),
         ('approve', '结算批准人', 'core.approve_settlement', True),
         ('extra', '协议外补充额外审核人', 'core.confirm_framework_terms', False))


def _usable(user, contract, work_date):
    cache, assets = {}, set()
    return [p for p in PricePublication.objects.filter(price__line__contract=contract).select_related('price')
            if prices.usable_publication(user, p, settlement=True, work_date=work_date, unit_source_cache=cache, verified_assets=assets)]


def _eligible(owner, contract):
    """People who hold the role's permission and can really reach this agreement; the reporter is never a reviewer."""
    users = list(get_user_model().objects.filter(is_active=True).exclude(pk=owner.pk).exclude(username__startswith='system-').order_by('username'))
    result = {}
    for field, _, permission, _ in ROLES:
        found = []
        for user in users:
            try:
                settlement.require_access(user, contract, permission)
            except PermissionDenied:
                continue
            found.append(user)
        result[field] = found
    return result


def _role_rows(eligible, data, first_open):
    """Form rows. On first open a required role with exactly one eligible person shows that person; after that the form
    shows exactly what was submitted, so an emptied choice stays empty."""
    rows = []
    for field, label, _, required in ROLES:
        people = eligible[field]
        chosen = data.get('grant_' + field, '')
        if first_open and not chosen and len(people) == 1 and required:
            chosen = str(people[0].pk)
        rows.append({'field': field, 'label': label, 'required': required, 'people': people, 'chosen': chosen})
    return rows


def _chosen_grants(eligible, data, has_extra):
    chosen = {}
    for field, label, _, required in ROLES:
        value = (data.get('grant_' + field) or '').strip()
        if not (required or has_extra):
            continue
        if not eligible[field]:
            raise ValidationError(f'当前没有可选的{label}，请联系管理员授权后再提报')
        if not value:
            raise ValidationError(f'请选择{label}')
        if value not in {str(u.pk) for u in eligible[field]}:
            raise ValidationError(f'所选{label}没有本协议的相应权限')
        chosen[field] = int(value)
    # The quantity checker may also check the supplementary rows in the same pass; the approver stays independent.
    if chosen.get('approve') in {chosen.get('quantity'), chosen.get('extra')}:
        raise ValidationError('结算批准人须独立于工程量核查人及协议外补充审核人')
    return chosen


class StagedOriginal:
    """Files written for one save attempt; discard() removes exactly what this attempt created."""

    def __init__(self):
        self.directory = Path(settings.WORKBENCH_ROOT) / 'formal-work-uploads'
        self.path = None
        self.sha = None
        self.created = False
        self.blob = None
        self.blob_created = False

    def publish(self, book):
        self.directory.mkdir(parents=True, exist_ok=True)
        temp = self.directory / (uuid.uuid4().hex + '.building')
        try:
            book.save(temp)
            self.sha = hashlib.sha256(temp.read_bytes()).hexdigest()
            self.path = self.directory / (self.sha + '.xlsx')
            store = LocalStorage(Path(settings.WORKBENCH_ROOT) / 'evidence')
            self.blob = Path(store.root) / store.key(self.sha)
            self.blob_created = not self.blob.exists()
            self.created = not self.path.exists()
            if self.created:
                os.replace(temp, self.path)
        finally:
            if temp.exists():
                temp.unlink()
        return self.path, self.sha

    def discard(self):
        for path, created in ((self.path, self.created), (self.blob, self.blob_created)):
            if path is None or not created or not path.exists():
                continue
            try:
                os.chmod(path, stat.S_IWRITE)
                path.unlink()
            except OSError:
                logger.exception('repair report: could not remove %s after a failed save', path)


def _workbook(rows, info, extras):
    from openpyxl import Workbook
    book = Workbook()
    sheet = book.active
    sheet.title = '维修提报'
    sheet.append(['序号', '项目名称', '规格型号', '单位', '工程量'])
    for index, row in enumerate(rows, 1):
        sheet.append([index, row['name'], row['specification'], row['unit'], row['quantity']])
    facts = book.create_sheet('提报信息')
    facts.append(['字段', '内容'])
    for label, value in info:
        facts.append([label, value])
    if extras:
        extra_sheet = book.create_sheet('协议外补充')
        extra_sheet.append(['补充项目', '补充单价（元，人工报价）', '补充理由及报价依据', '对应子目序号'])
        for row in extras:
            extra_sheet.append([row['name'], row['unit_price'], row['reason'], row['sheet_row']])
    return book


def _decimal(raw, label):
    try:
        value = Decimal(str(raw).strip())
    except InvalidOperation:
        raise ValidationError(f'{label}不是有效数字')
    if value <= 0:
        raise ValidationError(f'{label}必须为正数')
    return value


def _collect(data, publications):
    """Picked agreement items, supplementary items and the rows of the generated sheet."""
    picked, sheet_rows = [], []
    for pub in publications:
        raw = (data.get('qty_' + str(pub.pk)) or '').strip()
        if not raw:
            continue
        qty = _decimal(raw, f'“{pub.price.name_raw}”的工程量')
        picked.append((pub, qty))
        sheet_rows.append({'name': pub.price.name_raw, 'specification': pub.price.specification_raw or '原清单未载规格', 'unit': pub.price.unit_raw, 'quantity': format(qty, 'f')})
    extras = []
    for slot in range(1, SUPPLEMENT_SLOTS + 1):
        name = (data.get(f'x_name_{slot}') or '').strip()
        if not name:
            continue
        qty = _decimal(data.get(f'x_qty_{slot}', ''), f'协议外补充第{slot}行工程量')
        rate = _decimal(data.get(f'x_rate_{slot}', ''), f'协议外补充第{slot}行单价')
        unit = (data.get(f'x_unit_{slot}') or '').strip()
        if not unit:
            raise ValidationError(f'协议外补充第{slot}行需填写计量单位')
        spec = (data.get(f'x_spec_{slot}') or '').strip() or '未载规格'
        extras.append({'name': name, 'specification': spec, 'unit': unit, 'quantity': format(qty, 'f'), 'unit_price': format(rate, 'f'),
                       'reason': (data.get(f'x_reason_{slot}') or '').strip(), 'slot': slot})
        sheet_rows.append({'name': name, 'specification': spec, 'unit': unit, 'quantity': format(qty, 'f')})
    if not sheet_rows:
        raise ValidationError('请至少选择一个协议子目并填写工程量，或填写一条协议外补充')
    return picked, extras, sheet_rows


def _save_once(user, contract, rule, data, token, description, work_date_text, picked, extras, sheet_rows, grants):
    """One all-or-nothing attempt. Returns the work order; a repeated submit of the same form returns the first result."""
    from backend.settlement.import_work import register_repair_attachment
    stage = StagedOriginal()
    building = (data.get('building') or '').strip()
    location = (data.get('location') or '').strip()
    try:
        with transaction.atomic():
            prior = BusinessAction.objects.filter(idempotency_key=token, actor=user, target_kind='work_order').first()
            if prior:
                return WorkOrder.objects.get(pk=prior.target_id)
            key = settlement.next_work_key()
            info = [('结算单编号', key), ('提报人', user.get_username()), ('提交时间', timezone.localtime().strftime('%Y-%m-%d %H:%M:%S')),
                    ('协议', f'{contract.name} · 版本{contract.version}'), ('协议编号', contract.business_number or ''), ('楼座', building),
                    ('维修位置', location), ('实际维修日期', work_date_text), ('维修描述', description)]
            for_sheet = [{**e, 'sheet_row': len(picked) + i + 1} for i, e in enumerate(extras)]
            path, sha = stage.publish(_workbook(sheet_rows, info, for_sheet))
            observed = register_repair_attachment(user, contract, path, sha, work_key=key, grant_user_ids=grants)
            if len(observed) != len(sheet_rows):
                raise ValidationError('提报单生成的原件行数与填写不一致，请重试')
            lines = []
            for index, (pub, qty) in enumerate(picked):
                row = observed[index]
                lines.append({'publication_id': str(pub.pk), 'name': pub.price.name_raw, 'specification': pub.price.specification_raw or '原清单未载规格',
                              'unit': pub.price.unit_raw, 'quantity': format(qty, 'f'), 'measurement_evidence_id': row['measurement_evidence_id'],
                              'category': data.get('category_' + str(pub.pk), 'other'), 'upload_evidence': row['upload_evidence']})
            supplementary = []
            for offset, extra in enumerate(extras):
                row = observed[len(picked) + offset]
                supplementary.append({**{k: v for k, v in extra.items() if k != 'slot'}, 'measurement_evidence_id': row['measurement_evidence_id'],
                                      'upload_evidence': row['upload_evidence'], 'category': data.get(f"x_category_{extra['slot']}", 'other')})
            project = (building + location + '维修').strip() or description[:50]
            return settlement.create_work_order(
                user, contract.pk, rule.pk, key=key, project_name=project, work_date=work_date_text, lines=lines,
                reason='维修提报单：' + description[:300], idempotency_key=token,
                simulated_business=data.get('simulated_business') == 'yes',
                repair={'building': building, 'location': location, 'description': description, 'reporter': user.get_username()},
                supplementary=supplementary)
    except BaseException:
        stage.discard()
        raise


def _save_with_retry(*args):
    """Bounded retry for write contention; validation errors are never retried."""
    for attempt, delay in enumerate(RETRY_DELAYS + (None,), 1):
        try:
            return _save_once(*args)
        except OperationalError as exc:
            if delay is None or 'locked' not in str(exc).lower():
                trace = uuid.uuid4().hex[:8]
                logger.exception('repair report save failed trace=%s attempt=%s', trace, attempt)
                raise ValidationError(f'系统正忙，本次提报未保存，也没有生成编号。填写内容已保留，请稍后再点“保存为工单草稿”。（错误编号 {trace}）')
            logger.warning('repair report save contention attempt=%s, retrying', attempt)
            time.sleep(delay)


@login_required
@require_http_methods(['GET', 'POST'])
def repair_new(request, contract_id):
    contract = get_object_or_404(contract_queryset(request.user), pk=contract_id)
    prices.actor_for(request.user, 'core.submit_work_order')
    data = request.POST if request.method == 'POST' else request.GET
    issue = None
    work_date_text = data.get('work_date') or date.today().isoformat()
    try:
        work_date = date.fromisoformat(work_date_text)
    except ValueError:
        work_date, issue = None, '实际维修日期无效'
    description = (data.get('description') or '').strip()
    extra_query = (data.get('q') or '').strip()
    publications = _usable(request.user, contract, work_date) if work_date else []
    rule = next((r for r in RuleVersion.objects.filter(contract=contract, state='approved').order_by('-version')
                 if settlement.state('rule', r.pk) == 'approved'), None)
    suggestions = recommend(publications, description + ' ' + extra_query) if (description or extra_query) else []
    show_all = data.get('all') == '1' or request.GET.get('all') == '1'
    if show_all:
        shown_all = sorted(publications, key=lambda p: p.price.name_raw)[:300]
        suggestions = [{'publication': p, 'score': 0, 'matched': []} for p in shown_all]
    if request.method == 'POST':
        listed = {str(r['publication'].pk) for r in suggestions}
        for pub in publications:
            if str(pub.pk) not in listed and (data.get('qty_' + str(pub.pk)) or '').strip():
                suggestions.append({'publication': pub, 'score': 0, 'matched': []})
    for row in suggestions:
        row['qty'] = (data.get('qty_' + str(row['publication'].pk)) or '') if request.method == 'POST' else ''
    eligible = _eligible(request.user, contract)

    if request.method == 'POST' and data.get('action') == 'create':
        try:
            if data.get('checked') != 'yes':
                raise ValidationError('请明确核对维修信息、工程量和价格口径')
            if not description:
                raise ValidationError('请填写维修描述')
            if rule is None:
                raise ValidationError('协议尚无已独立确认的计价规则')
            picked, extras, sheet_rows = _collect(data, publications)
            grants = list(_chosen_grants(eligible, data, bool(extras)).values())
            work = _save_with_retry(request.user, contract, rule, data, uuid.UUID(data.get('request_key')), description, work_date_text,
                                    picked, extras, sheet_rows, grants)
            return redirect('workbench:business_work', work_id=work.pk)
        except EXPECTED as exc:
            issue = issue_text(exc)
    from backend.quotation.models import DISCIPLINES
    return render(request, 'workbench/business/repair_new.html', {
        'contract': contract, 'rule': rule, 'suggestions': suggestions, 'publications': publications, 'roles': _role_rows(eligible, data, request.method != 'POST'),
        'description': description, 'q': extra_query, 'building': data.get('building', ''), 'location': data.get('location', ''),
        'work_date': work_date_text, 'issue': issue, 'disciplines': DISCIPLINES, 'slots': range(1, SUPPLEMENT_SLOTS + 1),
        'request_key': data.get('request_key') if request.method == 'POST' and data.get('request_key') else uuid.uuid4(), 'posted': data, 'show_all': show_all,
        'extras': [{'slot': n, **{k: (data.get(f'x_{k}_{n}') or '') for k in ('name', 'spec', 'unit', 'qty', 'rate', 'reason')}} for n in range(1, SUPPLEMENT_SLOTS + 1)],
        'nav': 'framework'}, status=400 if issue else 200)
