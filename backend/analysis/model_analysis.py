"""Authorized model layer of the cost report: breakdown, price classification and narrative.

The database supplies prices, the program calculates, the model analyses. In full-data mode
(the default, by business decision) the model sees the requirement as written and every price,
statistic, project, supplier and source location of the candidates; it may promote or demote a
comparison group and recommend a unit price. In restricted mode it sees desensitized features
only and may only narrow. Either way a number it writes must be traceable to the evidence or to
arithmetic it shows (model_numbers), amounts are computed by the program, and any failure leaves
the local report intact.
"""
import re
from django.conf import settings
from django.core.exceptions import ValidationError
from . import model_numbers, model_runtime

CATEGORIES = ('拆除', '供货', '安装', '供货并安装', '其他')
CLASSES = ('可比', '参考', '不适用')
MAX_GROUPS = 14
MAX_REFERENCES = 4
# With prices visible the model needs more of the evidence to judge it.
MAX_GROUPS_FULL = 20
MAX_REFERENCES_FULL = 8
ROWS_PER_GROUP = 5
REVIEW_LIMIT = 12000
SECTIONS = ('overview', 'breakdown', 'comparison', 'craft')
SECTIONS_FULL = SECTIONS + ('cost', 'conclusion')
FULL_PAYLOAD_LIMIT = 50000


def full_data():
    """Whether the model receives complete evidence; a business decision, on unless set off."""
    return getattr(settings, 'ANALYSIS_MODEL_FULL_DATA', True)


def source_label(row):
    path = str(row.get('path') or '').replace('\\', '/').rsplit('/', 1)[-1]
    return f'{path} · {row.get("sheet") or ""} · 第{row.get("row")}行'


def row_payload(row, rid):
    """One historical price in full: what it is, what it cost, where it came from."""
    return {'id': rid, '名称': str(row['item'])[:100], '规格': ('' if row.get('spec') == 'UNKNOWN' else str(row.get('spec') or ''))[:200],
            '单位': row.get('unit_value') or '', '单价': row['rate2'], '阶段': row.get('stage_label', ''),
            '含税': {'included': '含税', 'excluded': '不含税'}.get(row.get('tax'), '未载明'), '项目或供应商': row.get('independent', ''),
            '品牌': row.get('brand') or '', '年份': row.get('price_year') or '', '同楼座': bool(row.get('same_building')),
            '相同价格重复记录': row.get('duplicates', 0), '原表位置': source_label(row)}


def spread_rows(rows, limit):
    """Rows across the price range, so the model sees the lowest, the middle and the highest."""
    if len(rows) <= limit:
        return list(rows)
    step = (len(rows) - 1) / (limit - 1)
    return [rows[round(index * step)] for index in range(limit)]
NUMBER = re.compile(r'\d+(?:\.\d+)?')


def desensitize(text, names=()):
    return model_runtime.desensitize(text, names)


def stated_numbers(requirement):
    from .estimate import QUANTITY, chinese_number
    found = {format(Decimal_value.normalize(), 'f') for Decimal_value in (chinese_number(m[1]) for m in QUANTITY.finditer(requirement))}
    return found | set(NUMBER.findall(requirement))


def clean_plan(result, requirement):
    """Keeps categories, and only quantities the requirement itself states."""
    items = result.get('work_items')
    if not isinstance(items, list) or not items or len(items) > 12:
        raise ValidationError('模型拆解格式错误')
    allowed, output = stated_numbers(requirement), []
    for raw in items:
        if not isinstance(raw, dict) or raw.get('category') not in CATEGORIES or not str(raw.get('title', '')).strip():
            raise ValidationError('模型拆解格式错误')
        quantity = str(raw.get('quantity') or '').strip()
        words = raw.get('keywords') if isinstance(raw.get('keywords'), list) else []
        output.append({'title': str(raw['title']).strip()[:40], 'category': raw['category'], 'quantity': quantity if quantity in allowed and not unit_questions(requirement) else '',
                       'unit': str(raw.get('unit') or '').strip()[:8], 'material': str(raw.get('material') or '').strip()[:60],
                       'specification': str(raw.get('specification') or '').strip()[:80], 'note': str(raw.get('note') or '').strip()[:120],
                       'words': [str(word).strip()[:12] for word in words if len(str(word).strip()) >= 2][:6]})
    conditions = result.get('conditions') if isinstance(result.get('conditions'), list) else []
    return {'summary': str(result.get('summary') or '').strip()[:200], 'work_items': output,
            'conditions': [str(text).strip()[:120] for text in conditions if str(text).strip()][:8]}


