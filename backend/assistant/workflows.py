"""Auditable read-only business workflows using existing permission-checked tools.

These are coordinated lookups, not approvals. Every step goes through tools.run;
the assistant cannot infer prices without the returned records.
"""
import json

from django.core.exceptions import ValidationError

CATALOG = {
    '': ('自由问答', '由 AI 自主选择只读工具'),
    'contract': ('合同条款核查', '按合同检索并核查付款、质保和违约条款'),
    'price': ('历史价格对照', '查历史价格、按项目统计，并核对单位与规格'),
    'supplier': ('供应商历史画像', '查供应商合同、历史金额与参与项目'),
}
MAX_STEP_CHARS = 10000


def execute(key, ctx, question):
    """A typed, bounded multi-tool lookup. Calls may raise ToolError on denial.

    No dynamic tool name can be supplied by a user or an LLM. A restricted actor
    uses existing scoped tools, never direct SQL or an unrestricted DB queryset.
    """
    from . import tools

    if key not in CATALOG or not key:
        raise ValidationError('未知的业务流程')
    query = question.strip()[:150]
    if len(query) < 2:
        raise ValidationError('请给出要查询的合同、材料或供应商名称')
    if key == 'contract':
        steps = [('contracts', {'q': query}),
                 ('search_documents', {'q': query, 'limit': 6})]
    elif key == 'price':
        steps = [('search_prices', {'q': query, 'limit': 12}),
                 ('price_stats', {'q': query, 'group_by': 'project'})]
    else:
        steps = [('suppliers', {'q': query}),
                 ('supplier_projects', {'q': query})]
    results = []
    for name, args in steps:
        try:
            value = tools.run(name, ctx, args)
            status = 'ok'
        except (tools.ToolError, ValidationError) as exc:
            value, status = {'error': '当前资料权限或查询参数不支持该步骤'}, 'denied'
        # The assistant still validates each record and number in its own finish()
        # step; never present an invented success or an inferred business approval.
        serialized = json.dumps(value, ensure_ascii=False, default=str)
        if len(serialized) > MAX_STEP_CHARS:
            value = {'partial': serialized[:MAX_STEP_CHARS], 'truncated': True}
        results.append({'tool': name, 'args': args, 'status': status, 'result': value})
    return {'workflow': key, 'label': CATALOG[key][0], 'readonly': True,
            'steps': results, 'note': '这些是待核实的原始检索数据，必须注明出处、审批状态及缺少的依据'}
