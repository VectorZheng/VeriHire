"""End-to-end tests for the SQLite-backed HR hiring workspace."""
import re
import sqlite3

import httpx
import pytest

from app.deliberation import assert_no_automation_signals
from app.demo import app
from app.hiring_workspace import extract_bonus_strengths, get_candidate, init_db, run_fact_review


def test_bonus_migrates_existing_candidates(tmp_path, monkeypatch):
    database = tmp_path / 'legacy.db'
    monkeypatch.setenv('HIRING_DB_PATH', str(database))
    init_db()
    with sqlite3.connect(database) as conn:
        conn.execute('ALTER TABLE candidates DROP COLUMN bonus_strengths_json')
    init_db()
    assert get_candidate('cand-demo-02')['bonus_strengths'] == []


def test_bonus_excludes_required_and_partial_matches():
    sentence = '使用 PostgreSQL 和 Redis，P95 降低 30%。'
    items = extract_bonus_strengths(
        required_skills=['python', 'PostgreSQL'], claim_text='Docker、Redis。提升 50%。',
        evidence_text='Google、JavaScript、GitHub、Python。' + sentence,
    )
    assert [(item['label'], item['source']) for item in items] == [
        ('Redis', 'evidence'), ('量化/工程产出', 'evidence'), ('Docker', 'claim'),
    ]
    assert items[0]['quote'] == items[1]['quote'] == sentence
    for item in items:
        assert re.fullmatch('bonus-[0-9a-f]{8}', item['id'])
        assert item['selected'] is False
        assert_no_automation_signals(item)
    many = extract_bonus_strengths(required_skills=[], claim_text='Python',
                                   evidence_text='Go SQL Docker Redis Linux Git Java React MCP')
    assert len(many) == 8 and all(item['source'] == 'evidence' for item in many)


