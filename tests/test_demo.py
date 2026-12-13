import httpx
import pytest

from app.demo import app


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
async def client():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
        yield client


@pytest.mark.anyio
async def test_demo_runs_synthetic_review_and_strengthening_over_mcp(client):
    page = await client.get('/')
    assert page.status_code == 200
    assert 'ICT 技能缺口' in page.text
    response = await client.post('/demo/review/walkthrough')
    assert response.status_code == 200
    review = response.json()
    assert [(i['skill'], i['status'], i['quote']) for i in review['items']] == [
        ('SQL', '有证据', '周报：本周用 SQL 完成取数。'),
        ('Python', '只是自称', '自评：熟悉 SQL 和 Python。'),
    ]
    response = await client.post('/demo/strengthen/walkthrough', json={'interview_passed': True})
    assert response.status_code == 200
    rows = response.json()['items']
    assert [(i['skill'], i['action']) for i in rows] == [('SQL', '先不补'), ('指标口径', '要补'), ('Python', '先核实')]
    assert rows[0]['review_quote'] == review['items'][0]['quote']


@pytest.mark.anyio
async def test_demo_requires_explicit_confirmation_and_accepts_only_fixed_examples(client):
    url = '/demo/strengthen/walkthrough'
    assert (await client.post(url, json={'interview_passed': False})).status_code == 409
    for bad in ({}, {'interview_passed': 'true'}, {'interview_passed': True, 'job_text': 'override'}):
        assert (await client.post(url, json=bad)).status_code == 422
    assert (await client.post('/demo/review/unknown')).status_code == 404
    assert (await client.get('/', headers={'Host': 'foreign.invalid'})).status_code == 400


@pytest.mark.anyio
async def test_supplement_changes_only_python_and_preserves_original(client):
    baseline_url = '/demo/strengthen/walkthrough'
    confirmed = {'interview_passed': True}
    before = (await client.post(baseline_url, json=confirmed)).json()['items']
    response = await client.post(f'{baseline_url}/supplemented', json=confirmed)
    assert response.status_code == 200
    after = response.json()['items']
    assert after[:-1] == before[:-1]
    assert before[-1]['action'] == '先核实'
    assert after[-1] == {
        **before[-1], 'skill': 'Python', 'action': '先不补',
        'review_quote': '项目记录：使用 Python 编写脚本并校验报表数据。',
    }
    assert (await client.post(baseline_url, json=confirmed)).json()['items'] == before


@pytest.mark.anyio
async def test_supplement_requires_confirmation_and_is_specific_to_walkthrough(client):
    url = '/demo/strengthen/walkthrough/supplemented'
    assert (await client.post(url, json={'interview_passed': False})).status_code == 409
    assert (await client.post(url, json={'interview_passed': 'true'})).status_code == 422
    assert (await client.post(url, json={'interview_passed': True, 'evidence_text': 'override'})).status_code == 422
    assert (await client.post('/demo/strengthen/evidenced/supplemented', json={'interview_passed': True})).status_code == 404
    samples = (await client.get('/demo/samples')).json()
    assert [s['id'] for s in samples if s.get('supplement_available')] == ['walkthrough']