def candidate_features(row, names):
    """What the model may see of one price: its description, never its value or origin."""
    checks = {check['name']: check['value'] for check in row.get('checks', [])}
    return {'名称': desensitize(row['item'], names)[:100], '规格': desensitize('' if row.get('spec') == 'UNKNOWN' else row.get('spec'), names)[:200],
            **{key: desensitize(checks.get(key), names)[:40] for key in ('品牌', '单位', '供料范围', '施工工艺', '价格阶段', '含税口径') if checks.get(key)}}


def group_features(cohort, names):
    """One comparison group as the model sees it: conditions and counts, no price or source."""
    examples = list(dict.fromkeys(desensitize(row['item'], names)[:60] for row in cohort['rows']))[:3]
    specs = list(dict.fromkeys(desensitize(row.get('spec'), names)[:80] for row in cohort['rows'] if row.get('spec') and row.get('spec') != 'UNKNOWN'))[:2]
    return {key: desensitize(value, names)[:40] for key, value in cohort['dimensions'].items()} | {
        '有效价格数': cohort['samples'], '独立来源数': cohort['sources'], '清单示例': examples, '规格示例': specs}


def unit_questions(requirement):
    """A number followed by a bare m in a building description may be metres or square metres."""
    found = re.search(r'(\d+(?:\.\d+)?)\s*[mM](?![²2A-Za-z0-9])', requirement)
    if found and not re.search(r'米|长|高|宽|线', requirement):
        return [f'面积单位：需求写的是“{found[0]}”，请确认是平方米还是米；本报告未采用这个数字计算工程量。']
    return []


def planned_outputs(candidates):
    """Output tokens one classification call is expected to use, from the accepted runs."""
    return 1200 + 500 * candidates


def inspect(requirement, items, planned, safe_requirement, fixture):
    """Local checks on exactly what would be sent. Any 'block' stops the classification call."""
    required = [item for item in items if item['required']]
    payloads = {entry['title']: entry for entry in planned}
    checks = []

    def add(name, state, detail):
        checks.append({'name': name, 'state': state, 'detail': detail})

    missing = [item['title'] for item in required if item['title'] not in payloads]
    add('关键分项覆盖', 'warn' if missing else 'pass', f'无历史候选：{"、".join(missing)}' if missing else f'{len(required)} 个分项全部进入分析')
    omitted = [cohort['name'] for item in required for cohort in item['cohorts'] if cohort['reliable'] and cohort['name'] not in payloads.get(item['title'], {}).get('groups', {})]
    others = sum(1 for item in required for cohort in item['cohorts'] if not cohort['reliable'] and cohort['name'] not in payloads.get(item['title'], {}).get('groups', {}))
    add('候选遗漏', 'block' if omitted else 'warn' if others else 'pass',
        f'可用分组未送审：{"、".join(omitted[:3])}' if omitted else f'可用分组全部送审；另有 {others} 个观察分组未送审')
    owners = {}
    for item in required:
        for cohort in item['cohorts']:
            for row in cohort['rows']:
                owners.setdefault(row['key'], set()).add(item['title'])
    shared = sum(1 for titles in owners.values() if len(titles) > 1)
    add('证据错配', 'block' if shared else 'pass', f'{shared} 条价格同时属于多个分项' if shared else '每条可比价格只属于一个分项')
    mismatched = [cohort['name'] for item in required if item.get('objects') for cohort in item['cohorts'] if not any(word in cohort['dimensions']['名称'] for word in item['objects'])]
    add('错误分类', 'warn' if mismatched else 'pass', f'分组名称未含分项对象：{"、".join(mismatched[:3])}' if mismatched else '分组名称与分项对象一致')
    uncertain = unit_questions(requirement) + [f'{item["title"]}工程量待确认' for item in required if not item['quantity']]
    blank = sum(1 for item in required for cohort in item['cohorts'] if cohort['dimensions']['单位'] == '待确认')
    add('单位不确定', 'warn' if uncertain or blank else 'pass', '；'.join(uncertain)[:120] or '工程量和单位明确')
    if full_data():
        size = max((len(str(entry['payload'])) for entry in planned), default=0)
        add('外发内容', 'pass', f'完整数据模式（已授权）：外发需求原文、历史单价、项目、供应商和原表位置，单次最大 {size} 字符')
        heavy = [f'{entry["title"]}约 {planned_outputs(len(entry["payload"]["候选"]))}' for entry in planned if planned_outputs(len(entry['payload']['候选'])) > REVIEW_LIMIT]
        long = [entry['title'] for entry in planned if len(str(entry['payload'])) > FULL_PAYLOAD_LIMIT]
        add('输出截断风险', 'block' if long else 'warn' if heavy else 'pass', '；'.join(heavy + long) or f'预计输出均低于 {REVIEW_LIMIT}')
        return {'checks': checks, 'blocked': any(check['state'] == 'block' for check in checks),
                'sent_preview': [{'title': entry['title'], 'payload': entry['payload']} for entry in planned]}
    text = safe_requirement + ''.join(str(entry['payload']) for entry in planned)
    leaked = re.findall(r'\d+(?:\.\d+)?\s*元|融科|资讯中心|有限公司|[A-C]座|\.xlsx?|RK-[A-Z]', text)
    prices = {row['rate2'] for item in required for cohort in item['cohorts'] for row in cohort['rows'] if '.' in row['rate2'] and not row['rate2'].endswith('.00')}
    leaked += [price for price in prices if price in text]
    add('敏感内容', 'block' if leaked else 'pass', f'命中 {leaked[:3]}' if leaked else '无价格、金额、公司、项目、楼座、路径或合同号')
    heavy = [f'{entry["title"]}约 {planned_outputs(len(entry["payload"]["候选"]))}' for entry in planned if planned_outputs(len(entry['payload']['候选'])) > REVIEW_LIMIT]
    long = [entry['title'] for entry in planned if len(str(entry['payload'])) > 17000]
    add('输出截断风险', 'block' if heavy or long else 'pass', '；'.join(heavy + long) or f'预计输出均低于 {REVIEW_LIMIT}')
    return {'checks': checks, 'blocked': any(check['state'] == 'block' for check in checks),
            'sent_preview': [{'title': entry['title'], 'payload': entry['payload']} for entry in planned]}


