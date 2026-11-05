"""Rules of 《供应商管理制度》V2.0 that the program calculates. No function here writes data.

Every threshold, weight and table below is taken from the policy text or its attachments; the
section is named next to it. Decisions (approval, confirmation, status) stay with people.
"""
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

ONE = Decimal('0.1')
CENT = Decimal('0.01')

# 附件3 二、定性指标五档评分标准
LEVELS = {'excellent': ('优秀', Decimal('1.00')), 'good': ('良好', Decimal('0.85')), 'pass': ('合格', Decimal('0.70')),
          'improve': ('待改进', Decimal('0.50')), 'fail': ('不合格', Decimal('0'))}

# 附件3 三、通用指标（70分，12项）
GENERAL = [
    ('G01', '合同及技术要求符合性', 12, '合同、技术要求、验收单、检测报告'),
    ('G02', '验收及缺陷控制', 8, '验收记录、问题清单、返工记录'),
    ('G03', '成果稳定性', 5, '运行记录、投诉、质保记录'),
    ('G04', '计划节点完成', 8, '计划、签收、进度及完工记录'),
    ('G05', '日常及紧急响应', 7, '报修、工单、沟通和到场记录'),
    ('G06', '沟通协同', 4, '会议纪要、邮件、资料记录'),
    ('G07', '问题整改闭环', 6, '整改通知、回复、复核记录'),
    ('G08', '价格及变更合理性', 5, '报价、比价、变更、签证资料'),
    ('G09', '结算及票据配合', 5, '对账单、结算单、发票记录'),
    ('G10', '合同及承诺履行', 4, '合同、承诺书、履约记录'),
    ('G11', '安全、环保与现场纪律', 4, '检查记录、事故及违规记录'),
    ('G12', '资质及信息维护', 2, '证照、变更申请、更新记录'),
]
# Quantitative tables (附件3 表2—表4): (lower bound %, score), first match wins; table score is for the original maximum.
QUANT = {
    'first_acceptance': [(Decimal('99'), Decimal('8.0')), (Decimal('97'), Decimal('6.8')), (Decimal('94'), Decimal('5.6')), (Decimal('90'), Decimal('4.0')), (Decimal('0'), Decimal('0'))],
    'plan_completion': [(Decimal('100'), Decimal('7.0')), (Decimal('98'), Decimal('6.0')), (Decimal('95'), Decimal('4.9')), (Decimal('90'), Decimal('3.5')), (Decimal('0'), Decimal('0'))],
    'first_fix': [(Decimal('95'), Decimal('7.0')), (Decimal('90'), Decimal('6.0')), (Decimal('85'), Decimal('4.9')), (Decimal('75'), Decimal('3.5')), (Decimal('0'), Decimal('0'))],
}
QUANT_LABELS = {'first_acceptance': '首次验收合格率（%）', 'plan_completion': '预防性维保计划完成率（%）', 'first_fix': '故障一次修复率（%）'}
# 附件3 四、品类专项指标（30分，各5项）：(code, name, max, quantitative key or None)
SPECIAL = {
    '4.1': [('S1', '规格型号及技术参数符合性', 8, None), ('S2', '首次验收合格率', 8, 'first_acceptance'),
            ('S3', '批次一致性和质量追溯', 5, None), ('S4', '包装、运输及仓储保护', 4, None), ('S5', '退换货、质保及售后能力', 5, None)],
    '4.2': [('S1', '项目组织及专业人员配置', 5, None), ('S2', '关键工艺和施工过程控制', 8, None), ('S3', '材料设备报验及使用控制', 6, None),
            ('S4', '隐蔽工程和竣工资料', 5, None), ('S5', '成品保护及质保履行', 6, None)],
    '4.3': [('S1', '预防性维保计划完成率', 7, 'plan_completion'), ('S2', '故障一次修复率', 7, 'first_fix'), ('S3', '设备恢复及故障控制能力', 6, None),
            ('S4', '备品备件及更换管理', 4, None), ('S5', '维保、召修及设备档案', 6, None)],
    '4.4': [('S1', '专业准确性', 8, None), ('S2', '成果完整性和规范性', 6, None), ('S3', '方案可实施性', 6, None),
            ('S4', '审查意见及修改闭环', 5, None), ('S5', '专业支持及知识转移', 5, None)],
    '4.5': [('S1', '方案创意及需求匹配度', 7, None), ('S2', '资源组织及落地能力', 6, None), ('S3', '现场执行和流程控制', 7, None),
            ('S4', '应急预案和突发处置', 5, None), ('S5', '成果交付和传播效果', 5, None)],
    '4.6': [('S1', '专业方案及资源匹配', 7, None), ('S2', '服务对象覆盖和完成率', 6, None), ('S3', '服务过程准确性', 6, None),
            ('S4', '信息、隐私及资料管理', 6, None), ('S5', '后续支持和问题解决', 5, None)],
}
GRADE_LABELS = {'A': 'A 优选', 'B': 'B 合格', 'C': 'C 条件合格', 'D': 'D 不合格', 'N': 'N 未评级'}
ORDER = 'ABCDN'


