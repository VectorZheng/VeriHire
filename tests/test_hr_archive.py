"""Comprehensive tests for VeriHire structured HR archive, 985/211 inference, SSRF-safe doc fetch, Excel/CSV import, analytics, and Excel export."""
from __future__ import annotations

import io
import json
import socket
import sqlite3
import zipfile

import httpx
from openpyxl import Workbook, load_workbook
import pytest

from app.deliberation import FORBIDDEN_DECISION_KEYS, FORBIDDEN_DECISION_TERMS, assert_no_automation_signals
from app.demo import app
from app.hr_archive import (
    UNIVERSITIES_211,
    UNIVERSITIES_985,
    extract_profile_from_text,
    fetch_online_doc_text,
    infer_school_tier,
    parse_excel_or_csv_roster,
)
from app.hiring_workspace import get_candidate, get_job, init_db, render_candidate_markdown


@pytest.fixture
def anyio_backend():
    return 'asyncio'


@pytest.fixture
async def archive_client(tmp_path, monkeypatch):
    monkeypatch.setenv('HIRING_DB_PATH', str(tmp_path / 'hr_archive_test.db'))
    monkeypatch.setenv('AGENTARTS_CONFIG_PATH', str(tmp_path / 'agentarts_test.json'))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
        yield client


def _assert_clean_compliance(payload: object) -> None:
    assert_no_automation_signals(payload)
    serialized = json.dumps(payload, ensure_ascii=False)
    for term in ('评分', '排名', *FORBIDDEN_DECISION_TERMS):
        assert term not in serialized
    for key in FORBIDDEN_DECISION_KEYS:
        assert f'"{key}"' not in serialized.lower()


def test_985_211_and_school_tier_inference():
    assert len(UNIVERSITIES_985) == 39
    assert '暨南大学' in UNIVERSITIES_211
    assert infer_school_tier('华南理工大学', '中山大学') == '985'
    assert infer_school_tier('深圳大学', '电子科技大学') == '985'
    assert infer_school_tier('西安电子科技大学', '') == '211'
    assert infer_school_tier('杭州电子科技大学', '') == '普通本科'
    assert infer_school_tier('暨南大学', '') == '211'
    assert infer_school_tier('National University of Singapore', '') == '海外院校'
    assert infer_school_tier('香港大学', '') == '海外院校'
    assert infer_school_tier('广东工业大学', '') == '普通本科'
    assert infer_school_tier('', '') == ''


def test_extract_profile_from_text_handles_degrees_schools_and_schedule():
    resume_text = (
        '姓名：张若昀\n'
        '第一学历：本科 华南理工大学 计算机科学与技术 2022届\n'
        '第二学历：硕士 中山大学 软件工程 2025届\n'
        '实习经历：2024年暑期在某大厂实习，负责后端接口开发。\n'
        '当前进度：二面\n'
        '面试时间：2026年12月18日 15:30\n'
    )
    prof = extract_profile_from_text(resume_text, source_channel='PDF')
    assert prof['first_degree'] == '本科'
    assert prof['first_school'] == '华南理工大学'
    assert prof['second_degree'] == '硕士'
    assert prof['second_school'] == '中山大学'
    assert prof['highest_degree'] == '硕士'
    assert prof['school_tier'] == '985'
    assert prof['grad_year'] == '2025'
    assert prof['interview_round'] == '二面'
    assert prof['interview_time'] == '2026-12-18 15:30'
    assert prof['source_channel'] == 'PDF'

    # "实习经历" in resume body must NOT falsely set interview_round to "实习"
    plain_resume = (
        '2021.09 - 2025.06 暨南大学 数据科学与大数据技术 本科\n'
        '实习经历：使用 Python 和 SQL 完成留存分析。\n'
    )
    prof2 = extract_profile_from_text(plain_resume)
    assert prof2['first_school'] == '暨南大学'
    assert prof2['school_tier'] == '211'
    assert prof2['highest_degree'] == '本科'
    assert prof2['grad_year'] == '2025'
    assert prof2['interview_round'] == '简历初筛'


