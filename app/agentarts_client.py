"""Optional AgentArts workflow; local evidence and decisions stay authoritative."""
import json
import math
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock
from time import monotonic
from uuid import uuid4

import httpx
from pydantic import HttpUrl

from .deliberation import assert_no_automation_signals

ROOT = Path(__file__).resolve().parents[1]
_lock = Lock()
TOOLS = {
    'ict_review_skills': '核对四项 ICT 技能原文证据',
    'ict_plan_strengthening': '面试通过后对照岗位要求生成补强清单',
    'verihire_scan_resume': '拆解简历并按岗位技能核查',
    'verihire_draft_interview': '整理 T2 四维面试报告草稿',
    'verihire_build_learning_plan': '人工确认面试通过后生成学习计划草稿',
}


def _path():
    return Path(os.getenv('AGENTARTS_CONFIG_PATH') or ROOT / 'data' / 'agentarts_config.json')


def _saved():
    try:
        data = json.loads(_path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict):
        raise ValueError('配置格式错误')
    return data


def _validate(endpoint):
    if not endpoint:
        return
    url = HttpUrl(endpoint)
    if not re.match(r'^https?://[^/]', endpoint, re.I) or re.search(r'[\s\\]', endpoint) or url.username or url.password or url.fragment:
        raise ValueError('Endpoint 格式错误')


def _config():
    saved = _saved()
    config = {}
    for field in ('endpoint', 'api_key', 'app_id', 'timeout_seconds'):
        config[field] = str(os.getenv('AGENTARTS_' + field.upper(), saved.get(field, ''))).strip()
    _validate(config['endpoint'])
    timeout = float(config['timeout_seconds'] or 10)
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError('超时时间无效')
    config['timeout_seconds'] = timeout
    return config


def save_agentarts_config(endpoint: str, app_id: str = '', api_key: str | None = None, clear_api_key: bool = False):
    endpoint = endpoint.strip()
    _validate(endpoint)
    with _lock:
        data = _saved()
        key = '' if clear_api_key else (api_key or '').strip() or data.get('api_key', '')
        data.update(endpoint=endpoint, app_id=app_id.strip(), api_key=key)
        path = _path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf-8') as temp:
            try:
                os.fchmod(temp.fileno(), 0o600)
                json.dump(data, temp, ensure_ascii=False)
                temp.flush()
                os.replace(temp.name, path)
            finally:
                Path(temp.name).unlink(missing_ok=True)
        return get_agentarts_status()


def get_agentarts_status():
    config = _config()
    key = config['api_key']
    ready = bool(config['endpoint'] and key)
    return {
        'configured': ready, 'mode': 'cloud' if ready else 'local_fallback',
        'endpoint': config['endpoint'], 'app_id': config['app_id'],
        'api_key_masked': ('sk-****' + key[-4:] if len(key) > 7 else '****') if key else '',
        'mcp_endpoint_path': '/mcp', 'mcp_health_path': '/health',
        'mcp_tools': [{'name': name, 'summary': summary} for name, summary in TOOLS.items()],
    }


def _invoke(config, task_type, payload):
    headers = {'Authorization': 'Bearer ' + config['api_key'], 'Content-Type': 'application/json',
               'X-Hw-Agentarts-Session-Id': str(uuid4())}
    start = monotonic()
    response = None
    try:
        response = httpx.post(config['endpoint'], headers=headers, timeout=config['timeout_seconds'],
                              json={'task_type': task_type, 'app_id': config['app_id'], 'payload': payload})
        detail = '连接成功' if response.is_success else f'AgentArts HTTP {response.status_code}'
    except httpx.TimeoutException:
        detail = 'AgentArts 请求超时'
    except (httpx.HTTPError, httpx.InvalidURL, ValueError):
        detail = 'AgentArts 连接或请求失败'
    return response, {'ok': response is not None and response.is_success, 'mode': 'cloud',
                      'status_code': response.status_code if response is not None else None,
                      'latency_ms': round((monotonic() - start) * 1000), 'detail': detail}


def test_agentarts_connection():
    config = _config()
    if not config['endpoint'] or not config['api_key']:
        return {'ok': False, 'mode': 'local_fallback', 'latency_ms': None,
                'detail': '尚未配置华为云 AgentArts Endpoint 或 API Key'}
    return _invoke(config, 'ping', {})[1]


def enhance_with_agentarts(task_type: str, payload: dict, local_result: dict) -> tuple[dict, dict]:
    local = {'provider': 'local_deterministic', 'cloud_used': False}
    try:
        config = _config()
    except (OSError, ValueError):
        return local_result, {**local, 'reason': 'AgentArts 配置无效'}
    if not config['endpoint'] or not config['api_key']:
        return local_result, {**local, 'reason': '未配置 AgentArts 云端凭据，已使用本地确定性引擎'}
    response, info = _invoke(config, task_type, payload)
    local['latency_ms'] = info['latency_ms']
    if not info['ok']:
        return local_result, {**local, 'reason': info['detail']}
    try:
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError
        assert_no_automation_signals(body)
        text = json.dumps(body, ensure_ascii=False)
        if config['api_key'] in text or re.search(r'评分|打分|排名|排序|score|rank|\b(?:hire|reject)\b', text, re.I):
            raise ValueError
    except (ValueError, RecursionError):
        return local_result, {**local, 'reason': '已拦截云端违规或无效输出'}
    extra = {}
    summary = body.get('cloud_summary')
    if isinstance(summary, str) and summary.strip():
        extra['cloud_summary'] = summary.strip()
    questions = body.get('follow_ups')
    if isinstance(questions, list) and questions and all(isinstance(item, str) and item.strip() for item in questions):
        extra['cloud_follow_ups'] = questions
    if not extra:
        return local_result, {**local, 'reason': '云端未返回有效补充建议'}
    return {**local_result, **extra}, {'provider': 'huawei_agentarts', 'cloud_used': True,
                                      'latency_ms': info['latency_ms']}
