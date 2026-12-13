import pytest
from fastapi.testclient import TestClient

from app.deliberation import (
    assert_no_automation_signals, deliberate_review, deliberate_strengthening,
)
from app.demo import SAMPLES, app as demo_app, sample
from app.learning_plan import build_learning_plan_draft
from app.main import app
from app.skill_gap import Strengthening


DATA = sample('walkthrough')
REVIEW_INPUT = {key: DATA[key] for key in ('claim_text', 'evidence_text')}
CONFIRMED = {'interview_passed': True}


def test_three_identical_runs_and_roles():
    outputs = []
    for _ in range(3):
        review = deliberate_review(**REVIEW_INPUT)
        strengthening = deliberate_strengthening(review.review, DATA['job_text'], **CONFIRMED)
        plan = build_learning_plan_draft(strengthening.strengthening, **CONFIRMED)
        outputs.append(tuple(item.model_dump_json().encode() for item in (review, strengthening, plan)))
    assert outputs[0] == outputs[1] == outputs[2]
    assert {item.role for item in review.proposals} == {'简历阅读员', '证据审查员'}
    assert all(item.accepted and item.role == '要求拆解员' and '要求复核员' in item.reason
               for item in strengthening.proposals)
    assert not review.rejected_proposals
    assert not strengthening.rejected_proposals


def test_forged_and_empty_quotes_cannot_change_sealed_results():
    baseline = deliberate_review(**REVIEW_INPUT)
    review = deliberate_review(**REVIEW_INPUT, extra_proposals=[
        {'role': '证据审查员', 'source': 'evidence', 'skill': 'Python', 'quote': quote}
        for quote in ('伪造的项目证明', '')
    ])
    assert review.review == baseline.review
    assert len(review.rejected_proposals) == 2
    assert all(not item.accepted and '原句' in item.reason for item in review.rejected_proposals)
    sealed = deliberate_strengthening(review.review, DATA['job_text'], **CONFIRMED)
    forged = deliberate_strengthening(
        review.review, DATA['job_text'], **CONFIRMED, extra_job_proposals=[
            {'role': '要求拆解员', 'source': 'job', 'skill': 'Python', 'quote': '伪造的岗位要求'},
        ],
    )
    assert forged.strengthening == sealed.strengthening
    assert len(forged.rejected_proposals) == 1
    assert not forged.rejected_proposals[0].accepted
    assert '要求复核员' in forged.rejected_proposals[0].reason


@pytest.mark.parametrize('payload', [{'a': [{'score': 1}]}, {'a': ['建议通过']}])
def test_guard_rejects_nested_signals(payload):
    with pytest.raises(ValueError):
        assert_no_automation_signals(payload)


@pytest.mark.parametrize('invalid', [False, 'true', 1])
def test_direct_functions_require_exact_true(invalid):
    review = deliberate_review(**REVIEW_INPUT).review
    sealed = deliberate_strengthening(review, DATA['job_text'], **CONFIRMED).strengthening
    with pytest.raises(ValueError):
        deliberate_strengthening(review, DATA['job_text'], interview_passed=invalid)
    with pytest.raises(ValueError):
        build_learning_plan_draft(sealed, interview_passed=invalid)


def test_http_routes_and_plan_mapping():
    client = TestClient(app)
    review = client.post('/deliberate/review', json=REVIEW_INPUT)
    assert review.status_code == 200
    assert review.json()['stage'] == 'pre_interview_review'
    strengthening_input = {'review': review.json()['review'], 'job_text': DATA['job_text']}
    strengthening = client.post('/deliberate/strengthen', json=strengthening_input | CONFIRMED)
    assert strengthening.status_code == 200
    assert strengthening.json()['stage'] == 'post_interview_strengthening'
    plan_input = strengthening_input
    supplied = {'strengthening': strengthening.json()['strengthening']}
    plan = client.post('/learning-plan', json=plan_input | CONFIRMED)
    assert plan.status_code == 200
    assert client.post('/learning-plan', json=plan_input | CONFIRMED).content == plan.content
    assert client.post('/learning-plan', json=plan_input | CONFIRMED | supplied).content == plan.content
    body = plan.json()
    assert body['status'] == 'draft_pending_human_review'
    assert body['requires_human_approval'] and body['requires_employee_feedback']
    assert body['can_auto_bind_kpi'] is False
    assert {item['action']: (item['plan_type'], item['duration_weeks']) for item in body['items']} == {
        '要补': ('skill_training', 2), '先核实': ('evidence_verification', 1),
        '先不补': ('no_action_needed', 0),
    }
    for path, payload in [('/deliberate/strengthen', strengthening_input), ('/learning-plan', plan_input)]:
        assert client.post(path, json=payload | {'interview_passed': False}).status_code == 409
        for invalid_confirmation in ({}, *(
            {'interview_passed': value} for value in (None, 0, 1, 'true')
        )):
            assert client.post(path, json=payload | invalid_confirmation).status_code == 422
        for field in ('review', 'job_text'):
            missing = {key: value for key, value in payload.items() if key != field}
            assert client.post(path, json=missing | CONFIRMED).status_code == 422
        assert client.post(
            path, json=payload | {'interview_passed': False, 'extra': True},
        ).status_code == 422
        invalid = client.post(path, json=payload | CONFIRMED | {'decision': '录用'})
        assert invalid.status_code == 422
        assert_no_automation_signals(invalid.json())
        assert 'decision' not in invalid.text
    guarded = client.post('/deliberate/review', json=REVIEW_INPUT | {'claim_text': '建议通过'})
    assert guarded.status_code == 422
    assert_no_automation_signals(guarded.json())


