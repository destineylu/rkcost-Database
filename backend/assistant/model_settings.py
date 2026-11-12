"""Model connections entered on the system settings page: validated here, stored in SystemConfiguration."""
import re
import time
import uuid
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError

from backend.analysis import model_runtime

from . import config as assistant_config
from . import llm

ENV = re.compile(r'[A-Z][A-Z0-9_]{1,79}')


def check_endpoint(endpoint):
    if not endpoint.startswith('https://') or len(endpoint) > 500 or re.search(r'\s', endpoint):
        raise ValueError('模型地址必须是完整的 HTTPS 地址')
    parsed = urlsplit(endpoint)
    if parsed.username or parsed.password or parsed.query or parsed.fragment or not parsed.hostname:
        raise ValueError('模型地址不可包含账号、密钥参数或片段')
    return endpoint.rstrip('/')


def parse(post):
    """(models, active id) from the settings form. Keys are never stored, only environment variable names."""
    from .routing import PURPOSES
    deleted = set(post.getlist('model_delete'))
    enabled = set(post.getlist('model_enabled'))
    models = []
    rows = zip(post.getlist('model_id'), post.getlist('model_label'), post.getlist('model_endpoint'),
               post.getlist('model_name'), post.getlist('model_key_env'),
               post.getlist('model_purpose') or ['general'] * len(post.getlist('model_id')))
    new = (post.get('new_label', '').strip(), post.get('new_endpoint', '').strip(),
           post.get('new_model', '').strip(), post.get('new_key_env', '').strip(),
           post.get('new_purpose', 'general').strip())
    if any(new[1:3]):
        rows = list(rows) + [('new-' + uuid.uuid4().hex[:8],) + new]
        enabled.add(rows[-1][0])
    for model_id, label, endpoint, name, key_env, purpose in rows:
        if model_id in deleted:
            continue
        if purpose not in PURPOSES:
            raise ValueError('模型业务用途无效')
        endpoint, name, key_env = endpoint.strip(), name.strip(), key_env.strip()
        title = (label or '').strip()[:60] or name
        endpoint = check_endpoint(endpoint)
        if not name or len(name) > 150:
            raise ValueError(f'“{title}”须填写模型名称')
        if key_env and not ENV.fullmatch(key_env):
            raise ValueError(f'“{title}”的密钥只填环境变量名称（大写字母、数字、下划线），不填密钥本身')
        if not key_env and endpoint != model_runtime.ENDPOINT:
            raise ValueError(f'“{title}”须填写密钥环境变量名称；项目密钥文件只用于内置端脑云地址')
        models.append({'id': model_id[:40] if not model_id.startswith('new-') else 'm-' + uuid.uuid4().hex[:8], 'label': title,
                       'endpoint': endpoint, 'model': name, 'key_env': key_env, 'enabled': model_id in enabled, 'purpose': purpose})
    if not models:
        raise ValueError('至少保留一个大模型')
    if len(models) > assistant_config.MAX_MODELS:
        raise ValueError(f'最多配置 {assistant_config.MAX_MODELS} 个大模型')
    if len({m['id'] for m in models}) != len(models):
        raise ValueError('模型重复')
    active = post.get('ai_active', '')
    ids = [m['id'] for m in models]
    if active not in ids:
        # A newly added model chosen as default arrives under its form id; fall back to the first one otherwise.
        active = models[-1]['id'] if active == 'new' and any(new[1:3]) else ids[0]
    for m in models:
        if m['id'] == active:
            m['enabled'] = True
    return models, active


def test(model, *, call=None):
    """Sends a tiny prompt with no business data; returns (ok, message)."""
    connection = {'endpoint': model['endpoint'], 'model': model['model'], 'ai_key_env': model.get('key_env', ''), 'label': model.get('label')}
    call = call or llm.call_one
    started = time.monotonic()
    try:
        call([{'role': 'system', 'content': '只输出JSON对象。'}, {'role': 'user', 'content': '请返回 {"ok": true}'}], connection, max_tokens=50)
    except (ValidationError, llm.Truncated) as exc:
        return False, f"{model.get('label') or model['model']} 连接失败：" + '；'.join(getattr(exc, 'messages', [str(exc)]))
    return True, f"{model.get('label') or model['model']} 连接正常，用时 {round(time.monotonic() - started, 1)} 秒"
