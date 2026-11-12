"""Opt-in, deterministic business-task model routing; never silently enables a provider.

The system administrator enables every connection first. A route only reorders
those existing approved connections. No LLM classifier, network call, or credentials.
"""
import re

PURPOSES = {
    'general': '通用',
    'documents': '合同与资料',
    'prices': '造价与报价',
    'suppliers': '供应商',
}
PURPOSE_PATTERNS = (
    # A question about a supplier's contracts is supplier work, not a
    # generic document search just because it contains the word "合同".
    ('suppliers', re.compile(r'供应商|承包商|入围|资质|采购单位|供货单位|合作单位')),
    ('documents', re.compile(r'合同|原件|文档|资料|条款|质保|保函|付款方式|文件|保修|协议')),
    ('prices', re.compile(r'单价|报价|预算|结算|工程量|价格|清单|造价|成本|材料价|工料')),
)


def select(config, question, choice='auto'):
    """Return (independent config, reason). An unavailable choice is rejected.

    'auto' opts into configured task routing; 'default' never overrides default.
    An explicit model id must be in the *enabled* configured connections.
    """
    from django.core.exceptions import ValidationError

    # Older integrations and test harnesses can supply a single valid
    # model connection. Keep that established API working, without
    # constructing any new provider or permitting an unknown manual id.
    if not config.get('connections'):
        if choice not in ('auto', 'default', ''):
            raise ValidationError('所选模型已停用或被管理员删除')
        return dict(config), '默认模型（单连接兼容）'
    connections = list(config['connections'])
    chosen = None
    reason = '默认模型'
    if choice not in ('auto', 'default', ''):
        chosen = next((c for c in connections if c['id'] == choice), None)
        if chosen is None:
            raise ValidationError('所选模型已停用或被管理员删除')
        reason = '用户手动指定'
    elif choice == 'auto' and config.get('assistant_routing_enabled'):
        purpose = next((name for name, pattern in PURPOSE_PATTERNS if pattern.search(question or '')), None)
        if purpose:
            models = {m['id']: m for m in config.get('models', [])}
            chosen = next((c for c in connections if models.get(c['id'], {}).get('purpose', 'general') == purpose), None)
            if chosen:
                reason = '按业务类型选择：' + PURPOSES[purpose]
    if chosen:
        connections = [chosen] + [c for c in connections if c['id'] != chosen['id']]
    return {**config, 'connections': connections,
            'endpoint': connections[0]['endpoint'], 'model': connections[0]['model'],
            'ai_key_env': connections[0]['ai_key_env']}, reason