def one(value):
    return Decimal(value).quantize(ONE, rounding=ROUND_HALF_UP)


def grade_for(score):
    """制度 7.2 / 附件3 五."""
    if score is None:
        return 'N'
    score = Decimal(score)
    return 'A' if score >= 90 else 'B' if score >= 75 else 'C' if score >= 60 else 'D'


def cap_grade(grade, ceiling):
    """The lower of two grades (A best, D worst); N is never raised."""
    if grade == 'N':
        return 'N'
    return grade if ORDER.index(grade) >= ORDER.index(ceiling) else ceiling


def quantitative(key, percent, maximum, original):
    for bound, points in QUANT[key]:
        if percent >= bound:
            # Plan completion needs exactly 100% for the top band.
            return one(points * Decimal(maximum) / Decimal(original))
    return Decimal('0')


def indicator_rows(table):
    rows = [{'code': c, 'name': n, 'max': m, 'group': 'general', 'evidence_hint': e, 'quant': None} for c, n, m, e in GENERAL]
    rows += [{'code': c, 'name': n, 'max': m, 'group': 'special', 'evidence_hint': '', 'quant': q} for c, n, m, q in SPECIAL[table]]
    return rows


def score_evaluation(table, inputs, *, redistribution_reason='', duplicate_note='', redline=False):
    """附件3 计算：单项=满分×档位比例（或量化表），合计 70+30，一位小数。

    inputs: {code: {'level': 'good'|..., 'value': percent, 'na': bool, 'evidence': str, 'issue': str, 'max': override, 'major_error': bool}}
    Returns the scored rows, subtotals, grade and the errors that block confirmation.
    """
    if table not in SPECIAL:
        raise ValueError('专项评价表应为 4.1 至 4.6')
    rows, errors = indicator_rows(table), []
    special = [r for r in rows if r['group'] == 'special']
    na = [r for r in special if inputs.get(r['code'], {}).get('na')]
    if any(inputs.get(r['code'], {}).get('na') for r in rows if r['group'] == 'general'):
        errors.append('通用指标适用于全部供应商，不能标为不适用')
    # 不适用指标不得直接给满分：分值在同一专项内部重新分配，专项总分仍为30分。
    if na:
        if len(redistribution_reason.strip()) < 4:
            errors.append('有不适用的专项指标，须经主办部门负责人确认并写明重新分配理由')
        applicable = [r for r in special if r not in na]
        if not applicable:
            errors.append('专项指标不能全部不适用，请改选更匹配的专项表')
        overrides = {r['code']: inputs.get(r['code'], {}).get('max') for r in applicable}
        if all(v not in (None, '') for v in overrides.values()) and applicable:
            for r in applicable:
                r['max'] = one(overrides[r['code']])
        elif applicable:
            base = sum(Decimal(r['max']) for r in applicable)
            running = Decimal('0')
            for r in applicable[:-1]:
                r['max'] = one(Decimal(r['max']) * 30 / base)
                running += r['max']
            applicable[-1]['max'] = Decimal('30') - running
        for r in na:
            r['max'] = Decimal('0')
        if applicable and sum(Decimal(r['max']) for r in applicable) != 30:
            errors.append('重新分配后的专项分值合计必须为30分')
    original = {c: m for c, _, m, _ in SPECIAL[table]}
    for row in rows:
        data = inputs.get(row['code'], {})
        row['max'] = Decimal(row['max'])
        row['evidence'] = (data.get('evidence') or '').strip()
        row['issue'] = (data.get('issue') or '').strip()
        row['na'] = bool(data.get('na')) and row['group'] == 'special'
        row['level'] = data.get('level') or ''
        row['value'] = data.get('value')
        if row['na']:
            row['score'] = Decimal('0')
            continue
        if row['quant'] and data.get('value') not in (None, ''):
            try:
                percent = Decimal(str(data['value']))
            except ArithmeticError:
                errors.append(f"{row['name']}：请填写百分比数字")
                percent = None
            if percent is not None and not Decimal('0') <= percent <= Decimal('100'):
                errors.append(f"{row['name']}：百分比应在 0 至 100 之间")
                percent = None
            row['score'] = quantitative(row['quant'], percent, row['max'], original[row['code']]) if percent is not None else Decimal('0')
        elif row['level'] in LEVELS:
            row['score'] = one(row['max'] * LEVELS[row['level']][1])
        else:
            row['score'] = Decimal('0')
            errors.append(f"{row['name']}：请选择评价档位" + ('或填写实际数据' if row['quant'] else ''))
        # 4.4：因专业错误导致重大返工、审批退回或决策错误的，专业准确性原则上不得超过4分。
        if table == '4.4' and row['code'] == 'S1' and data.get('major_error') and row['score'] > 4:
            row['score'] = Decimal('4.0')
            row['capped'] = '重大专业错误，按附件3不超过4分'
        if not row['evidence']:
            errors.append(f"{row['name']}：须填写事实、数据或证据索引")
    # 同一事实不在通用与专项之间重复扣分。
    deducted = {}
    for row in rows:
        if row['issue'] and not row['na'] and row['score'] < row['max']:
            deducted.setdefault(row['issue'], set()).add(row['group'])
    repeated = [issue for issue, groups in deducted.items() if len(groups) > 1]
    if repeated and len(duplicate_note.strip()) < 4:
        errors.append('同一问题在通用和专项指标中都扣了分：' + '、'.join(repeated) + '。请只在最匹配的一项扣分，或说明各自后果')
    general = one(sum(r['score'] for r in rows if r['group'] == 'general'))
    special_score = one(sum(r['score'] for r in rows if r['group'] == 'special'))
    total = one(general + special_score)
    return {'rows': rows, 'general': general, 'special': special_score, 'total': total,
            'grade': grade_for(total), 'errors': errors, 'repeated': repeated,
            'redline': redline, 'needs_rectification': total < 60}


