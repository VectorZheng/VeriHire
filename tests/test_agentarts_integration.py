from uuid import UUID

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.shared.memory import create_connected_server_and_client_session

from app import agentarts_client as cloud
from app.demo import app
from app.mcp_server import make_server


@pytest.fixture
def client(tmp_path, monkeypatch):
    for field in ('ENDPOINT', 'APP_ID', 'API_KEY', 'TIMEOUT_SECONDS'):
        monkeypatch.delenv('AGENTARTS_' + field, raising=False)
    monkeypatch.setenv('AGENTARTS_CONFIG_PATH', str(tmp_path / 'config.json'))
    monkeypatch.setenv('HIRING_DB_PATH', str(tmp_path / 'test.db'))
    with TestClient(app, base_url='http://localhost/api/v1/') as session:
        yield session


def test_mcp_protocol_and_probe():
    server = make_server()
    with TestClient(server.streamable_http_app()) as http:
        assert http.get('/health').status_code == 200

    async def run():
        async with create_connected_server_and_client_session(server) as session:
            async def call(name, **args):
                result = await session.call_tool(name, args)
                assert not result.isError, result.content
                return result.structuredContent

            review = await call('ict_review_skills', claim_text='Python', evidence_text='使用 SQL')
            await call('ict_plan_strengthening', review=review, job_text='SQL', interview_passed=True)
            scan = await call('verihire_scan_resume', raw_text='技能：Python', required_skills=['Python', 'SQL'])
            draft = await call('verihire_draft_interview', raw_notes='表达清晰。')
            assert draft['expression_logic'] == '表达清晰。'
            args = {'job_title': '工程师', 'review_items': scan['review']['items']}
            for invalid in (False, 'true', 1):
                assert (await session.call_tool('verihire_build_learning_plan', dict(args, interview_passed=invalid))).isError
            plan = await call('verihire_build_learning_plan', **args, interview_passed=True)
            assert [row['horizon'] for row in plan['items']] == ['入职前 14 天', '入职前 30 天']
    anyio.run(run)


def test_config_and_local(client, monkeypatch, tmp_path):
    monkeypatch.setattr(httpx, 'post', lambda *args, **kwargs: pytest.fail('unexpected network'))
    assert client.post('agentarts/test').json()['latency_ms'] is None
    assert not cloud.enhance_with_agentarts('test', {}, {})[1]['cloud_used']
    assert client.post('agentarts/config', json={'endpoint': 'file:///tmp'}).status_code == 422
    config = {'endpoint': 'https://example.invalid', 'api_key': 'sk-secret1234'}
    result = client.post('agentarts/config', json=config)
    assert config['api_key'] not in result.text
    assert (tmp_path / 'config.json').stat().st_mode & 0o777 == 0o600
    config.update(api_key='', app_id='new', endpoint='http://localhost:9000')
    assert client.post('agentarts/config', json=config).json()['configured']
    status = client.get('agentarts/status').json()
    assert status['api_key_masked'] == 'sk-****1234' and status['app_id'] == 'new'
    assert len(status['mcp_tools']) == 5
    assert not client.post('agentarts/config', json=dict(config, clear_api_key=True)).json()['configured']


def test_cloud_routes(client, monkeypatch):
    monkeypatch.setenv('AGENTARTS_ENDPOINT', 'https://example.invalid')
    monkeypatch.setenv('AGENTARTS_API_KEY', 'test-secret')
    seen = []

    def post(url, *, headers, json, timeout):
        assert headers['Authorization'] == 'Bearer test-secret'
        assert headers['Content-Type'] == 'application/json'
        seen.append(UUID(headers['X-Hw-Agentarts-Session-Id']))
        return httpx.Response(200, json={'cloud_summary': '追问项目细节', 'candidate': {}})

    monkeypatch.setattr(httpx, 'post', post)
    assert client.post('agentarts/test').json()['ok']
    scan = client.post('candidates/scan', data={'raw_text': '技能：Python'}).json()
    assert scan['engine_meta']['cloud_used'] and scan['cloud_summary'] == '追问项目细节'
    draft = client.post(f"candidates/{scan['candidate']['id']}/interview/draft", json={'raw_notes': '表达清晰'}).json()
    assert draft['engine_meta']['provider'] == 'huawei_agentarts' and draft['expression_logic'] == '表达清晰'
    assert len(set(seen)) == 3


@pytest.mark.parametrize('response,reason', [('自动淘汰', '拦截'), ('排名第一', '拦截'), ('评分', '拦截'), (503, '503'), (None, '超时')])
def test_fallback(client, monkeypatch, response, reason):
    cloud.save_agentarts_config('https://example.invalid', api_key='test-secret')

    def post(*args, **kwargs):
        if response is None:
            raise httpx.ReadTimeout('timeout')
        return httpx.Response(503 if response == 503 else 200, json={'cloud_summary': response})

    monkeypatch.setattr(httpx, 'post', post)
    original = {'local': True}
    result, meta = cloud.enhance_with_agentarts('scan_resume', {}, original)
    assert result is original and not meta['cloud_used'] and reason in meta['reason']


def test_single_line_resume_separates_claims_from_project_evidence():
    from app.resume_scanner import split_resume_sections
    from app.hiring_workspace import run_fact_review

    claim, evidence = split_resume_sections('技能：自称精通 K8s 和 Python。 项目经历：使用 SQL 查询数据库。')
    result = run_fact_review(required_skills=['K8s', 'Python', 'SQL'], claim_text=claim, evidence_text=evidence)
    statuses = {item['skill']: item['status_code'] for item in result['items']}
    assert statuses == {'K8s': 'claim_only', 'Python': 'claim_only', 'SQL': 'evidenced'}


def test_runtime_events(client, monkeypatch):
    import json
    monkeypatch.setenv('AGENTARTS_ENDPOINT', 'https://gw.huaweicloud-agentarts.com/runtimes/demo/invocations')
    monkeypatch.setenv('AGENTARTS_API_KEY', 'mock-secret')
    event = {'event': 'workflow_finished', 'data': {'status': {'desc': 'success'},
             'outputs': {'responseContent': '{"cloud_summary":"核实测试范围","cloud_follow_ups":["如何验证？"]}'}}}

    def post(url, **kwargs):
        assert kwargs['json']['inputs']['task_type'] == 'scan_resume'
        assert 'Python' in kwargs['json']['query']
        return httpx.Response(200, headers={'content-type': 'text/event-stream'},
                              text='data: ' + json.dumps(event) + '\n\n')

    monkeypatch.setattr(httpx, 'post', post)
    def run():
        return cloud.enhance_with_agentarts('scan_resume', {'skill': 'Python'}, {})

    assert run()[0]['cloud_follow_ups'] == ['如何验证？']
    event['data']['outputs']['responseContent'] = '{"cloud_summary":"建议淘汰"}'
    assert not run()[1]['cloud_used']
    event.update(event='error', data={'message': 'ModelArts.81002'})
    assert '81002' in run()[1]['reason']
    event.update(event='error', data={'code': 100025, 'message': 'ModelArts.81004'})
    assert '模型服务未开通' in run()[1]['reason']