def test_legacy_db_migrates_profile_json_and_seeds_defaults(tmp_path, monkeypatch):
    db_file = tmp_path / 'legacy_profile.db'
    monkeypatch.setenv('HIRING_DB_PATH', str(db_file))
    init_db()

    c1 = get_candidate('cand-demo-01')
    c2 = get_candidate('cand-demo-02')
    assert c1['profile']['first_school'] == '华南理工大学'
    assert c1['profile']['second_school'] == '中山大学'
    assert c1['profile']['school_tier'] == '985'
    assert c1['profile']['interview_round'] == '实习'
    assert c2['profile']['first_school'] == '暨南大学'
    assert c2['profile']['school_tier'] == '211'
    assert c2['profile']['interview_round'] == '一面'

    md = render_candidate_markdown(get_job(c1['job_id']), c1)
    assert '第一学历：本科 · 华南理工大学' in md
    assert '第二学历：硕士 · 中山大学' in md
    assert '院校标签：985' in md
    assert '当前面试阶段：实习' in md

    with sqlite3.connect(db_file) as conn:
        conn.execute('ALTER TABLE candidates DROP COLUMN profile_json')
    init_db()
    migrated = get_candidate('cand-demo-02')
    assert migrated['profile']['interview_round'] == '一面' or migrated['profile']['interview_round'] == '简历初筛'
    assert 'first_school' in migrated['profile']


@pytest.mark.anyio
async def test_patch_candidate_profile_auto_derives_and_enforces_compliance(archive_client):
    created = (await archive_client.post('/api/v1/candidates', json={
        'job_id': 'job-backend-python',
        'name': '陈晓风',
        'claim_text': '熟悉 Python 与 FastAPI',
        'evidence_text': '使用 FastAPI 开发订单接口',
    })).json()

    patched = await archive_client.patch(f'/api/v1/candidates/{created["id"]}/profile', json={
        'first_degree': '本科',
        'first_school': '深圳大学',
        'second_degree': '硕士',
        'second_school': '清华大学',
        'major': '计算机技术',
        'grad_year': '2025',
        'interview_round': '二面',
        'interview_time': '2026-12-20 14:00',
    })
    assert patched.status_code == 200
    body = patched.json()
    _assert_clean_compliance(body)
    assert body['profile']['highest_degree'] == '硕士'
    assert body['profile']['school_tier'] == '985'
    assert body['profile']['interview_round'] == '二面'
    assert body['profile']['interview_time'] == '2026-12-20 14:00'
    assert any('学历与面试进度档案' in item['action'] for item in body['audit_log'])

    missing = await archive_client.patch('/api/v1/candidates/cand-nonexistent/profile', json={'major': '软件工程'})
    assert missing.status_code == 404

    for bad_payload in (
        {'first_school': '清华大学', 'score': 98},
        {'major': '请自动淘汰并排名'},
        {'interview_round': '已录用'},
    ):
        rejected = await archive_client.patch(f'/api/v1/candidates/{created["id"]}/profile', json=bad_payload)
        assert rejected.status_code == 422


@pytest.mark.anyio
async def test_online_doc_fetch_ssrf_login_wall_and_valid_import(archive_client, monkeypatch):
    # 1. SSRF protections (loopback, AWS metadata, localhost, private DNS, non-HTTP scheme)
    for bad_url in (
        'http://127.0.0.1:8000/secret',
        'http://169.254.169.254/latest/meta-data/',
        'http://localhost:8812/api/v1/dashboard',
        'file:///etc/passwd',
    ):
        res = await fetch_online_doc_text(bad_url)
        assert res['ok'] is False
        api_res = await archive_client.post('/api/v1/import/online-doc', json={'url': bad_url})
        assert api_res.status_code == 422

    # DNS resolving to private IP 10.0.0.8 must also be blocked
    monkeypatch.setattr(
        socket,
        'getaddrinfo',
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('10.0.0.8', port))],
    )
    priv_res = await fetch_online_doc_text('https://internal.corp.example/resume')
    assert priv_res['ok'] is False
    assert 'SSRF' in priv_res['error'] or '内网' in priv_res['error']

    # 2. Mock public DNS + httpx.AsyncClient for login wall and normal document
    monkeypatch.setattr(
        socket,
        'getaddrinfo',
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', port))],
    )

    class _FakeResponse:
        def __init__(self, status_code: int, text: str, url: str):
            self.status_code = status_code
            self.text = text
            self.url = url
            self.headers = {'content-type': 'text/html; charset=utf-8'}

    class _FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url, **kwargs):
            if 'login-wall' in url:
                return _FakeResponse(
                    200,
                    '<html><head><title>飞书登录 - 验证身份</title></head><body><div>请登录后查看文档</div></body></html>',
                    url,
                )
            return _FakeResponse(
                200,
                (
                    '<html><head><title>林思羽的在线简历</title><script>alert(1)</script></head>'
                    '<body><h1>姓名：林思羽</h1>'
                    '<p>第一学历：本科 浙江大学 信息工程 2024届</p>'
                    '<p>自我评价：熟练掌握 Python 与 FastAPI。</p>'
                    '<p>项目经历：使用 Python 与 FastAPI 实现订单微服务并编写单元测试与 Docker 部署。</p>'
                    '</body></html>'
                ),
                url,
            )

    monkeypatch.setattr(httpx, 'AsyncClient', _FakeAsyncClient)

    login_res = await archive_client.post('/api/v1/import/online-doc', json={'url': 'https://docs.example.com/login-wall'})
    assert login_res.status_code == 422
    assert '登录权限' in login_res.json()['detail']

    ok_res = await archive_client.post('/api/v1/import/online-doc', json={'url': 'https://docs.example.com/public-resume'})
    assert ok_res.status_code == 200
    data = ok_res.json()
    _assert_clean_compliance(data)
    assert data['candidate']['name'] == '林思羽'
    assert data['candidate']['profile']['first_school'] == '浙江大学'
    assert data['candidate']['profile']['school_tier'] == '985'
    assert data['candidate']['profile']['source_channel'] == '在线文档'
    assert data['candidate']['profile']['doc_url'] == 'https://docs.example.com/public-resume'
    assert data['doc']['title'] == '林思羽的在线简历'

    # Also test enhanced /api/v1/candidates/scan with doc_url
    scan_doc = await archive_client.post(
        '/api/v1/candidates/scan',
        data={'doc_url': 'https://docs.example.com/public-resume', 'name': '林思羽扫码版'},
    )
    assert scan_doc.status_code == 200
    assert scan_doc.json()['candidate']['profile']['school_tier'] == '985'
    assert scan_doc.json()['candidate']['profile']['source_channel'] == '在线文档'


