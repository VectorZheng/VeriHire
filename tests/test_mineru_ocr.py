"""Unit and integration tests for MinerU OCR and scanned/image resume parsing."""
from __future__ import annotations

import io
import json
from pathlib import Path
import shutil
import subprocess

import httpx
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from app import mineru_ocr, resume_scanner
from app.deliberation import assert_no_automation_signals
from app.demo import app


def _make_pdf(text: str | None = None) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    if text:
        font = DictionaryObject({
            NameObject('/Type'): NameObject('/Font'),
            NameObject('/Subtype'): NameObject('/Type1'),
            NameObject('/BaseFont'): NameObject('/Helvetica'),
        })
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 12 Tf 72 720 Td ({text}) Tj ET'.encode('latin-1'))
        page[NameObject('/Contents')] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def isolated_mineru_env(tmp_path, monkeypatch):
    monkeypatch.setenv('MINERU_CONFIG_PATH', str(tmp_path / 'mineru_config.json'))
    monkeypatch.delenv('MINERU_API_URL', raising=False)
    monkeypatch.delenv('MINERU_API_KEY', raising=False)
    monkeypatch.delenv('MINERU_API_TOKEN', raising=False)
    monkeypatch.delenv('MINERU_TIMEOUT_SECONDS', raising=False)
    monkeypatch.setattr(shutil, 'which', lambda _: None)
    return tmp_path


def test_mineru_status_unconfigured_api_and_cli_modes(isolated_mineru_env, monkeypatch):
    # 1. Unconfigured
    unconfigured = mineru_ocr.get_mineru_status()
    assert unconfigured['api_configured'] is False
    assert unconfigured['cli_available'] is False
    assert unconfigured['cli_name'] == ''
    assert unconfigured['mode'] == 'unconfigured'
    assert unconfigured['ready'] is False
    assert 'MINERU_API_URL' in unconfigured['hint']
    assert_no_automation_signals(unconfigured)

    # 2. API mode with secret key never exposed in plaintext
    secret = 'sk-mineru-very-secret-987654'
    monkeypatch.setenv('MINERU_API_URL', f'https://mineru.example.com/parse?key={secret}')
    monkeypatch.setenv('MINERU_API_KEY', secret)
    monkeypatch.setenv('MINERU_TIMEOUT_SECONDS', '45')
    api_status = mineru_ocr.get_mineru_status()
    assert api_status['api_configured'] is True
    assert api_status['mode'] == 'api'
    assert api_status['ready'] is True
    assert api_status['timeout_seconds'] == 45.0
    assert secret not in json.dumps(api_status, ensure_ascii=False)
    assert api_status['api_key_masked'].startswith('****')
    assert_no_automation_signals(api_status)

    # 3. CLI mode (magic-pdf)
    monkeypatch.delenv('MINERU_API_URL', raising=False)
    monkeypatch.delenv('MINERU_API_KEY', raising=False)
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/local/bin/magic-pdf' if name == 'magic-pdf' else None)
    cli_status = mineru_ocr.get_mineru_status()
    assert cli_status['api_configured'] is False
    assert cli_status['cli_available'] is True
    assert cli_status['cli_name'] == 'magic-pdf'
    assert cli_status['mode'] == 'cli'
    assert cli_status['ready'] is True
    assert 'magic-pdf' in cli_status['hint']
    assert_no_automation_signals(cli_status)


def test_extract_with_mineru_unconfigured_degrades_gracefully(isolated_mineru_env):
    res = mineru_ocr.extract_with_mineru('scan.png', b'\x89PNG\r\n\x1a\nfake')
    assert res['ok'] is False
    assert res['text'] == ''
    assert res['engine'] == 'unconfigured'
    assert 'MINERU_API_URL' in res['warning']
    assert_no_automation_signals(res)


