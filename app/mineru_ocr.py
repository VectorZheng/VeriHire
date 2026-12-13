"""MinerU OCR integration via a configured HTTP API or local CLI."""
from __future__ import annotations

import json
import math
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TIMEOUT_SECONDS = 120.0
UNCONFIGURED_GUIDANCE = (
    '尚未配置 MinerU OCR 服务（MINERU_API_URL），本机也未检测到 mineru / magic-pdf CLI，'
    '无法自动识别图片或扫描件 PDF；请配置 MINERU_API_URL 或改传文本 PDF / Word (.docx) 简历。'
)
_CONTENT_KEYS = ('md_content', 'markdown', 'text', 'content', 'data', 'result', 'output', 'pages')
_DIRECT_TEXT_KEYS = {'md_content', 'markdown', 'text', 'content', 'data', 'result', 'output', 'pages'}


def _path() -> Path:
    return Path(os.getenv('MINERU_CONFIG_PATH') or ROOT / 'data' / 'mineru_config.json')


def _stored(*, strict: bool = True) -> dict:
    try:
        config = json.loads(_path().read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        if strict:
            raise ValueError('无法读取 MinerU 配置，请检查文件权限和 JSON 格式') from None
        return {}
    if not isinstance(config, dict):
        if strict:
            raise ValueError('MinerU 配置必须是 JSON 对象')
        return {}
    return config


def _timeout(value, *, strict: bool = True) -> float:
    try:
        seconds = float(value)
        if math.isfinite(seconds) and seconds > 0:
            return seconds
    except (TypeError, ValueError, OverflowError):
        pass
    if strict:
        raise ValueError('MinerU 超时时间必须为正数')
    return DEFAULT_TIMEOUT_SECONDS


def _resolve_api_key(config: dict) -> str:
    if 'MINERU_API_KEY' in os.environ:
        return os.environ['MINERU_API_KEY'].strip()
    if 'MINERU_API_TOKEN' in os.environ:
        return os.environ['MINERU_API_TOKEN'].strip()
    return str(config.get('api_key') or config.get('api_token') or '').strip()


def _settings(*, strict: bool = False) -> tuple[str, str, float, str]:
    config = _stored(strict=strict)
    url = str(os.getenv('MINERU_API_URL', config.get('api_url', ''))).strip()
    api_key = _resolve_api_key(config)
    raw_timeout = os.getenv('MINERU_TIMEOUT_SECONDS', config.get('timeout_seconds', DEFAULT_TIMEOUT_SECONDS))
    timeout = _timeout(raw_timeout, strict=strict)
    cli = shutil.which('mineru') or shutil.which('magic-pdf') or ''
    return url, api_key, timeout, cli


def _mask_api_key(api_key: str) -> str:
    if not api_key:
        return ''
    if len(api_key) > 8:
        return '****' + api_key[-4:]
    return '****'


def _mask_url(url: str, api_key: str) -> str:
    if url and api_key:
        return url.replace(api_key, '****')
    return url


def get_mineru_status() -> dict:
    """Return sanitized MinerU backend availability without exposing raw secrets."""
    url, api_key, timeout, cli = _settings(strict=False)
    api_configured = bool(url)
    cli_available = bool(cli)
    cli_name = Path(cli).name if cli else ''
    mode = 'api' if api_configured else ('cli' if cli_available else 'unconfigured')
    ready = api_configured or cli_available

    if mode == 'api':
        hint = '已配置远程 MinerU API，可用于解析图片简历与扫描件 PDF。'
    elif mode == 'cli':
        hint = f'已检测到本机 {cli_name} CLI，可用于解析图片简历与扫描件 PDF。'
    else:
        hint = (
            '尚未配置 MinerU OCR 服务（MINERU_API_URL），本机也未检测到 mineru / magic-pdf CLI；'
            '图片及扫描件 PDF 暂无法自动识别。'
        )

    return {
        'api_configured': api_configured,
        'cli_available': cli_available,
        'cli_name': cli_name,
        'mode': mode,
        'ready': ready,
        'hint': hint,
        'configured': ready,
        'api_url': _mask_url(url, api_key),
        'api_key_configured': bool(api_key),
        'api_key_masked': _mask_api_key(api_key),
        'cli_bin': cli,
        'timeout_seconds': timeout,
    }


def save_mineru_config(
    api_url: str,
    api_key: str | None = None,
    clear_api_key: bool = False,
    timeout_seconds: float | None = None,
    *,
    api_token: str | None = None,
    clear_api_token: bool = False,
) -> dict:
    """Persist optional MinerU API settings with restricted file permissions."""
    path = _path()
    previous = _stored(strict=True)
    clean_url = api_url.strip()
    incoming_key = api_key if api_key is not None else api_token
    key = (incoming_key or '').strip()
    if not key and previous.get('api_url') == clean_url:
        key = str(previous.get('api_key') or previous.get('api_token') or '').strip()
    should_clear = clear_api_key or clear_api_token
    config = {
        'api_url': clean_url,
        'api_key': '' if should_clear else key,
        'timeout_seconds': _timeout(
            previous.get('timeout_seconds', DEFAULT_TIMEOUT_SECONDS) if timeout_seconds is None else timeout_seconds,
            strict=True,
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8', delete=False) as output:
        temporary = Path(output.name)
        try:
            os.fchmod(output.fileno(), 0o600)
            json.dump(config, output, ensure_ascii=False)
            output.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return get_mineru_status()


def _extract_markdown(payload) -> str:
    if isinstance(payload, str):
        return payload.strip()
    if isinstance(payload, list):
        return '\n'.join(part for item in payload if (part := _extract_markdown(item)))
    if not isinstance(payload, dict):
        return ''
    for key in _CONTENT_KEYS:
        text = _extract_markdown(payload.get(key))
        if text:
            return text
    results = payload.get('results')
    if isinstance(results, dict) and not (results.keys() & _DIRECT_TEXT_KEYS):
        results = list(results.values())
    return _extract_markdown(results) if results is not None else ''


def _safe_suffix(filename: str) -> str:
    suffix = Path(filename or '').suffix.lower()
    if re.fullmatch(r'\.[a-z0-9]{1,10}', suffix):
        return suffix
    return '.pdf'


def _run_cli(cli: str, filename: str, content: bytes, timeout: float) -> str:
    with tempfile.TemporaryDirectory() as directory:
        source = Path(directory) / f'resume{_safe_suffix(filename)}'
        source.write_bytes(content)
        output = Path(directory) / 'output'
        output.mkdir()
        command = [cli, '-p', str(source), '-o', str(output), '-m', 'ocr']
        subprocess.run(command, check=True, timeout=timeout, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        parts = [
            path.read_text(encoding='utf-8', errors='replace').strip()
            for path in sorted(output.rglob('*.md'))
        ]
        return '\n'.join(part for part in parts if part)


def _degraded(engine: str, warning: str) -> dict:
    return {'ok': False, 'text': '', 'engine': engine, 'warning': warning}


def extract_with_mineru(filename: str, content: bytes) -> dict:
    """Extract Markdown/text from an image or PDF via MinerU API or CLI, degrading cleanly on error."""
    url, api_key, timeout, cli = _settings(strict=False)
    active_engine = 'mineru_api' if url else ('mineru_cli' if cli else 'unconfigured')

    if not content:
        return _degraded(active_engine, '上传的文件内容为空，无法进行 MinerU OCR 解析。')

    if not url and not cli:
        return _degraded('unconfigured', UNCONFIGURED_GUIDANCE)

    if url:
        safe_name = Path(filename or 'resume').name or 'resume'
        mime = mimetypes.guess_type(safe_name)[0] or 'application/octet-stream'
        headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        try:
            response = httpx.post(
                url,
                files={'file': (safe_name, content, mime)},
                headers=headers,
                timeout=timeout,
            )
            response.raise_for_status()
            content_type = response.headers.get('content-type', '').lower()
            try:
                payload = response.json()
            except ValueError:
                if 'json' in content_type:
                    return _degraded(
                        'mineru_api',
                        'MinerU API 返回了无效的 JSON 响应，已降级处理；请检查服务接口或改传文本 PDF / Word (.docx) 简历。',
                    )
                payload = response.text
        except httpx.TimeoutException:
            return _degraded(
                'mineru_api',
                'MinerU API 请求超时，已降级处理；请稍后重试、调整 MINERU_TIMEOUT_SECONDS 或改传文本 PDF / Word (.docx) 简历。',
            )
        except httpx.HTTPStatusError as exc:
            return _degraded(
                'mineru_api',
                f'MinerU API 返回异常状态码（HTTP {exc.response.status_code}），已降级处理；'
                '请检查 MINERU_API_URL 与 MINERU_API_KEY 配置或改传文本 PDF / Word (.docx) 简历。',
            )
        except (httpx.HTTPError, httpx.InvalidURL, OSError, ValueError):
            return _degraded(
                'mineru_api',
                'MinerU API 调用失败，已降级处理；请检查 MINERU_API_URL 服务连通性或改传文本 PDF / Word (.docx) 简历。',
            )

        text = _extract_markdown(payload).strip()
        if not text:
            return _degraded(
                'mineru_api',
                'MinerU API 未返回可用的简历文本，请检查图片/PDF 清晰度或改传文本 PDF / Word (.docx) 简历。',
            )
        return {'ok': True, 'text': text, 'engine': 'mineru_api', 'warning': ''}

    cli_name = Path(cli).name or 'mineru'
    try:
        text = _run_cli(cli, filename, content, timeout).strip()
    except subprocess.TimeoutExpired:
        return _degraded(
            'mineru_cli',
            f'本机 {cli_name} CLI 执行超时，已降级处理；请检查文件大小或改传文本 PDF / Word (.docx) 简历。',
        )
    except (subprocess.SubprocessError, OSError, ValueError):
        return _degraded(
            'mineru_cli',
            f'本机 {cli_name} CLI 执行失败，已降级处理；请检查 CLI 环境或改传文本 PDF / Word (.docx) 简历。',
        )

    if not text:
        return _degraded(
            'mineru_cli',
            f'本机 {cli_name} CLI 未输出有效 Markdown 文本，请检查文件清晰度或改传文本 PDF / Word (.docx) 简历。',
        )
    return {'ok': True, 'text': text, 'engine': 'mineru_cli', 'warning': ''}