def capped_weights(amounts):
    """附件4 计算说明 3：单合同权重不超过50%，超出部分按其余合同的金额比例分摊，直至都不超过50%。"""
    total = sum(amounts)
    if total <= 0:
        raise ValueError('权重基数必须大于0')
    weights = [Decimal(a) / total for a in amounts]
    if len(weights) == 1:
        return weights
    capped = set()
    while True:
        over = [i for i, w in enumerate(weights) if w > Decimal('0.5') and i not in capped]
        if not over:
            return weights
        for i in over:
            capped.add(i)
            weights[i] = Decimal('0.5')
        free = [i for i in range(len(weights)) if i not in capped]
        remaining = Decimal('1') - Decimal('0.5') * len(capped)
        if not free or remaining <= 0:
            return weights
        base = sum(Decimal(amounts[i]) for i in free)
        if base <= 0:
            return weights
        for i in free:
            weights[i] = remaining * Decimal(amounts[i]) / base


def response_rate(invitations):
    """制度 5.1：合理拒投不计入有效邀请，也不计入应邀。"""
    counted = [i for i in invitations if i['effective'] and not i['reasonable_refusal']]
    if not counted:
        return None, 0, 0
    responded = sum(1 for i in counted if i['responded'])
    return (Decimal(responded) * 100 / len(counted)).quantize(CENT, rounding=ROUND_HALF_UP), len(counted), responded