@pytest.mark.parametrize(
    ('payload', 'content_type', 'expected_text'),
    [
        ({'md_content': '# 张三\n熟悉 Python'}, 'application/json', '# 张三\n熟悉 Python'),
        ({'markdown': '# 李四\n项目经历'}, 'application/json', '# 李四\n项目经历'),
        ({'text': '纯文本返回'}, 'application/json', '纯文本返回'),
        ({'content': 'content 字段返回'}, 'application/json', 'content 字段返回'),
        ({'results': [{'md_content': '第一页'}, {'md_content': '第二页'}]}, 'application/json', '第一页\n第二页'),
        ({'results': {'resume.pdf': {'md_content': '字典嵌套结果'}}}, 'application/json', '字典嵌套结果'),
        ({'data': {'markdown': 'data.markdown 字段'}}, 'application/json', 'data.markdown 字段'),
        ('# Markdown 文本直出', 'text/markdown; charset=utf-8', '# Markdown 文本直出'),
    ],
)
def test_extract_with_mineru_api_formats_and_bearer_auth(isolated_mineru_env, monkeypatch, payload, content_type, expected_text):
    monkeypatch.setenv('MINERU_API_URL', 'https://mineru.local/api/v1/parse')
    monkeypatch.setenv('MINERU_API_KEY', 'mineru-bearer-secret')
    monkeypatch.setenv('MINERU_TIMEOUT_SECONDS', '30')

    captured = {}

    def fake_post(url, *, files, headers, timeout):
        captured['url'] = url
        captured['files'] = files
        captured['headers'] = headers
        captured['timeout'] = timeout
        req = httpx.Request('POST', url)
        if isinstance(payload, str):
            return httpx.Response(200, text=payload, headers={'content-type': content_type}, request=req)
        return httpx.Response(200, json=payload, headers={'content-type': content_type}, request=req)

    monkeypatch.setattr(httpx, 'post', fake_post)

    res = mineru_ocr.extract_with_mineru('resume.png', b'fake-png-bytes')
    assert res['ok'] is True
    assert res['engine'] == 'mineru_api'
    assert res['text'] == expected_text
    assert res['warning'] == ''
    assert captured['url'] == 'https://mineru.local/api/v1/parse'
    assert captured['headers'] == {'Authorization': 'Bearer mineru-bearer-secret'}
    assert captured['timeout'] == 30.0
    assert captured['files']['file'][0] == 'resume.png'
    assert captured['files']['file'][1] == b'fake-png-bytes'


def test_extract_with_mineru_api_timeout_and_http_error_degrade(isolated_mineru_env, monkeypatch):
    monkeypatch.setenv('MINERU_API_URL', 'https://mineru.local/api/v1/parse')

    def raise_timeout(url, **kwargs):
        raise httpx.ReadTimeout('read timed out', request=httpx.Request('POST', url))

    monkeypatch.setattr(httpx, 'post', raise_timeout)
    timeout_res = mineru_ocr.extract_with_mineru('scan.pdf', b'%PDF-1.4')
    assert timeout_res['ok'] is False
    assert timeout_res['text'] == ''
    assert timeout_res['engine'] == 'mineru_api'
    assert '超时' in timeout_res['warning']
    assert_no_automation_signals(timeout_res)

    def return_502(url, **kwargs):
        req = httpx.Request('POST', url)
        return httpx.Response(502, text='Bad Gateway', request=req)

    monkeypatch.setattr(httpx, 'post', return_502)
    http_res = mineru_ocr.extract_with_mineru('scan.pdf', b'%PDF-1.4')
    assert http_res['ok'] is False
    assert http_res['text'] == ''
    assert http_res['engine'] == 'mineru_api'
    assert '502' in http_res['warning']
    assert_no_automation_signals(http_res)


def test_extract_with_mineru_cli_success_and_failure(isolated_mineru_env, monkeypatch):
    monkeypatch.setattr(shutil, 'which', lambda name: '/usr/local/bin/mineru' if name == 'mineru' else None)

    def fake_run_ok(cmd, **kwargs):
        out_dir = Path(cmd[cmd.index('-o') + 1])
        nested = out_dir / 'resume' / 'ocr'
        nested.mkdir(parents=True, exist_ok=True)
        (nested / 'resume.md').write_text('姓名：赵敏\n项目经历\n使用 Python 和 Docker 部署服务。', encoding='utf-8')
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(subprocess, 'run', fake_run_ok)
    ok_res = mineru_ocr.extract_with_mineru('resume.jpg', b'jpeg-bytes')
    assert ok_res['ok'] is True
    assert ok_res['engine'] == 'mineru_cli'
    assert '赵敏' in ok_res['text']
    assert ok_res['warning'] == ''

    def fake_run_fail(cmd, **kwargs):
        raise subprocess.CalledProcessError(1, cmd)

    monkeypatch.setattr(subprocess, 'run', fake_run_fail)
    fail_res = mineru_ocr.extract_with_mineru('resume.jpg', b'jpeg-bytes')
    assert fail_res['ok'] is False
    assert fail_res['text'] == ''
    assert fail_res['engine'] == 'mineru_cli'
    assert 'mineru CLI' in fail_res['warning']
    assert_no_automation_signals(fail_res)