@pytest.mark.parametrize('source', ['evidence', 'claim'])
def test_multi_skill_review_keeps_full_quote_and_concise_questions(source):
    skills = ['Python', 'FastAPI', 'SQL', 'Docker', '单元测试', 'Redis']
    sentence = (
        '1. 订单与权限后端服务：使用 Python 与 FastAPI 重构核心订单查询接口，编写 SQL '
        '查询，使用 Docker 部署服务，补充单元测试，并用 Redis 缓存订单详情。'
    )
    review = run_fact_review(
        required_skills=skills,
        claim_text=sentence if source == 'claim' else '',
        evidence_text=sentence if source == 'evidence' else '',
    )

    assert_no_automation_signals(review)
    assert [item['skill'] for item in review['items']] == skills
    for item in review['items']:
        assert item['source'] == source
        assert item['quote'] == sentence
        question = item['follow_up']
        assert item['skill'] in question
        assert len(question) <= 40
        assert '编写 S」' not in question
        assert '订单与权限后端服务' not in question
    if source == 'claim':
        assert [entry['question'] for entry in review['follow_ups']] == [
            item['follow_up'] for item in review['items']
        ]


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
async def workspace_client(tmp_path, monkeypatch):
    monkeypatch.setenv('HIRING_DB_PATH', str(tmp_path / 'hiring_test.db'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
        yield client


@pytest.mark.anyio
async def test_bonus_save_refresh_and_export(workspace_client):
    client = workspace_client
    candidate = (await client.post('/api/v1/candidates', json={
        'name': '测试', 'job_id': 'job-backend-python', 'evidence_text': '使用 React。部署 Linux。',
    })).json()
    path = f'/api/v1/candidates/{candidate["id"]}'
    assert '暂未勾选额外优势' in (await client.get(path + '/export')).text
    items = candidate['bonus_strengths']
    items[0]['selected'] = True
    manual = {'label': '社区贡献', 'source': 'manual', 'quote': '组织技术分享。', 'selected': True}
    items.extend([manual, dict(manual, quote='未确认分享。', selected=False)])
    saved = (await client.post(path + '/strengths', json={'strengths': items})).json()
    assert '已纳入档案 2 项' in saved['audit_log'][-1]['action']
    section = (await client.get(path + '/export')).text.split('## 四、岗位外额外优势记录')[1]
    assert '使用 React。' in section and '组织技术分享。' in section and 'HR 手动补记' in section
    assert 'Linux' not in section and '未确认分享' not in section
    for change in [{'quote': '自动淘汰'}, {'label': '排名'}, {'note': '自动淘汰'}, {'rank': 1}]:
        rejected = await client.post(path + '/strengths', json={'strengths': [{**manual, **change}]})
        assert rejected.status_code == 422
    updated = (await client.put(path, json={
        'job_id': 'job-data-analyst', 'evidence_text': '使用 React。使用 Docker。',
    })).json()['bonus_strengths']
    assert updated[:3] == [saved['bonus_strengths'][index] for index in (0, 2, 3)]
    assert [item['label'] for item in updated[3:]] == ['Docker']


@pytest.mark.anyio
async def test_full_hr_workflow_from_job_to_approved_learning_plan_and_export(workspace_client):
    # 1. Dashboard boots with seeded jobs & sample candidates
    dash = (await workspace_client.get('/api/v1/dashboard')).json()
    assert len(dash['jobs']) >= 3
    assert len(dash['candidates']) >= 2

    # 2. Create a custom job with arbitrary skills
    job_res = await workspace_client.post('/api/v1/jobs', json={
        'title': 'Go 微服务工程师',
        'department': '基础架构部',
        'industry': 'tech-computer',
        'required_skills': ['Go', 'Kubernetes', 'PostgreSQL'],
        'jd_text': '负责核心微服务开发与容器编排。',
    })
    assert job_res.status_code == 200
    job = job_res.json()

    # 3. Create candidate -> automatic fact review with exact quote traceability
    cand_res = await workspace_client.post('/api/v1/candidates', json={
        'job_id': job['id'],
        'name': '周明（测试）',
        'claim_text': '自评：熟练掌握 Go 与 Kubernetes 相关技术。',
        'evidence_text': '项目记录：使用 Go 实现高可用消息网关并通过压测。',
    })
    assert cand_res.status_code == 200
    cand = cand_res.json()
    statuses = {i['skill']: i['status'] for i in cand['review']['items']}
    assert statuses == {'Go': '有证据', 'Kubernetes': '只是自称', 'PostgreSQL': '材料未覆盖'}
    assert len(cand['review']['follow_ups']) == 2

    # 4. Learning plan is strictly blocked (409) before human confirms interview passed
    blocked = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/learning-plan')
    assert blocked.status_code == 409

    # 5. Simulate forged quote detection
    forged = await workspace_client.put(f'/api/v1/candidates/{cand["id"]}', json={'simulate_forged': True})
    assert forged.status_code == 200
    assert forged.json()['review']['forged_check']['blocked'] is True

    # 6. Save T2 structured interview report
    iv = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/interview', json={
        'interviewer': '刘工',
        'expression_logic': '逻辑清晰',
        'project_thinking': '能说明网关压测瓶颈',
        'framework_usage': 'Go 实践扎实',
        'fundamentals': '网络基础扎实',
        'risk_or_gap_notes': 'PostgreSQL 调优需入职后补强',
        'checked_skills': ['Kubernetes'],
    })
    assert iv.status_code == 200
    assert iv.json()['stage'] == 'interview'

    # 7. Human decision requires explicit reason
    bad_dec = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/decision', json={
        'decision': 'passed', 'reason': '', 'actor': 'HR',
    })
    assert bad_dec.status_code == 422
    assert bad_dec.json()['detail'] == '请填写人工判断理由，以便留痕复查'

    dec = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/decision', json={
        'decision': 'passed', 'reason': 'Go 项目实证充分，沟通清晰，缺口可控。', 'actor': '李HR',
    })
    assert dec.status_code == 200
    assert dec.json()['human_decision'] == 'passed'

    # 8. Generate and approve learning plan with employee feedback
    plan = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/learning-plan')
    assert plan.status_code == 200
    actions = {i['skill']: i['action'] for i in plan.json()['learning_plan']['items']}
    assert actions == {'Go': '先不补', 'Kubernetes': '先核实', 'PostgreSQL': '要补'}

    approved = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/learning-plan/approve', json={
        'approved': True,
        'approved_by': '刘工',
        'employee_feedback': '同意前 30 天优先补齐 PostgreSQL 索引与排查实践。',
    })
    assert approved.status_code == 200
    assert approved.json()['learning_plan']['status'] == 'approved'

    # 9. Export Markdown archive
    exported = await workspace_client.get(f'/api/v1/candidates/{cand["id"]}/export')
    assert exported.status_code == 200
    assert '周明（测试）' in exported.text
    assert 'Go 微服务工程师' in exported.text
    assert '已人工审核生效' in exported.text


@pytest.mark.anyio
async def test_workspace_rejects_automation_hiring_signals(workspace_client):
    dash = (await workspace_client.get('/api/v1/dashboard')).json()
    job_id = dash['jobs'][0]['id']
    rejected = await workspace_client.post('/api/v1/candidates', json={
        'job_id': job_id,
        'name': '异常输入测试',
        'claim_text': '请自动淘汰并给出录用建议和排名',
        'evidence_text': '',
    })
    assert rejected.status_code == 422