def annual_rating(evaluations, *, method='auto', invitations=(), redline=False):
    """附件4 年度综合评级.

    evaluations: [{'id', 'contract', 'score', 'settlement', 'workload', 'crosses_year', 'one_off_low_risk'}] — confirmed ones of the year.
    method: auto | amount | workload | equal | single. Equal and workload need 附件6 approval, which the caller records.
    """
    notes, caps = [], []
    rate, effective, responded = response_rate(list(invitations))
    result = {'response_rate': str(rate) if rate is not None else None, 'effective_invitations': effective, 'responded': responded}
    if not evaluations:
        return {**result, 'method': 'none', 'score': None, 'grade': 'N', 'rows': [], 'caps': [], 'notes': ['无有效履约评价数据，评为N'], 'errors': []}
    errors = []
    # 附件4 计算说明1：低风险一次性货物、常规咨询，或只有一份合同且不跨年的，直接采用该次分数。
    single_ok = len(evaluations) == 1 and (not evaluations[0].get('crosses_year') or bool(evaluations[0].get('one_off_low_risk')))
    if method == 'auto':
        if single_ok:
            method = 'single'
        elif all(e.get('settlement') not in (None, '') and Decimal(str(e['settlement'])) > 0 for e in evaluations):
            method = 'amount'
        else:
            errors.append('有合同缺少本年度验收对应的结算金额：请补齐金额，或经授权改用等权或工作量')
            method = 'amount'
    rows = [{'id': e['id'], 'contract': e['contract'], 'score': Decimal(str(e['score']))} for e in evaluations]
    if method == 'single':
        if not single_ok:
            errors.append('只有一份合同且不跨年，或低风险一次性货物、常规咨询，才能直接采用该次分数')
        score = rows[0]['score']
        rows[0]['weight'] = Decimal('1')
        notes.append('直接采用该次评价分数，不加权，不适用50%上限')
    elif method == 'equal':
        score = sum(r['score'] for r in rows) / len(rows)
        for r in rows:
            r['weight'] = Decimal('1') / len(rows)
        notes.append('等权：各合同评价得分算术平均，不适用50%上限')
    else:
        key = 'settlement' if method == 'amount' else 'workload'
        bases = []
        for e in evaluations:
            try:
                value = Decimal(str(e.get(key)))
            except ArithmeticError:
                value = Decimal('0')
            if value <= 0:
                errors.append(f"{e['contract']}：缺少{'本年度结算金额' if key == 'settlement' else '工作量'}")
            bases.append(max(value, Decimal('0')))
        if sum(bases) <= 0 or errors:
            # A missing amount is completed or the method changed with approval; nothing is guessed.
            return {**result, 'method': method, 'score': None, 'grade': 'N', 'rows': rows, 'caps': [], 'notes': notes, 'errors': errors or ['权重基数为0']}
        weights = capped_weights(bases)
        for r, base, w in zip(rows, bases, weights):
            r['base'], r['weight'] = base, w
        score = sum(r['score'] * r['weight'] for r in rows)
        notes.append(('合同金额' if method == 'amount' else '工作量') + '加权，单合同权重不超过50%，超出部分按其余合同比例分摊')
    score = Decimal(score).quantize(CENT, rounding=ROUND_HALF_UP)
    for r in rows:
        r['weight'] = Decimal(r['weight']).quantize(Decimal('0.0001'), rounding=ROUND_HALF_UP)
        r['weighted'] = (r['score'] * r['weight']).quantize(CENT, rounding=ROUND_HALF_UP)
    grade = grade_for(score)
    if any(r['score'] < 60 for r in rows):
        grade = cap_grade(grade, 'C')
        caps.append('存在单次有效评价低于60分，年度等级最高为C（制度6.7）')
    if rate is not None and rate < 50:
        grade = cap_grade(grade, 'B')
        caps.append(f'年度响应率 {rate}% 低于50%，年度等级最高为B（制度5.1）')
    if redline:
        notes.append('存在红线线索：红线事项不以普通得分作出处理结论，须另行启动风险调查和审批（制度8.1）')
    return {**result, 'method': method, 'score': score, 'grade': grade, 'rows': rows, 'caps': caps, 'notes': notes, 'errors': errors}