def clean_reviews(result, ids):
    reviews = result.get('reviews')
    if not isinstance(reviews, list):
        raise ValidationError('模型分类格式错误')
    output = {}
    for raw in reviews:
        if not isinstance(raw, dict) or raw.get('id') not in ids or raw['id'] in output or raw.get('class') not in CLASSES:
            raise ValidationError('模型引用了不存在或重复的候选，已阻止使用分类结果')
        reason = str(raw.get('reason') or '').strip()
        if not reason:
            raise ValidationError('模型分类缺少理由')
        output[raw['id']] = {'class': raw['class'], 'reason': reason[:160], 'evidence': str(raw.get('evidence') or '').strip()[:80]}
    return output


def clean_text(text, allowed):
    """Model prose, or '' when it carries a number the program did not give it."""
    text = str(text or '').strip()[:900]
    if '占位符' in text or '[' in text:
        return ''
    return '' if any(number not in allowed for number in NUMBER.findall(text)) else text


class Run:
    """One report's model calls. Without authorization, or after a failure, it stays local."""

    def __init__(self, requirement, authorized, names=()):
        self.requirement, self.authorized, self.names = requirement, bool(authorized), [n for n in names if n]
        self.full = full_data()
        self.record = {'mode': 'model' if authorized else 'local', 'calls': [], 'failures': [], 'sent': {}, 'data_scope': 'full' if self.full else 'desensitized'}
        self.safe_requirement = requirement if self.full else desensitize(requirement, self.names)

    def call(self, stage, system, payload, limit):
        if not self.authorized:
            return None
        try:
            try:
                result, meta = model_runtime.infer(system, payload, limit=limit, remote_authorized=True)
            except ValidationError as exc:
                # A gateway timeout on a large table is usually transient; one retry, no more.
                if 'HTTP 5' not in '；'.join(exc.messages):
                    raise
                result, meta = model_runtime.infer(system, payload, limit=limit, remote_authorized=True)
        except ValidationError as exc:
            self.record['sent'][stage] = payload
            self.record['failures'].append({'stage': stage, 'reason': '；'.join(exc.messages)[:160], 'cause': type(exc.__cause__).__name__})
            return None
        self.record['sent'][stage] = payload
        self.record['calls'].append({'stage': stage, 'model': meta.get('model'), 'seconds': meta.get('elapsed_seconds'), 'usage': meta.get('usage', {})})
        return result

    def guarded(self, stage, validate, result):
        if result is None:
            return None
        try:
            return validate(result)
        except ValidationError as exc:
            self.record['failures'].append({'stage': stage, 'reason': '；'.join(exc.messages)[:160]})
            return None

    def breakdown(self):
        result = self.call('需求拆解', (
            '你是工程造价工程师。把需求拆解为可分别计价的工序。返回JSON：summary(工程概况，80字内)；work_items数组，每项title、'
            f'category(只能是{"、".join(CATEGORIES)})、quantity(只能抄写需求原文写明的数字，未写明留空，不得推算)、unit、material(材料设备)、'
            'specification(需求写明的规格，未写明留空)、note(工作内容边界)、keywords(用于检索历史清单的2至6个词)；conditions数组(影响造价的待确认条件)。'
            '更换类工程要分开拆除、供货、安装，必要时列出其他工序。'), {'需求': self.safe_requirement}, 6000)
        return self.guarded('需求拆解', lambda value: clean_plan(value, self.requirement), result)

    def plan_reviews(self, items, wanted, fixture):
        """What each classification call would carry, built locally whether or not it is sent.
        Every usable group is included; each id maps to one group or one reference."""
        planned = []
        for item in items:
            if not item['required']:
                continue
            limit = MAX_GROUPS_FULL if self.full else MAX_GROUPS
            groups = [cohort for cohort in item['cohorts'] if cohort['reliable']]
            groups += [cohort for cohort in item['cohorts'] if not cohort['reliable']][:max(0, limit - len(groups))]
            references = item['references'][:MAX_REFERENCES_FULL if self.full else MAX_REFERENCES]
            if not groups and not references:
                continue
            mapping, shown, prices = {}, [], {}
            for cohort in groups:
                mapping[f'E{len(mapping) + 1}'] = cohort['name']
                entry = {'id': f'E{len(mapping)}', '类型': '价格分组', **group_features(cohort, self.names)}
                if self.full:
                    rows = []
                    for row in spread_rows(cohort['rows'], ROWS_PER_GROUP):
                        rid = f'R{len(prices) + 1}'
                        prices[rid] = (row['key'], row['rate2'])
                        rows.append(row_payload(row, rid))
                    entry.update({'规则等级': '辅助参考' if cohort.get('tier') == 'auxiliary' else '可比', '规则说明': cohort.get('tier_reason') or '',
                                  '满足统计条件': cohort['reliable'], '最低': cohort.get('low'), '中位': cohort.get('median'), '最高': cohort.get('high'), '样本': rows})
                shown.append(entry)
            for row in references:
                mapping[f'E{len(mapping) + 1}'] = row['key']
                if self.full:
                    prices[f'E{len(mapping)}'] = (row['key'], row['rate2'])
                    shown.append({'类型': '相关价格', **row_payload(row, f'E{len(mapping)}'), '规则不可比原因': row.get('reason', '')})
                else:
                    shown.append({'id': f'E{len(mapping)}', '类型': '相关价格', **candidate_features(row, self.names)})
            # Tiers are the program's answer to an unnamed lamp; work such as ceilings has no tiers.
            open_spec = '本次未指定品牌、型号、功率，各规格档并列保留，规格不同或未载明都不是降级理由。' if fixture and not (wanted.get('brand') or wanted.get('model') or wanted.get('power')) else ''
            if self.full:
                shown, mapping, groups = fit_payload(shown, mapping, groups)
            stats = {eid: {key: cohort.get(key) for key in ('low', 'median', 'high')} for eid, cohort in
                     ((eid, next(c for c in groups if c['name'] == name)) for eid, name in mapping.items() if any(c['name'] == name for c in groups))}
            planned.append({'title': item['title'], 'mapping': mapping, 'groups': {cohort['name'] for cohort in groups}, 'open_spec': open_spec,
                            'stats': stats, 'prices': prices,
                            'payload': {'需求': self.safe_requirement, '分项': item['title'], '类别': item['category'], '工作内容': item['note'],
                                        '工程量': f'{item["quantity"]}{item["unit"]}' if item['quantity'] else '待确认', '候选': shown}})
        return planned

    def review(self, planned, preflight):
        """Sends the planned calls, one work item at a time, only if the local checks passed."""
        if not self.authorized:
            return None
        if preflight['blocked']:
            self.record['failures'].append({'stage': '价格分类', 'reason': '本地预检未通过，未发送'})
            return None
        merged = {'reviews': {}, 'analysis': {}, 'picks': {}}
        for entry in planned:
            stage = f'价格分类：{entry["title"]}'
            mapping = entry['mapping']
            if self.full:
                result = self.call(stage, FULL_REVIEW + entry['open_spec'], entry['payload'], REVIEW_LIMIT)

                def validate(value, entry=entry):
                    analysis = re.sub(r'[ER]\d+(?:\s*[-/、至]\s*[ER]?\d+)*', '部分候选', str(value.get('analysis') or ''))
                    reviews = {entry['mapping'][key]: verdict for key, verdict in clean_reviews(value, set(entry['mapping'])).items()}
                    return reviews, analysis[:400], clean_pick(value.get('recommendation'), entry)
                checked = self.guarded(stage, validate, result)
                if checked:
                    merged['reviews'][entry['title']] = checked[0]
                    merged['analysis'][entry['title']] = checked[1]
                    if checked[2]:
                        merged['picks'][entry['title']] = checked[2]
                continue
            result = self.call(stage, (
                '你是工程造价审核人。逐条判断候选能否用于本分项：可比(工作范围、单位、规格工艺一致)、参考(相关但范围或规格不同)、不适用(不是本分项)。'
                '“价格分组”代表一组价格，“相关价格”代表单条。只拿候选与本分项需求比较，不要在候选之间互比，不要自选基准。个、套、盏对单个灯具是同一计价口径。'
                '字段写待确认表示原表未载明，不等于不符，也不是降级理由；投标、报价与合同阶段的差异由程序分组，不是降级理由。' + entry['open_spec'] +
                '重点比较施工工艺、材料规格、供料范围、计量单位。返回JSON：reviews数组，每项id、class(只能是可比、参考、不适用)、reason(30字内的具体理由)、'
                'evidence(引用候选中的字段内容)；analysis(100字内的工艺与规格差异分析，不写数字金额和编号，用清单名称称呼)。必须覆盖全部id。候选中没有价格，不要推测价格。'),
                entry['payload'], REVIEW_LIMIT)

            def validate(value):
                analysis = re.sub(r'E\d+(?:\s*[-/、至]\s*E?\d+)*', '部分候选', str(value.get('analysis') or ''))
                return {mapping[key]: verdict for key, verdict in clean_reviews(value, set(mapping)).items()}, analysis[:300]
            checked = self.guarded(stage, validate, result)
            if checked:
                merged['reviews'][entry['title']] = checked[0]
                merged['analysis'][entry['title']] = checked[1]
        return merged if merged['reviews'] else None

    def narrate(self, items, cost, questions, summary):
        """Prose only. Amounts and the conclusion on them come from the program."""
        if self.full:
            return self.narrate_full(items, cost, questions, summary)
        counts = [{'分项': item['title'], '类别': item['category'], '工程量': item['quantity'], '单位': item['unit'], '状态': item['status_label'],
                   '可用样本数': item['usable_samples'], '独立来源数': item['comparable_sources'], '仅参考价格数': item['reference_distinct']}
                  for item in items if item['required']]
        allowed = stated_numbers(self.requirement) | {str(value) for row in counts for value in (row['可用样本数'], row['独立来源数'], row['仅参考价格数'])} | {str(i) for i in range(1, 11)}
        result = self.call('报告撰写', (
            '你是工程造价工程师，为预算人员撰写造价参考分析。依据输入事实写专业分析，不写空话。返回JSON，字段：overview(工程概况)、breakdown(需求拆解)、comparison(价格比较)、'
            'craft(工艺差异，依据输入的工艺分析比较，不要重复待确认条件)、risks(数组)，每段150字内。不写任何金额、单价、百分比，不写总价结论，金额和结论由程序另行给出；只按输入的状态描述各分项，不得改变状态。'
            '不要逐项复述样本数和来源数，不要提及输入、字段或程序。需求里的单位不明确时列为待确认，不要自行改写。'),
            {'需求': self.safe_requirement, '分项事实': counts, '未计入分项': [gap['title'] for gap in cost['gaps']],
             '待规格确认': cost['open_items'], '待确认条件': questions[:8], '工程概况': summary,
             '工艺分析': {item['title']: item.get('craft_analysis', '') for item in items if item.get('craft_analysis')}}, 12000)

        def validate(value):
            texts = {key: clean_text(value.get(key), allowed) for key in SECTIONS}
            risks = value.get('risks') if isinstance(value.get('risks'), list) else []
            clean = [clean_text(text, allowed) for text in risks[:8]]
            if not texts['overview']:
                raise ValidationError('模型报告含未经程序核验的数字，已停用')
            return {**texts, 'risks': [text for text in clean if text]}
        return self.guarded('报告撰写', validate, result)

    def narrate_full(self, items, cost, questions, summary):
        """The report text, written over the program's figures; every number must trace back."""
        facts = report_facts(items, cost)
        allowed = model_numbers.allowed_set(evidence_numbers(self.requirement, items, cost))
        result = self.call('报告撰写', (
            '你是资深工程造价工程师，为预算人员撰写造价参考分析，要有专业判断，不写空话。返回JSON，字段：overview(工程概况)、breakdown(需求拆解)、comparison(价格比较，说明哪些历史价格可用、为什么、差异来自哪里)、'
            'craft(工艺与规格差异)、cost(费用测算的取价建议和理由)、conclusion(综合结论：能否用于预算、建议取价、还缺什么)、risks(数组)、calculations(数组，每项expression与result，正文中你自己算出的每个数都要在这里写出算式)。'
            '每段250字内。可以引用输入中的价格、统计值和程序测算金额；需要新算的数先写进calculations。不得编造输入中没有的价格。工程量未确认的分项不要给金额，只给单价和算法。'),
            {'需求': self.requirement, '分项事实': facts, '未计入分项': [gap['title'] for gap in cost['gaps']], '待规格确认': cost['open_items'],
             '待确认条件': questions[:10], '工程概况': summary}, 12000)

        def validate(value):
            checks, results = model_numbers.check_calculations(value.get('calculations'), allowed)
            known = allowed | results
            texts, dropped = {}, []
            for key in SECTIONS_FULL:
                text = str(value.get(key) or '').strip()[:1200]
                if model_numbers.unverified(text, known):
                    dropped.append(key)
                    text = ''
                texts[key] = text
            risks = [str(text).strip()[:300] for text in (value.get('risks') if isinstance(value.get('risks'), list) else [])[:10]]
            if not texts['overview'] and not texts['conclusion']:
                raise ValidationError('模型报告的数字无法与证据核对，已停用')
            return {**texts, 'risks': [text for text in risks if text and not model_numbers.unverified(text, known)],
                    'calculations': checks, 'dropped': dropped}
        return self.guarded('报告撰写', validate, result)

    def finish(self):
        if self.authorized and (self.record['failures'] or not self.record['calls']):
            self.record['mode'] = 'partial' if self.record['calls'] else 'local_fallback'
        return self.record


