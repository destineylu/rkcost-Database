"""Questions about one saved report, answered by the model over the report's full evidence.

The answer is free text. Prices it cites are mapped back to source records; numbers it cannot
trace to the evidence, or to a calculation the program recomputed, are listed for the reader.
"""
import json
from django.core.exceptions import ValidationError
from . import model_analysis, model_numbers, model_runtime

MAX_GROUPS = 12
ROWS_PER_GROUP = 4
QUESTION_LIMIT = 500


def context(report):
    """The report as the model sees it, and the source behind every R number."""
    e = report.payload.get('estimate') or {}
    rows, items = {}, []
    for item in e.get('work_items', []):
        if not item.get('required'):
            items.append({'分项': item['title'], '说明': item.get('note', ''), '历史相关记录数': item.get('reference_records', 0)})
            continue
        groups = []
        for cohort in item['cohorts'][:MAX_GROUPS]:
            samples = []
            for row in model_analysis.spread_rows(cohort['rows'], ROWS_PER_GROUP):
                rid = f'R{len(rows) + 1}'
                rows[rid] = row
                samples.append(model_analysis.row_payload(row, rid))
            groups.append({'名称': cohort['name'], '等级': '辅助参考' if cohort.get('tier') == 'auxiliary' else '可比', '可用于统计': cohort['reliable'],
                           '最低': cohort.get('low'), '中位': cohort.get('median'), '最高': cohort.get('high'), '样本数': cohort['samples'],
                           '来源数': cohort['sources'], '说明': cohort.get('tier_reason') or '', '模型判定': (cohort.get('verdict') or {}).get('reason', ''), '样本': samples})
        references = []
        for row in item['references'][:6]:
            rid = f'R{len(rows) + 1}'
            rows[rid] = row
            references.append({**model_analysis.row_payload(row, rid), '不可比原因': row.get('reason', '')})
        items.append({'分项': item['title'], '类别': item['category'], '工程量': item['quantity'], '单位': item['unit'], '状态': item['status_label'],
                      '工作内容': item.get('note', ''), '工艺分析': item.get('craft_analysis', ''), '建议取价': item.get('model_pick'),
                      '价格分组': groups, '相关价格': references})
    cost = e.get('cost', {})
    payload = {'需求': report.requirement, '可采用参考价': e.get('adoption', []), '分项': items,
               '程序测算': cost.get('lines', []), '规格分档': cost.get('scenarios', []), '总价': cost.get('total'),
               '测算依据': e.get('cost_basis', []), '结论': e.get('conclusions', []), '待确认': e.get('questions', []), '风险': e.get('risks', [])}
    while len(json.dumps(payload, ensure_ascii=False)) > model_runtime.INPUT_LIMIT - 2000 and any(g['样本'] for i in items for g in i.get('价格分组', [])):
        for item in items:
            for group in item.get('价格分组', []):
                if group['样本']:
                    group['样本'].pop()
    return payload, rows


def ask(report, question):
    """One question, one answer with citations and recomputed arithmetic."""
    question = str(question or '').strip()
    if not 2 <= len(question) <= QUESTION_LIMIT:
        raise ValidationError(f'请输入 2 至 {QUESTION_LIMIT} 字的问题')
    if not model_analysis.full_data():
        raise ValidationError('智能问答需要完整数据模式')
    payload, rows = context(report)
    e = report.payload.get('estimate') or {}
    result, meta = model_runtime.infer(
        '你是资深工程造价工程师，正在回答预算人员对这份造价参考报告的提问。只依据输入的报告数据回答，专业、直接、给出判断。'
        '引用历史价格时写出它的R编号，例如[R3]。需要计算时，在calculations中写出每一步算式和结果。数据不足以回答时，说明缺少什么，不要编造价格、工程量或来源。'
        '返回JSON：answer(回答正文，800字内)、citations(引用的R编号数组)、calculations(数组，每项expression与result)。',
        {'报告': payload, '问题': question}, limit=8000, remote_authorized=True)
    allowed = model_numbers.allowed_set(model_analysis.evidence_numbers(report.requirement, e.get('work_items', []), e.get('cost', {'lines': [], 'scenarios': [], 'total': None}))
                                        | set(model_analysis.stated_numbers(question)))
    checks, results = model_numbers.check_calculations(result.get('calculations'), allowed)
    answer = str(result.get('answer') or '').strip()[:4000]
    if not answer:
        raise ValidationError('模型没有给出回答，请换个问法')
    cited = [rid for rid in dict.fromkeys(str(x) for x in (result.get('citations') or []) if isinstance(x, (str, int))) if rid in rows]
    import re
    cited += [rid for rid in dict.fromkeys(re.findall(r'R\d+', answer)) if rid in rows and rid not in cited]
    text_numbers = re.sub(r'R\d+', '', answer)
    return {'question': question, 'answer': answer, 'calculations': checks, 'unverified': model_numbers.unverified(text_numbers, allowed | results)[:12],
            'citations': [{'id': rid, 'item': rows[rid]['item'][:40], 'rate': rows[rid]['rate2'], 'unit': rows[rid].get('unit_value', ''),
                           'source': model_analysis.source_label(rows[rid]), 'url': rows[rid].get('source_url', '')} for rid in cited[:12]],
            'seconds': meta.get('elapsed_seconds'), 'model': meta.get('model')}