def months_between(start, end):
    return (end.year - start.year) * 12 + end.month - start.month - (1 if end.day < start.day else 0)


def license_reminder(license, today=None):
    """制度 5.3：关键资质到期前90/60/30/7日各提醒一次；非关键证照到期前30日提醒一次。"""
    today = today or date.today()
    if not license.expires_on:
        return None
    days = (license.expires_on - today).days
    if days < 0:
        return {'days': days, 'stage': '已过期', 'level': 'expired',
                'action': '关键资质已失效：登记风险，按附件6对相应品类发起限制或暂停审批' if license.is_key else '非关键证照逾期：进入待补正'}
    marks = (90, 60, 30, 7) if license.is_key else (30,)
    stage = next((m for m in sorted(marks) if days <= m), None)
    if stage is None:
        return None
    return {'days': days, 'stage': f'到期前{stage}日内', 'level': 'urgent' if stage <= 30 else 'notice', 'action': '提醒供应商更新证照并上传新证'}


def last_cooperation(supplier):
    """The later of contract end and warranty expiry; the signing date when nothing else is known."""
    latest = None
    for contract in supplier.contracts.exclude(record_state='void'):
        perf = getattr(contract, 'performance', None)
        candidates = [d for d in ((perf.warranty_until, perf.end_date) if perf else ()) if d] or [contract.signed_date]
        moment = max(d for d in candidates if d) if any(candidates) else None
        if moment and (latest is None or moment > latest):
            latest = moment
    return latest


def cooperation_warning(supplier, since=None, today=None):
    """制度 5.4、4.5：满24个月无合作作未合作预警；满36个月原则上转休眠（须审批）。"""
    today = today or date.today()
    base = last_cooperation(supplier) or since
    if not base:
        return None
    months = months_between(base, today)
    if months >= 36:
        return {'months': months, 'level': 'dormant', 'text': f'已{months}个月无合作，原则上转为休眠（需按附件6审批）'}
    if months >= 24:
        return {'months': months, 'level': 'warning', 'text': f'已{months}个月无合作，作未合作预警'}
    return None


def working_days_after(start, days):
    """N working days after a date (Mon–Fri; public holidays are not known to the system)."""
    current, left = start, days
    while left:
        current += timedelta(days=1)
        if current.weekday() < 5:
            left -= 1
    return current


