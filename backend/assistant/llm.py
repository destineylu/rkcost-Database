"""One chat completion against the configured OpenAI-compatible endpoint, JSON in and out."""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from django.core.exceptions import ValidationError

from backend.analysis.model_runtime import NoRedirect

# Several people may ask at once; the provider limits concurrency, not this process.
SLOTS = threading.BoundedSemaphore(3)
TIMEOUT = 180
class Truncated(ValidationError):
    """The answer hit the output limit; the caller may ask again for a shorter one."""


KEY_FILE = Path(__file__).resolve().parents[2] / 'runtime/registry/model-provider/private/api.key'


def api_key(config):
    env = config.get('ai_key_env')
    key = os.environ.get(env, '') if env else ''
    if not key:
        try:
            key = KEY_FILE.read_text(encoding='ascii').strip()
        except OSError as exc:
            raise ValidationError('模型密钥未配置：请在系统设置中填写密钥环境变量名，或按启动手册放置密钥文件') from exc
    if not key or '\n' in key or '\r' in key:
        raise ValidationError('模型密钥格式无效')
    return key


def chat(messages, config, *, max_tokens=4000):
    """(parsed JSON object, call metadata). Retries once when the provider answers 5xx."""
    if not config['endpoint'].startswith('https://'):
        raise ValidationError('模型地址必须是 HTTPS')
    body = json.dumps({'model': config['model'], 'messages': messages, 'temperature': 0, 'max_tokens': max_tokens,
                       'response_format': {'type': 'json_object'}}, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(config['endpoint'] + '/chat/completions', body,
                                     {'Content-Type': 'application/json', 'Authorization': 'Bearer ' + api_key(config)})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    if not SLOTS.acquire(timeout=30):
        raise ValidationError('模型繁忙，请稍后再问')
    started = time.monotonic()
    try:
        for attempt in (1, 2):
            try:
                with opener.open(request, timeout=TIMEOUT) as response:
                    data = json.loads(response.read(2000000))
                break
            except urllib.error.HTTPError as exc:
                if attempt == 2 or exc.code < 500:
                    raise ValidationError(f'模型服务返回错误（HTTP {exc.code}）') from exc
            except (OSError, ValueError) as exc:
                raise ValidationError('模型服务连接失败：' + type(exc).__name__) from exc
        choice = data['choices'][0]
        if choice.get('finish_reason') == 'length':
            raise Truncated('模型回答过长被截断，请把问题缩小一些')
        content = choice['message']['content']
        try:
            value = json.loads(content)
        except ValueError:
            # Some answers wrap the object in prose or a code fence.
            start, end = content.find('{'), content.rfind('}')
            value = json.loads(content[start:end + 1]) if start >= 0 < end else None
        if not isinstance(value, dict):
            raise ValidationError('模型返回的不是约定的 JSON 对象')
        return value, {'model': config['model'], 'endpoint': config['endpoint'], 'usage': data.get('usage', {}),
                       'elapsed_seconds': round(time.monotonic() - started, 2), 'sent_chars': len(body)}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValidationError('模型返回内容不符合约定') from exc
    finally:
        SLOTS.release()