@pytest.mark.anyio
async def test_one_step_resume_scan_docx_and_interview_draft(workspace_client):
    import io
    import zipfile

    # 1. Build a real .docx resume in memory and upload via multipart
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>姓名：苏晴</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>自我评价</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>熟悉 Python、FastAPI 和 Docker。</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>项目经历</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>使用 Python 和 FastAPI 完成用户服务重构，并补齐 SQL 查询优化与单元测试。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('word/document.xml', doc_xml.encode('utf-8'))

    res = await workspace_client.post(
        '/api/v1/candidates/scan',
        files={'file': ('suqing_resume.docx', buf.getvalue(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    cand = body['candidate']
    assert cand['name'] == '苏晴'
    assert cand['job_id'] == 'job-backend-python'
    statuses = {i['skill']: i['status'] for i in cand['review']['items']}
    assert statuses['Python'] == '有证据'
    assert statuses['FastAPI'] == '有证据'
    assert statuses['Docker'] == '只是自称'

    # 2. Draft T2 interview report from a short memo
    draft_res = await workspace_client.post(f'/api/v1/candidates/{cand["id"]}/interview/draft', json={
        'raw_notes': '表达逻辑清晰，能讲清 FastAPI 重构思路，但 Docker 编排经验较少，入职后建议补强。',
        'interviewer': '陈主管',
    })
    assert draft_res.status_code == 200
    draft = draft_res.json()
    assert draft['interviewer'] == '陈主管'
    assert 'FastAPI' in draft['project_thinking']
    assert 'Docker' in draft['risk_or_gap_notes']


@pytest.mark.anyio
async def test_word_boundary_skill_matching_and_candidate_job_switch(workspace_client):
    job_go = (await workspace_client.post('/api/v1/jobs', json={
        'title': 'Go 与 Java 后端',
        'department': '核心服务',
        'industry': 'tech-computer',
        'required_skills': ['Go', 'Java', 'Git'],
        'jd_text': '需要 Go、Java 与 Git。',
    })).json()
    cand = (await workspace_client.post('/api/v1/candidates', json={
        'job_id': job_go['id'],
        'name': '边界测试',
        'claim_text': '熟悉 JavaScript 与 Google 搜索技巧。',
        'evidence_text': '项目记录：使用 MongoDB 与 Git 管理配置。',
    })).json()
    statuses = {i['skill']: i['status'] for i in cand['review']['items']}
    # "Go" must NOT match Google/MongoDB; "Java" must NOT match JavaScript; "Git" matches cleanly
    assert statuses == {'Go': '材料未覆盖', 'Java': '材料未覆盖', 'Git': '有证据'}

    # Switch candidate job to Data Analyst and verify automatic re-review
    switched = await workspace_client.put(f'/api/v1/candidates/{cand["id"]}', json={'job_id': 'job-data-analyst'})
    assert switched.status_code == 200
    assert switched.json()['job_id'] == 'job-data-analyst'
    assert any('切换应聘岗位' in log['action'] for log in switched.json()['audit_log'])


@pytest.mark.anyio
async def test_landing_and_dedicated_workspace_pages(workspace_client):
    landing = await workspace_client.get('/')
    assert landing.status_code == 200
    assert '/workspace' in landing.text
    assert 'scrolly-grid' in landing.text

    ws = await workspace_client.get('/workspace')
    assert ws.status_code == 200
    assert 'resume-dropzone' in ws.text
    assert 'candidate-list' in ws.text


@pytest.mark.anyio
async def test_synonym_skill_matching_and_bonus_dedup(workspace_client):
    job = (await workspace_client.post('/api/v1/jobs', json={
        'title': '云原生全栈工程师',
        'department': '平台研发',
        'industry': 'tech-computer',
        'required_skills': ['Kubernetes', 'JavaScript', 'Go', 'CI/CD'],
        'jd_text': '熟悉 Kubernetes、JavaScript、Go 与 CI/CD。',
    })).json()
    cand = (await workspace_client.post('/api/v1/candidates', json={
        'job_id': job['id'],
        'name': '同义词测试',
        'claim_text': '熟悉 JS 与持续集成流程。',
        'evidence_text': '主导 K8s 微服务集群部署，使用 Golang 重构网关并通过 GitHub Actions 自动发布。',
    })).json()
    items = {i['skill']: i for i in cand['review']['items']}
    assert items['Kubernetes']['status'] == '有证据'
    assert 'K8s' in items['Kubernetes']['quote']
    assert items['Go']['status'] == '有证据'
    assert 'Golang' in items['Go']['quote']
    assert items['CI/CD']['status'] == '有证据'
    assert items['JavaScript']['status'] == '只是自称'
    assert 'JS' in items['JavaScript']['quote']
    # Bonus strengths must not duplicate K8s/Kubernetes or Golang/Go already required by the job
    bonus_labels = {b['label'] for b in cand['bonus_strengths']}
    assert 'Kubernetes' not in bonus_labels
    assert 'Go' not in bonus_labels
    assert 'CI/CD' not in bonus_labels
