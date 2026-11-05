"""Small display helpers for the supplier management pages."""
from django import template

register = template.Library()
TONES = {'applying': 'muted', 'pending_fix': 'warn', 'trial': 'info', 'effective': 'ok', 'rectifying': 'warn', 'suspended': 'danger',
         'dormant': 'muted', 'exited': 'muted', 'blacklisted': 'danger', 'pending': 'info', 'approved': 'ok', 'rejected': 'danger',
         'withdrawn': 'muted', 'draft': 'muted', 'confirmed': 'ok', 'submitted': 'info', 'A': 'ok', 'B': 'info', 'C': 'warn', 'D': 'danger', 'N': 'muted'}
RESULTS = {'pass': '通过', 'fail': '不通过', 'match': '符合', 'mismatch': '不符合', 'true': '真实', 'more': '需补证'}


@register.filter
def tone(value):
    return TONES.get(str(value), 'muted')


@register.filter
def result_label(value):
    return RESULTS.get(str(value), '')


@register.filter
def get(mapping, key):
    try:
        return mapping.get(key) if hasattr(mapping, 'get') else mapping[key]
    except (KeyError, IndexError, TypeError):
        return None


@register.filter
def status_label(value):
    from backend.suppliers.models import STATUSES
    return dict(STATUSES).get(str(value), value or '—')