def trial_check(qualification, today=None):
    """制度 4.5：试用转有效的条件逐项核对。Returns (all passed, [(passed, text)])."""
    from .models import Rectification, SupplierEvaluation
    today = today or date.today()
    evaluations = list(SupplierEvaluation.objects.filter(supplier=qualification.supplier, state='confirmed')
                       .filter(qualification=qualification).select_related('contract'))
    contracts = {e.contract_id: e.contract for e in evaluations}
    projects = {c.project_id for c in contracts.values()}
    amount = sum((c.base_amount for c in contracts.values()), Decimal('0'))
    all_80 = bool(evaluations) and all(e.total >= 80 for e in evaluations)
    checks = []
    if qualification.risk_level == 'high':
        checks.append((amount >= 100000 or len(projects) >= 2, f'高风险品类：试用期累计履约金额≥10万元或完成≥2个项目（现为 {amount} 元、{len(projects)} 个项目）'))
        checks.append((all_80, f'各次履约评价均不低于80分（已确认评价 {len(evaluations)} 次）'))
    else:
        checks.append((bool(projects) and all_80, f'完成一个项目且评价不低于80分（已确认评价 {len(evaluations)} 次）'))
    key = [l for l in qualification.supplier.licenses.filter(is_key=True) if not l.categories.exists() or l.categories.filter(pk=qualification.category_id).exists()]
    expired = [l for l in key if l.expires_on and l.expires_on < today]
    checks.append((bool(key) and not expired, '关键资质有效' + ('' if key else '（未登记关键资质）') + ('（已过期：' + '、'.join(l.license_type for l in expired) + '）' if expired else '')))
    open_major = Rectification.objects.filter(supplier=qualification.supplier, closed_at__isnull=True).exclude(review_conclusion='passed')
    redline = qualification.supplier.performance_events.filter(redline=True).exists() or SupplierEvaluation.objects.filter(supplier=qualification.supplier, redline=True).exists()
    checks.append((not open_major.exists(), '无未关闭的整改事项' + (f'（未关闭 {open_major.count()} 项）' if open_major.exists() else '')))
    checks.append((not redline, '无红线事件'))
    return all(ok for ok, _ in checks), checks


def duplicate_findings(name, credit_code='', controller='', bank_account='', exclude=None):
    """制度 3.4：以统一社会信用代码查重；名称、账户、实际控制人重复时先核查关联关系。"""
    from .models import BusinessMasterCandidate, Supplier, SupplierProfile
    found = []
    suppliers = Supplier.objects.exclude(pk=exclude) if exclude else Supplier.objects.all()
    if credit_code:
        for s in suppliers.filter(unified_credit_code=credit_code):
            found.append({'level': 'block', 'text': f'统一社会信用代码与已有供应商“{s.name}”（{s.supplier_code}）相同，同一主体不得重复建档', 'supplier': s})
    for s in suppliers.filter(name=name.strip()) if name.strip() else []:
        if not credit_code or s.unified_credit_code != credit_code:
            found.append({'level': 'check', 'text': f'名称与已有供应商“{s.name}”（{s.supplier_code}）相同，须核查是否同一主体或关联主体', 'supplier': s})
    profiles = SupplierProfile.objects.exclude(supplier=exclude) if exclude else SupplierProfile.objects.all()
    if bank_account:
        for p in profiles.filter(bank_account=bank_account):
            found.append({'level': 'check', 'text': f'收款账户与“{p.supplier.name}”相同，须核查关联关系', 'supplier': p.supplier})
    if controller:
        for p in profiles.filter(actual_controller=controller):
            found.append({'level': 'check', 'text': f'实际控制人与“{p.supplier.name}”相同，须核查关联关系', 'supplier': p.supplier})
    if name.strip() and BusinessMasterCandidate.objects.filter(kind='supplier', title=name.strip()).exists():
        found.append({'level': 'info', 'text': '历史合同资料中出现过这个名称，可用 AI 助手查阅相关合同'})
    return found


def blacklist_findings(name, credit_code='', today=None):
    from .models import SupplierProfile
    today = today or date.today()
    found = []
    for p in SupplierProfile.objects.filter(blacklisted=True).select_related('supplier'):
        active = p.blacklist_until is None or p.blacklist_until >= today
        same = (credit_code and p.supplier.unified_credit_code == credit_code) or p.supplier.name == name.strip() or (name.strip() and name.strip() in p.blacklist_scope)
        if active and same:
            found.append({'level': 'block', 'text': f'“{p.supplier.name}”处于黑名单有效期内' + (f'（至 {p.blacklist_until}）' if p.blacklist_until else '（无期限）') + '，不得准入'})
    return found