@pytest.mark.anyio
async def test_import_interview_notes_backfills_t2_round_and_time(archive_client):
    cand = (await archive_client.post('/api/v1/candidates', json={
        'job_id': 'job-data-analyst',
        'name': '黄子涵',
        'claim_text': '熟悉 SQL 与 Python 数据分析',
        'evidence_text': '使用 SQL 构建留存报表',
    })).json()

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>面试官：赵敏（数据总监）</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>面试轮次：二面</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>面试时间：2026-12-16 16:00</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>表达逻辑清晰，项目思路完整，SQL 与 Python 框架实操熟练，底层数据口径基础扎实，A/B 实验设计经历较少建议后续补强。</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as zf:
        zf.writestr('word/document.xml', doc_xml.encode('utf-8'))

    res = await archive_client.post(
        f'/api/v1/candidates/{cand["id"]}/interview/import',
        files={'file': ('interview_notes.docx', buf.getvalue(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    _assert_clean_compliance(body)
    updated = body['candidate']
    assert body['extracted']['interviewer'] == '赵敏（数据总监）'
    assert body['extracted']['interview_round'] == '二面'
    assert body['extracted']['interview_time'] == '2026-12-16 16:00'
    assert updated['profile']['interview_round'] == '二面'
    assert updated['profile']['interview_time'] == '2026-12-16 16:00'
    assert updated['interview']['interviewer'] == '赵敏（数据总监）'
    assert 'A/B' in updated['interview']['risk_or_gap_notes']


@pytest.mark.anyio
async def test_batch_excel_import_analytics_and_dual_sheet_export(archive_client):
    # Build an Excel roster with 12 mixed students + 1 blank-name row
    wb = Workbook()
    ws = wb.active
    ws.append([
        '姓名', '应聘岗位', '第一学历', '第一学历院校', '第二学历', '第二学历院校',
        '专业', '毕业年份', '当前进度', '面试时间', '技能自述', '项目经历', '面试官', '面试评价',
    ])
    sample_rows = [
        ['学生01', '数据分析师（商业增长）', '本科', '中山大学', '', '', '统计学', 2025, '简历初筛', '', '熟悉SQL', '用SQL完成留存看板', '', ''],
        ['学生02', '数据分析师（商业增长）', '本科', '华南理工大学', '硕士', '清华大学', '数据科学', 2025, '一面', '2026-12-15 10:00', '熟悉Python', '用Python编写报表校验', '王敏', '表达清晰，项目思路扎实'],
        ['学生03', 'Python 后端研发工程师', '本科', '暨南大学', '', '', '软件工程', 2026, '二面', '2026-12-16 14:00', '熟悉FastAPI', '使用FastAPI开发接口', '李工', '框架实操稳定，基础较好'],
        ['学生04', 'Python 后端研发工程师', '本科', '西安电子科技大学', '硕士', '复旦大学', '计算机', 2025, '终面', '2026-12-17 15:00', '熟悉Docker', 'Docker部署服务', '', ''],
        ['学生05', 'AI 应用与工作流工程师', '本科', '北京邮电大学', '博士', '北京大学', '人工智能', 2026, '实习', '2026-12-01 09:30', '熟悉MCP', '构建MCP工具链', '', ''],
        ['学生06', 'Python 后端研发工程师', '本科', '广东工业大学', '', '', '网络工程', 2025, '一面', '', '熟悉Python', '编写自动化测试脚本', '', ''],
        ['学生07', 'AI 应用与工作流工程师', '本科', 'University of Manchester', '硕士', 'Imperial College London', 'AI', 2025, '二面', '', '熟悉Prompt 设计', '搭建工作流评估测试', '', ''],
        ['学生08', '数据分析师（商业增长）', '专科', '深圳职业技术学院', '', '', '大数据技术', 2025, '简历初筛', '', '了解SQL', '完成课程SQL实践', '', ''],
        ['学生09', 'Python 后端研发工程师', '本科', '苏州大学', '', '', '信息安全', 2026, '一面', '', '熟悉SQL', '编写SQL查询', '', ''],
        ['学生10', '数据分析师（商业增长）', '本科', '哈尔滨工业大学', '', '', '数学', 2025, '实习', '', '熟悉Python', 'Python自动化清洗', '', ''],
        ['学生11', 'AI 应用与工作流工程师', '本科', '华中科技大学', '硕士', '浙江大学', '自动化', 2025, '终面', '', '熟悉Git', '使用Git协同开发', '', ''],
        ['学生12', 'Python 后端研发工程师', '本科', '杭州电子科技大学', '', '', '电子信息', 2025, '简历初筛', '', '熟悉Python', '开发脚本工具', '', ''],
        ['', 'Python 后端研发工程师', '本科', '清华大学', '', '', '计算机', 2025, '一面', '', '空姓名应跳过', '', '', ''],
    ]
    for row in sample_rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)

    import_res = await archive_client.post(
        '/api/v1/import/excel',
        files={'file': ('students_roster.xlsx', buf.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')},
    )
    assert import_res.status_code == 200, import_res.text
    imp = import_res.json()
    _assert_clean_compliance(imp)
    assert imp['imported_count'] == 12
    assert imp['skipped_count'] == 1

    # Verify T2 interview was auto-drafted for rows with interview_notes
    by_name = {c['name']: c for c in imp['candidates']}
    assert by_name['学生02']['interview']['interviewer'] == '王敏'
    assert by_name['学生04']['profile']['school_tier'] == '985'
    assert by_name['学生03']['profile']['school_tier'] == '211'
    assert by_name['学生07']['profile']['school_tier'] == '海外院校'
    assert by_name['学生12']['profile']['school_tier'] == '普通本科'

    # Mark 学生05 as passed via human decision to verify funnel "已通过面试"
    dec_res = await archive_client.post(f'/api/v1/candidates/{by_name["学生05"]["id"]}/decision', json={
        'decision': 'passed',
        'reason': 'MCP 与科研实证扎实，符合工程实践要求。',
        'actor': 'HR总监',
    })
    assert dec_res.status_code == 200

    # Seeded: cand-demo-01 (硕士, 985, 实习, passed), cand-demo-02 (本科, 211, 一面, pending)
    # Total = 2 + 12 = 14 candidates
    analytics_res = await archive_client.get('/api/v1/analytics')
    assert analytics_res.status_code == 200
    analytics = analytics_res.json()
    _assert_clean_compliance(analytics)
    assert analytics['total_candidates'] == 14
    assert analytics['compliance_notice'] == '仅作客观生源结构与招聘进度盘点，不参与候选人排序或自动化决策。'

    # Education counts:
    # Seeded: 1 master (demo-01), 1 bachelor (demo-02)
    # Imported:
    #   bachelor: 01, 03, 06, 08(专科->other), 09, 10, 12 => 6 bachelors
    #   master: 02, 04, 07, 11 => 4 masters
    #   doctor: 05 => 1 doctor
    #   other: 08 => 1 other
    # Total: 本科=7, 硕士=5, 博士=1, 研究生合计=6, 专科/其他=1 (7+6+1=14)
    edu = analytics['education']
    assert edu['本科'] == {'count': 7, 'pct': 50.0}
    assert edu['硕士'] == {'count': 5, 'pct': 35.7}
    assert edu['博士'] == {'count': 1, 'pct': 7.1}
    assert edu['研究生合计（硕+博）'] == {'count': 6, 'pct': 42.9}
    assert edu['专科/其他'] == {'count': 1, 'pct': 7.1}

    # School tiers:
    # Seeded: 985 (demo-01), 211 (demo-02)
    # Imported:
    #   985: 01, 02, 04, 05, 10, 11 => 6
    #   211: 03, 09 => 2
    #   overseas: 07 => 1
    #   other: 06, 08, 12 => 3
    # Total: 985=7, 211=3, 985/211=10, overseas=1, other=3 (10+1+3=14)
    tiers = analytics['school_tiers']
    assert tiers['985'] == {'count': 7, 'pct': 50.0}
    assert tiers['211（不含985）'] == {'count': 3, 'pct': 21.4}
    assert tiers['985/211 合计'] == {'count': 10, 'pct': 71.4}
    assert tiers['海外院校'] == {'count': 1, 'pct': 7.1}
    assert tiers['其他/未标注'] == {'count': 3, 'pct': 21.4}

    # Funnel:
    # Seeded: 实习=1 (demo-01, passed), 一面=1 (demo-02)
    # Imported: 简历初筛=3 (01,08,12), 一面=3 (02,06,09), 二面=2 (03,07), 终面=2 (04,11), 实习=2 (05 passed, 10)
    # Total: 初筛=3, 一面=4, 二面=2, 终面=2, 实习=3, 已通过面试=2
    funnel = analytics['funnel']
    assert funnel['简历初筛']['count'] == 3
    assert funnel['一面']['count'] == 4
    assert funnel['二面']['count'] == 2
    assert funnel['终面']['count'] == 2
    assert funnel['实习']['count'] == 3
    assert funnel['已通过面试']['count'] == 2

    # Job-filtered analytics
    filtered_analytics = (await archive_client.get('/api/v1/analytics', params={'job_id': 'job-data-analyst'})).json()
    assert filtered_analytics['total_candidates'] == 5  # demo-01 + 学生01, 02, 08, 10

    # Export Excel and validate dual-sheet workbook structure & content
    export_res = await archive_client.get('/api/v1/export/excel')
    assert export_res.status_code == 200
    assert 'attachment; filename="verihire-candidates-archive.xlsx"' in export_res.headers.get('content-disposition', '')

    exported_wb = load_workbook(io.BytesIO(export_res.content))
    assert exported_wb.sheetnames == ['候选人档案总表', '招聘统计汇总']

    s1 = exported_wb['候选人档案总表']
    assert s1.freeze_panes == 'A2'
    assert s1.cell(row=1, column=1).fill.fgColor.rgb.endswith('1F4E78')
    assert s1.cell(row=1, column=1).font.color.rgb.endswith('FFFFFF')
    assert s1.max_row == 15  # 1 header + 14 candidates
    header_row = [s1.cell(row=1, column=c).value for c in range(1, s1.max_column + 1)]
    assert header_row[:10] == ['姓名', '岗位', '第一学历', '第一学历院校', '第二学历', '第二学历院校', '最高学历', '院校标签(985/211)', '当前面试阶段', '面试时间']

    s2 = exported_wb['招聘统计汇总']
    s2_text = '\n'.join(str(cell) for row in s2.iter_rows(values_only=True) for cell in row if cell is not None)
    assert '985/211 合计' in s2_text
    assert '研究生合计（硕+博）' in s2_text
    assert '已通过面试' in s2_text
    assert '仅作客观生源结构与招聘进度盘点，不参与候选人排序或自动化决策。' in s2_text
    for forbidden in FORBIDDEN_DECISION_TERMS:
        assert forbidden not in s2_text

    # Also verify CSV gb18030 parsing
    csv_text = '姓名,应聘岗位,第一学历,第一学历院校,当前进度\n赵六,Python 后端研发工程师,本科,北京航空航天大学,一面\n'
    csv_rows = parse_excel_or_csv_roster('roster.csv', csv_text.encode('gb18030'))
    assert len(csv_rows) == 1
    assert csv_rows[0]['name'] == '赵六'
    assert csv_rows[0]['school_tier'] == '985'
    assert csv_rows[0]['interview_round'] == '一面'
