"""Assistant settings, kept with the other workbench settings in SystemConfiguration('workbench')."""
from backend.analysis import model_runtime

DEFAULTS = {
    'assistant_enabled': True,
    # 'full' sends tool results as they are; 'desensitized' removes company, project, place and money names first.
    'assistant_data_scope': 'full',
    'assistant_max_steps': 8,
    # Keep each tool result in the call log, not only its size.
    'assistant_log_payloads': True,
    'assistant_routing_enabled': False,
}
SCOPES = {'full': '全部业务数据', 'desensitized': '脱敏后发送'}
MAX_MODELS = 6
# The project's verified connection; its key is read from the key file named in the startup manual.
BUILTIN = {'id': 'builtin', 'label': '端脑云 DeepSeek（内置）', 'endpoint': model_runtime.ENDPOINT, 'model': model_runtime.MODEL,
           'key_env': '', 'enabled': True, 'purpose': 'general'}


def model_list(values):
    """Configured model connections; older single-connection settings become a one-item list."""
    models = [m for m in values.get('ai_models') or [] if isinstance(m, dict) and m.get('id')]
    if models:
        return [{**m, 'purpose': m.get('purpose', 'general')} for m in models[:MAX_MODELS]]
    if values.get('ai_endpoint') or values.get('ai_model'):
        return [{'id': 'configured', 'label': '已配置模型', 'endpoint': values.get('ai_endpoint') or model_runtime.ENDPOINT,
                 'model': values.get('ai_model') or model_runtime.MODEL, 'key_env': values.get('ai_key_env', ''), 'enabled': True, 'purpose': 'general'}]
    return [dict(BUILTIN)]


def ordered_connections(models, active):
    """The chosen default first, then every other enabled model in list order (the fallbacks)."""
    usable = [m for m in models if m.get('enabled', True) or m.get('id') == active]
    first = [m for m in usable if m.get('id') == active]
    rest = [m for m in usable if m.get('id') != active]
    return [{'id': m['id'], 'label': m.get('label') or m.get('model'), 'endpoint': (m.get('endpoint') or '').rstrip('/'),
             'model': m.get('model', ''), 'ai_key_env': m.get('key_env', '')} for m in first + rest]


def current():
    from backend.core.models import SystemConfiguration
    row = SystemConfiguration.objects.filter(key='workbench').first()
    stored = row.values if row else {}
    values = dict(DEFAULTS)
    values.update({k: stored[k] for k in DEFAULTS if k in stored})
    if values.get('assistant_data_scope') not in SCOPES:
        values['assistant_data_scope'] = 'full'
    try:
        values['assistant_max_steps'] = min(max(int(values['assistant_max_steps']), 2), 12)
    except (TypeError, ValueError):
        values['assistant_max_steps'] = DEFAULTS['assistant_max_steps']
    values['models'] = model_list(stored)
    values['ai_active'] = stored.get('ai_active') or values['models'][0]['id']
    values['connections'] = ordered_connections(values['models'], values['ai_active']) or ordered_connections([dict(BUILTIN)], 'builtin')
    # The default connection, for callers and pages that show one model.
    first = values['connections'][0]
    values['endpoint'], values['model'], values['ai_key_env'] = first['endpoint'], first['model'], first['ai_key_env']
    return values