FULL_REVIEW = ('你是资深工程造价审核人，看得到每组历史价格的单价、统计、项目、供应商和原表位置。逐条判断候选能否用于本分项：'
               '可比(工作范围、单位、规格工艺一致，可直接作为本次取价依据)、参考(相关但范围、规格或部位不同，只能辅助)、不适用(不是本分项)。'
               '“规则等级”是程序按关键词给出的初判，你可以提升或降低，但要说明理由；价格差异本身不是不可比的理由，要找出造成差异的工作内容或规格。'
               '个、套、盏对单个灯具是同一计价口径；字段“未载明”不等于不符。重点比较施工工艺、材料规格、供料范围、计量单位、合同阶段和同楼座情况。'
               '返回JSON：reviews数组(每项id、class只能是可比/参考/不适用、reason为40字内具体理由、evidence引用候选字段)，必须覆盖全部E开头的id；'
               'analysis(200字内的工艺、规格和价格差异分析)；recommendation(建议取价，可为null)：{id(一个价格分组E编号或一个样本R编号), basis(分组时只能是low/median/high), price(必须等于该分组的统计值或该样本的单价), reason(为什么取这个价)}。')


def clean_pick(raw, entry):
    """A recommended unit price is accepted only if it is a real statistic or a real price."""
    if not isinstance(raw, dict):
        return None
    rid, price = str(raw.get('id') or ''), model_numbers.as_decimal(raw.get('price'))
    if price is None:
        return None
    if rid in entry['stats']:
        basis = str(raw.get('basis') or '')
        value = entry['stats'][rid].get(basis)
        if value is None or model_numbers.as_decimal(value) != price:
            return None
        return {'group': entry['mapping'][rid], 'basis': basis, 'price': value, 'reason': str(raw.get('reason') or '')[:200]}
    if rid in entry['prices']:
        key, value = entry['prices'][rid]
        if model_numbers.as_decimal(value) != price:
            return None
        return {'row': key, 'basis': 'row', 'price': value, 'reason': str(raw.get('reason') or '')[:200]}
    return None