def test_resume_scanner_images_and_scanned_pdf_and_plain_pdf(isolated_mineru_env, monkeypatch):
    # 1. Plain text PDF (>= 30 non-whitespace chars) must NOT invoke MinerU OCR
    called = False

    def fail_if_called(filename, content):
        nonlocal called
        called = True
        return {'ok': True, 'text': 'should not be used', 'engine': 'mineru_api', 'warning': ''}

    monkeypatch.setattr(resume_scanner, 'extract_with_mineru', fail_if_called)
    rich_pdf = _make_pdf('Name: Alice Python FastAPI Docker SQL Redis Portfolio Experience 2025')
    extracted_rich = resume_scanner.extract_text_from_file('alice_resume.pdf', rich_pdf)
    assert called is False
    assert 'FastAPI' in extracted_rich

    # 2. Image resume without MinerU configured -> clear Chinese guidance (no 500)
    monkeypatch.setattr(resume_scanner, 'extract_with_mineru', mineru_ocr.extract_with_mineru)
    for ext in ('.png', '.jpg'):
        img_notice = resume_scanner.extract_text_from_file(f'resume{ext}', b'img-bytes')
        assert 'MINERU_API_URL' in img_notice
        assert 'PDF' in img_notice
        assert_no_automation_signals({'text': img_notice})

    # 3. Scanned PDF (< 30 non-whitespace chars) without MinerU configured -> fallback notice
    blank_pdf = _make_pdf(None)
    scanned_notice = resume_scanner.extract_text_from_file('scanned_resume.pdf', blank_pdf)
    assert '检测到疑似扫描件 PDF，尚未配置 MinerU OCR 服务（MINERU_API_URL）' in scanned_notice
    assert_no_automation_signals({'text': scanned_notice})

    # 4. Scanned PDF + Image resume when MinerU API succeeds
    monkeypatch.setenv('MINERU_API_URL', 'https://mineru.local/parse')
    ocr_markdown = '姓名：周云\n自我评价\n熟悉 Docker。\n项目经历\n使用 Python 与 FastAPI 重构订单接口，并编写 SQL 优化查询。'
    monkeypatch.setattr(
        httpx,
        'post',
        lambda url, **kwargs: httpx.Response(200, json={'md_content': ocr_markdown}, request=httpx.Request('POST', url)),
    )
    assert resume_scanner.extract_text_from_file('scanned_resume.pdf', blank_pdf) == ocr_markdown
    assert resume_scanner.extract_text_from_file('photo_resume.png', b'png-bytes') == ocr_markdown


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.mark.anyio
async def test_workspace_scan_endpoint_with_scanned_pdf_and_image(isolated_mineru_env, tmp_path, monkeypatch):
    monkeypatch.setenv('HIRING_DB_PATH', str(tmp_path / 'hiring_mineru.db'))
    blank_pdf = _make_pdf(None)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
        # 1. Unconfigured scanned PDF upload returns 200 with clear fallback explanation (not generic 422/500)
        res_unconf = await client.post(
            '/api/v1/candidates/scan',
            files={'file': ('scan_cv.pdf', blank_pdf, 'application/pdf')},
        )
        assert res_unconf.status_code == 200, res_unconf.text
        cand_unconf = res_unconf.json()['candidate']
        assert '检测到疑似扫描件 PDF，尚未配置 MinerU OCR 服务（MINERU_API_URL）' in cand_unconf['claim_text']

        # 2. Unconfigured image upload returns 200 with clear MinerU setup / PDF/DOCX guidance
        res_img_unconf = await client.post(
            '/api/v1/candidates/scan',
            files={'file': ('photo_cv.png', b'fake-png', 'image/png')},
        )
        assert res_img_unconf.status_code == 200, res_img_unconf.text
        assert 'MINERU_API_URL' in res_img_unconf.json()['candidate']['claim_text']

        # 3. Configured MinerU API parses image resume into normal structured review
        monkeypatch.setenv('MINERU_API_URL', 'https://mineru.local/parse')
        ocr_text = '姓名：林浩\n自我评价\n熟悉 Docker。\n项目经历\n使用 Python 和 FastAPI 开发后端服务并编写 SQL 查询和单元测试。'
        monkeypatch.setattr(
            httpx,
            'post',
            lambda url, **kwargs: httpx.Response(200, json={'data': {'markdown': ocr_text}}, request=httpx.Request('POST', url)),
        )
        res_img_ok = await client.post(
            '/api/v1/candidates/scan',
            files={'file': ('linhao.jpg', b'fake-jpg', 'image/jpeg')},
        )
        assert res_img_ok.status_code == 200, res_img_ok.text
        cand_ok = res_img_ok.json()['candidate']
        assert cand_ok['name'] == '林浩'
        assert cand_ok['job_id'] == 'job-backend-python'
        statuses = {i['skill']: i['status'] for i in cand_ok['review']['items']}
        assert statuses['Python'] == '有证据'
        assert statuses['FastAPI'] == '有证据'
        assert statuses['Docker'] == '只是自称'
