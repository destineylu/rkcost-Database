"""Assistant settings, kept with the other workbench settings in SystemConfiguration('workbench')."""
from backend.analysis import model_runtime

DEFAULTS = {
    'assistant_enabled': True,
    # 'full' sends tool results as they are; 'desensitized' removes company, project, place and money names first.
    'assistant_data_scope': 'full',
    'assistant_max_steps': 8,
    # Keep each tool result in the call log, not only its size.
    'assistant_log_payloads': True,
}
SCOPES = {'full': '全部业务数据', 'desensitized': '脱敏后发送'}


def current():
    from backend.core.models import SystemConfiguration
    row = SystemConfiguration.objects.filter(key='workbench').first()
    values = dict(DEFAULTS)
    if row:
        values.update({k: row.values[k] for k in DEFAULTS if k in row.values})
        values['ai_endpoint'] = row.values.get('ai_endpoint', '')
        values['ai_model'] = row.values.get('ai_model', '')
        values['ai_key_env'] = row.values.get('ai_key_env', '')
    if values.get('assistant_data_scope') not in SCOPES:
        values['assistant_data_scope'] = 'full'
    try:
        values['assistant_max_steps'] = min(max(int(values['assistant_max_steps']), 2), 12)
    except (TypeError, ValueError):
        values['assistant_max_steps'] = DEFAULTS['assistant_max_steps']
    # The configured connection wins; otherwise the project's authorized DeepSeek endpoint.
    values['endpoint'] = (values.get('ai_endpoint') or model_runtime.ENDPOINT).rstrip('/')
    values['model'] = values.get('ai_model') or model_runtime.MODEL
    return values
