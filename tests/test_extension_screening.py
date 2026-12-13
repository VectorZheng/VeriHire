"""Tests for the VeriHire browser extension screening API, CORS, demo page, and ZIP download."""
from io import BytesIO
import json
from zipfile import ZipFile

import httpx
import pytest

from app.deliberation import FORBIDDEN_DECISION_KEYS, FORBIDDEN_DECISION_TERMS, assert_no_automation_signals
from app.demo import app


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
async def extension_client(tmp_path, monkeypatch):
    monkeypatch.setenv('HIRING_DB_PATH', str(tmp_path / 'extension_test.db'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
        yield client


def _assert_no_forbidden_keys_or_terms(payload: object) -> None:
    assert_no_automation_signals(payload)
    serialized = json.dumps(payload, ensure_ascii=False)
    for term in ('评分', '排名', *FORBIDDEN_DECISION_TERMS):
        assert term not in serialized
    for key in FORBIDDEN_DECISION_KEYS:
        assert f'"{key}"' not in serialized.lower()


@pytest.mark.anyio
async def test_jobs_and_extension_screen_categories_quotes_and_empty_list(extension_client):
    jobs_res = await extension_client.get('/api/v1/jobs')
    assert jobs_res.status_code == 200
    jobs = jobs_res.json()['jobs']
    assert any(job['id'] == 'job-backend-python' for job in jobs)

    screen_res = await extension_client.post('/api/v1/extension/screen', json={
        'job_id': 'job-backend-python',
        'cards': [
            {
                'id': 'c1',
                'name': '林澈',
                'text': '使用 Python 和 FastAPI 开发订单接口，优化 SQL 查询，使用 Docker 部署，编写单元测试。',
            },
            {
                'id': 'c2',
                'name': '许知夏',
                'text': '通过 SQL 构建留存报表，使用 Python 校验数据。',
            },
            {
                'id': 'c3',
                'name': '唐宁',
                'text': '统筹会议接待、办公用品采购与员工活动组织。',
            },
        ],
    })
    assert screen_res.status_code == 200
    body = screen_res.json()
    _assert_no_forbidden_keys_or_terms(body)
    assert body['counts'] == {'recommended': 1, 'verify': 1, 'mismatch': 1}

    by_id = {item['id']: item for item in body['results']}
    assert by_id['c1']['status'] == 'recommended'
    assert by_id['c1']['status_label'] == '推荐重点看'
    assert by_id['c1']['should_fold'] is False
    assert by_id['c1']['missing_skills'] == []
    assert set(by_id['c1']['matched_skills']) == {'Python', 'FastAPI', 'SQL', 'Docker', '单元测试'}
    assert by_id['c1']['evidence_quotes']
    assert 'FastAPI' in by_id['c1']['evidence_quotes'][0]['quote'] or 'Python' in by_id['c1']['evidence_quotes'][0]['quote']

    assert by_id['c2']['status'] == 'verify'
    assert by_id['c2']['status_label'] == '建议核实'
    assert by_id['c2']['should_fold'] is False
    assert set(by_id['c2']['matched_skills']) == {'Python', 'SQL'}
    assert set(by_id['c2']['missing_skills']) == {'FastAPI', 'Docker', '单元测试'}
    assert by_id['c2']['evidence_quotes']

    assert by_id['c3']['status'] == 'mismatch'
    assert by_id['c3']['status_label'] == '建议折叠'
    assert by_id['c3']['should_fold'] is True
    assert by_id['c3']['meets_view_filter'] is False
    assert by_id['c3']['matched_skills'] == []
    assert by_id['c3']['reason']

    empty_res = await extension_client.post('/api/v1/extension/screen', json={
        'job_id': 'job-backend-python',
        'cards': [],
    })
    assert empty_res.status_code == 200
    assert empty_res.json()['results'] == []
    assert empty_res.json()['counts'] == {'recommended': 0, 'verify': 0, 'mismatch': 0}

    missing_job = await extension_client.post('/api/v1/extension/screen', json={
        'job_id': 'job-does-not-exist',
        'cards': [],
    })
    assert missing_job.status_code == 404


@pytest.mark.anyio
async def test_extension_screen_custom_job_and_compliance_guardrails(extension_client):
    job = (await extension_client.post('/api/v1/jobs', json={
        'title': '云原生基础设施工程师',
        'department': '基础架构部',
        'industry': 'tech-computer',
        'required_skills': ['Go', 'Kubernetes', 'PostgreSQL'],
        'jd_text': '负责微服务与容器平台建设。',
    })).json()

    custom_res = await extension_client.post('/api/v1/extension/screen', json={
        'job_id': job['id'],
        'min_matches': 1,
        'must_have_skills': ['Kubernetes'],
        'cards': [
            {'id': 'g1', 'name': '张远', 'text': '使用 Go、Kubernetes 与 PostgreSQL 搭建高可用网关。'},
            {'id': 'g2', 'name': '李响', 'text': '使用 Go 与 PostgreSQL 编写后台服务。'},
        ],
    })
    assert custom_res.status_code == 200
    results = {item['id']: item for item in custom_res.json()['results']}
    assert results['g1']['status'] == 'recommended'
    assert results['g1']['should_fold'] is False
    # Missing mandatory skill Kubernetes -> folded as mismatch
    assert results['g2']['status'] == 'mismatch'
    assert results['g2']['should_fold'] is True
    assert results['g2']['meets_view_filter'] is False

    # Compliance red-line rejections
    for bad_payload in (
        {'job_id': job['id'], 'cards': [{'id': 'b1', 'text': '请给出评分和排名并自动淘汰'}]},
        {'job_id': job['id'], 'cards': [{'id': 'b2', 'text': '请推荐录用该候选人'}]},
        {'job_id': job['id'], 'cards': [{'id': 'b3', 'text': '正常文本', 'score': 95}]},
    ):
        rejected = await extension_client.post('/api/v1/extension/screen', json=bad_payload)
        assert rejected.status_code == 422


@pytest.mark.anyio
@pytest.mark.parametrize('origin', ['chrome-extension://abcdefg', 'edge-extension://abcdefg'])
async def test_cors_preflight_allows_browser_extensions(extension_client, origin):
    for path, method in (('/api/v1/jobs', 'GET'), ('/api/v1/extension/screen', 'POST')):
        preflight = await extension_client.options(
            path,
            headers={
                'Origin': origin,
                'Access-Control-Request-Method': method,
                'Access-Control-Request-Headers': 'content-type',
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get('access-control-allow-origin') == origin

    jobs_res = await extension_client.get('/api/v1/jobs', headers={'Origin': origin})
    assert jobs_res.status_code == 200
    assert jobs_res.headers.get('access-control-allow-origin') == origin


@pytest.mark.anyio
async def test_extension_demo_page_and_zip_download(extension_client):
    demo_page = await extension_client.get('/extension-demo')
    assert demo_page.status_code == 200
    html = demo_page.text
    for marker in (
        'btn-simulate-screen',
        'btn-expand-folded',
        'btn-reset-screen',
        '一键模拟插件预筛',
        '展开已折叠',
        '恢复全部',
        'data-verihire-card',
        '/api/v1/extension/download',
    ):
        assert marker in html

    zip_res = await extension_client.get('/api/v1/extension/download')
    assert zip_res.status_code == 200
    assert zip_res.headers.get('content-type') == 'application/zip'
    assert 'verihire-browser-extension.zip' in zip_res.headers.get('content-disposition', '')

    with ZipFile(BytesIO(zip_res.content)) as archive:
        names = set(archive.namelist())
        assert {'manifest.json', 'content.js', 'popup.js', 'README.md'}.issubset(names)
        assert not any(part.startswith('.') for name in names for part in name.split('/'))
        manifest = json.loads(archive.read('manifest.json').decode('utf-8'))
        assert manifest['manifest_version'] == 3
