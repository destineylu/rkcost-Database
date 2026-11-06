"""One chat completion against the configured OpenAI-compatible endpoint, JSON in and out."""
import json
import os
import socket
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
    from backend.analysis.model_runtime import ENDPOINT
    env = config.get('ai_key_env')
    key = os.environ.get(env, '') if env else ''
    if env and not key:
        raise ValidationError(f'环境变量 {env} 中没有模型密钥')
    if not key:
        # The project key file belongs to the built-in endpoint only; it is never sent anywhere else.
        if config.get('endpoint', '').rstrip('/') != ENDPOINT:
            raise ValidationError('该模型未设置密钥环境变量名')
        try:
            key = KEY_FILE.read_text(encoding='ascii').strip()
        except OSError as exc:
            raise ValidationError('模型密钥未配置：请在系统设置中填写密钥环境变量名，或按启动手册放置密钥文件') from exc
    if not key or '\n' in key or '\r' in key:
        raise ValidationError('模型密钥格式无效')
    return key


class Cancelled(Exception):
    """The person stopped the question; raised from the on_text hook."""


def read_stream(response, on_text):
    """Content, finish reason and usage from a server-sent-events completion, reporting text as it arrives."""
    parts, finish, usage = [], None, {}
    for raw in response:
        line = raw.decode('utf-8', 'ignore').strip()
        if not line.startswith('data:'):
            continue
        payload = line[5:].strip()
        if payload == '[DONE]':
            break
        chunk = json.loads(payload)
        usage = chunk.get('usage') or usage
        for choice in chunk.get('choices') or []:
            piece = (choice.get('delta') or {}).get('content') or ''
            if piece:
                parts.append(piece)
            # Called on every chunk (also while the model is still reasoning) so a cancel is noticed quickly.
            on_text(''.join(parts))
            finish = choice.get('finish_reason') or finish
    return ''.join(parts), finish, usage


def chat(messages, config, *, max_tokens=4000, on_text=None):
    """(parsed JSON object, call metadata) from the default model, or from the next enabled model when it fails.

    config['connections'] is the ordered list from settings; a config without it is one connection.
    A truncated answer or a cancel is not a connection problem and is not retried on another model.
    meta['fallback'] lists the models that failed before the one that answered.
    """
    connections = config.get('connections') or [config]
    failures = []
    for connection in connections:
        try:
            value, meta = call_one(messages, connection, max_tokens=max_tokens, on_text=on_text)
        except (Truncated, Cancelled):
            raise
        except ValidationError as exc:
            failures.append({'model': connection.get('label') or connection.get('model'), 'reason': '；'.join(exc.messages)[:200]})
            continue
        meta['label'] = connection.get('label') or connection.get('model')
        meta['fallback'] = failures
        return value, meta
    if len(failures) == 1:
        raise ValidationError(f"大模型调用失败（{failures[0]['model']}）：{failures[0]['reason']}")
    raise ValidationError('所有已启用的大模型都调用失败：' + '；'.join(f"{f['model']}：{f['reason']}" for f in failures))


def call_one(messages, config, *, max_tokens=4000, on_text=None):
    """One model connection. With on_text the answer is streamed; a 5xx answer or a timeout is retried once."""
    if not config['endpoint'].startswith('https://'):
        raise ValidationError('模型地址必须是 HTTPS')
    body = json.dumps({'model': config['model'], 'messages': messages, 'temperature': 0, 'max_tokens': max_tokens,
                       'stream': on_text is not None, 'response_format': {'type': 'json_object'}}, ensure_ascii=False).encode('utf-8')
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
                    if on_text is None:
                        data = json.loads(response.read(2000000))
                        choice = data['choices'][0]
                        content, finish, usage = choice['message']['content'], choice.get('finish_reason'), data.get('usage', {})
                    else:
                        content, finish, usage = read_stream(response, on_text)
                break
            except urllib.error.HTTPError as exc:
                if attempt == 2 or exc.code < 500:
                    raise ValidationError(f'模型服务返回错误（HTTP {exc.code}）') from exc
            except (TimeoutError, socket.timeout) as exc:
                if attempt == 2:
                    raise ValidationError('模型服务超时（已重试一次），请稍后重试') from exc
            except (OSError, ValueError) as exc:
                raise ValidationError('模型服务连接失败：' + type(exc).__name__) from exc
        if finish == 'length':
            raise Truncated('模型回答过长被截断，请把问题缩小一些')
        try:
            value = json.loads(content)
        except ValueError:
            # Some answers wrap the object in prose or a code fence.
            start, end = content.find('{'), content.rfind('}')
            value = json.loads(content[start:end + 1]) if start >= 0 < end else None
        if not isinstance(value, dict):
            raise ValidationError('模型返回的不是约定的 JSON 对象')
        return value, {'model': config['model'], 'endpoint': config['endpoint'], 'usage': usage or {},
                       'elapsed_seconds': round(time.monotonic() - started, 2), 'sent_chars': len(body)}
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValidationError('模型返回内容不符合约定') from exc
    finally:
        SLOTS.release()