def report_facts(items, cost):
    """What the program found, with its figures, for the model to write over."""
    facts = []
    for item in items:
        if not item['required']:
            continue
        groups = [{'名称': c['name'], '等级': '辅助参考' if c.get('tier') == 'auxiliary' else '可比', '可用于统计': c['reliable'],
                   '最低': c.get('low'), '中位': c.get('median'), '最高': c.get('high'), '样本数': c['samples'], '来源数': c['sources'],
                   '说明': c.get('tier_reason') or '', '模型判定': (c.get('verdict') or {}).get('reason', '')} for c in item['cohorts'][:10]]
        facts.append({'分项': item['title'], '类别': item['category'], '工程量': item['quantity'], '单位': item['unit'], '状态': item['status_label'],
                      '工艺分析': item.get('craft_analysis', ''), '建议取价': item.get('model_pick'), '价格分组': groups,
                      '相关价格': [{'名称': r['item'][:40], '单价': r['rate2'], '单位': r['unit_value'], '原因': r.get('reason', '')} for r in item['references'][:5]]})
    lines = [{key: line.get(key) for key in ('title', 'quantity', 'unit', 'unit_low', 'unit_median', 'unit_high', 'amount_low', 'amount_median', 'amount_high', 'formula_median')} for line in cost['lines']]
    scenarios = [{key: line.get(key) for key in ('name', 'unit_median', 'amount_median', 'subtotal_low', 'subtotal_median', 'subtotal_high', 'subtotal_formula')} for line in cost['scenarios']]
    return {'分项': facts, '程序测算': lines, '规格分档测算': scenarios, '总价': cost['total']}