@pytest.mark.parametrize('key', SAMPLES)
def test_demo_strengthening_matches_real_mcp(key):
    client = TestClient(demo_app, base_url='http://localhost')
    trace = client.post(f'/demo/deliberate/strengthen/{key}', json=CONFIRMED)
    sealed = client.post(f'/demo/strengthen/{key}', json=CONFIRMED)
    assert trace.status_code == sealed.status_code == 200
    assert trace.json()['strengthening'] == sealed.json()


def test_demo_forgery_and_supplemented_plan():
    client = TestClient(demo_app, base_url='http://localhost')
    review = client.post('/demo/deliberate/review/walkthrough?simulate_forged=true')
    assert review.status_code == 200
    assert review.json()['rejected_proposals'][0]['accepted'] is False
    path = '/demo/learning-plan/walkthrough'
    before = client.post(path, json=CONFIRMED)
    after = client.post(f'{path}/supplemented', json=CONFIRMED)
    assert before.status_code == after.status_code == 200

    def python_item(response):
        return next(item for item in response.json()['items'] if item['skill'] == 'Python')

    assert python_item(before)['plan_type'] == 'evidence_verification'
    assert python_item(after)['plan_type'] == 'no_action_needed'
    assert '项目记录' in python_item(after)['review_quote']
    assert client.post('/demo/learning-plan/empty/supplemented', json=CONFIRMED).status_code == 404
    for gated in (path, f'{path}/supplemented', '/demo/deliberate/strengthen/walkthrough'):
        assert client.post(gated, json={'interview_passed': False}).status_code == 409
        assert client.post(gated, json={'interview_passed': 'true'}).status_code == 422
        assert client.post(gated, json=CONFIRMED | {'extra': True}).status_code == 422


@pytest.mark.parametrize(('skill', 'role', 'quote', 'reason'), [
    ('Python', '证据审查员', '编写 SQL 查询。', '对应技能完整句段'),
    ('SQL', '简历阅读员', '编写 SQL 查询。', '角色与来源不匹配'),
    ('SQL', '证据审查员', '编写 SQL', '对应技能完整句段'),
])
def test_review_rejects_misattributed_or_truncated_quotes(skill, role, quote, reason):
    evidence = '编写 SQL 查询。'
    result = deliberate_review('', evidence, extra_proposals=[
        {'role': role, 'source': 'evidence', 'skill': skill, 'quote': quote},
    ])
    assert result.review == deliberate_review('', evidence).review
    rejected, = result.rejected_proposals
    assert not rejected.accepted
    assert reason in rejected.reason


@pytest.mark.parametrize(('mutation', 'internally_valid'), [
    ({'job_quote': '另一条 SQL 岗位要求。'}, True),
    ({'job_quote': ''}, False),
    ({'job_quote': '仅要求 Python。'}, False),
    ({'review_quote': None}, False),
    ({'review_quote': ''}, False),
    ({'review_quote': '仅提供 Python 证据。'}, False),
    ({'action': '要补'}, False),
    (None, False),
])
def test_learning_plan_rejects_altered_strengthening(mutation, internally_valid):
    review = deliberate_review('', '编写 SQL 查询。').review
    job_text = '要求 SQL。'
    sealed = deliberate_strengthening(review, job_text, **CONFIRMED).strengthening
    original, = sealed.model_dump()['items']
    items = [original, original] if mutation is None else [original | mutation]
    altered = Strengthening.model_validate({'items': items})
    if not internally_valid:
        with pytest.raises(ValueError):
            build_learning_plan_draft(altered, **CONFIRMED)
    response = TestClient(app).post('/learning-plan', json={
        'review': review.model_dump(), 'job_text': job_text,
        'strengthening': altered.model_dump(), **CONFIRMED,
    })
    assert response.status_code == 422


@pytest.mark.parametrize('term', ['建议录取', '建议通过'])
@pytest.mark.parametrize('path', ['/deliberate/strengthen', '/learning-plan'])
def test_extended_routes_reject_unquoted_job_signals(term, path):
    review = deliberate_review(**REVIEW_INPUT).review
    response = TestClient(app).post(path, json={
        'review': review.model_dump(), 'job_text': f'要求 SQL。{term}。', **CONFIRMED,
    })
    assert response.status_code == 422
    assert_no_automation_signals(response.json())
