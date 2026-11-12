"""User-controlled preference memory; no extraction or storage of business facts.

Memory is explicitly opt-in. All values are enumerated, not free text. Prices,
contracts, source content, or approvals are never learned from model responses.
"""
from django.core.exceptions import ValidationError

OPTIONS = {
    'length': {'brief': '回答简洁', 'standard': '回答适中', 'detailed': '回答详细'},
    'citations': {'standard': '主要结论列出处', 'detailed': '逐条列出原件出处'},
    'units': {'source': '保留来源单位', 'metric': '必要时提示公制换算'},
}
DEFAULTS = {'length': 'standard', 'citations': 'detailed', 'units': 'source'}


def validate(post):
    values = {}
    for key, values_allowed in OPTIONS.items():
        value = post.get(key, DEFAULTS[key])
        if value not in values_allowed:
            raise ValidationError('不支持的记忆偏好设置')
        values[key] = value
    return values


def prompt(actor):
    from backend.core.models import AssistantPreference
    preferences = AssistantPreference.objects.filter(owner=actor, enabled=True).first()
    if preferences is None:
        return ''
    values = preferences.values if isinstance(preferences.values, dict) else {}
    return ('\n\n用户已明确保存的表达偏好（仅影响表达，不是业务证据；'
            '绝不覆盖数据库、文件授权、数值校验或审批）：'
            + '；'.join(OPTIONS[key].get(values.get(key), OPTIONS[key][DEFAULTS[key]])
                       for key in OPTIONS) + '。')

def remember_workflow(actor, key):
    """Auto-remember only a user's selected read-only workflow if they opted in."""
    from backend.core.models import AssistantPreference
    from .workflows import CATALOG
    if key not in CATALOG or not key:
        return
    preference = AssistantPreference.objects.filter(owner=actor, enabled=True).first()
    if preference is None:
        return
    updated = dict(preference.values if isinstance(preference.values, dict) else {})
    updated['last_workflow'] = key
    preference.values = updated
    preference.save(update_fields=['values', 'updated_at'])