def evidence_numbers(requirement, items, cost):
    """Every number the program can vouch for in this report."""
    values = set(stated_numbers(requirement))
    for item in items:
        values.add(item.get('quantity') or '')
        for cohort in item['cohorts']:
            values.update({str(cohort.get(key)) for key in ('low', 'median', 'high', 'spread', 'samples', 'sources', 'records')})
            values.update(model_numbers.NUMBER.findall(cohort['name']))
            for row in cohort['rows']:
                values.update({row['rate2'], str(row.get('price_year') or ''), str(row.get('duplicates', ''))})
        for row in item['references'] + item.get('excluded', []):
            values.add(row['rate2'])
        pick = item.get('model_pick') or {}
        values.update({str(pick.get('price') or ''), str(pick.get('amount') or '')})
        values.update({str(item.get(key, '')) for key in ('comparable_samples', 'comparable_sources', 'usable_samples', 'reference_distinct')})
    for line in list(cost['lines']) + list(cost['scenarios']):
        values.update(str(value) for key, value in line.items() if key.startswith(('unit_', 'amount_', 'subtotal_')))
    for value in (cost['total'] or {}).values():
        values.add(str(value))
    values.update(str(i) for i in range(0, 11))
    return values


# Above this size the provider's gateway has timed out (HTTP 504 on a 20-group supply table).
REVIEW_PAYLOAD_TARGET = 16000


def fit_payload(shown, mapping, groups):
    """Shrinks a full-data classification table to the gateway's comfortable size: fewer sample
    rows first, then the observation groups the program could not use anyway."""
    def size():
        return len(str(shown))
    for keep in (3, 2):
        if size() <= REVIEW_PAYLOAD_TARGET:
            break
        for entry in shown:
            if entry.get('样本'):
                entry['样本'] = spread_rows(entry['样本'], keep)
    while size() > REVIEW_PAYLOAD_TARGET:
        drop = next((entry for entry in reversed(shown) if entry.get('类型') == '价格分组' and not entry.get('满足统计条件')), None)
        if drop is None:
            break
        shown.remove(drop)
        name = mapping.pop(drop['id'])
        groups = [cohort for cohort in groups if cohort['name'] != name]
    return shown, mapping, groups

