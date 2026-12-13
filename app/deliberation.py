"""Deterministic deliberation traces with source checks."""
from typing import Literal

from pydantic import StrictBool

from .skill_gap import (
    SKILLS, Review, Skill, Strengthening, StrictModel, Text,
    build_review, build_strengthening, first_quote,
)

# Deterministic term and key matching only; this does not assess meaning.
FORBIDDEN_DECISION_TERMS = (
    '录用', '录取', '淘汰', '聘用', '拒绝录用', '不予录用', '建议通过', '建议录取', '建议淘汰',
)
FORBIDDEN_DECISION_KEYS = frozenset({
    'score', 'rank', 'ranking', 'hire', 'reject', 'decision', 'recommendation', 'pass_fail',
})


def assert_no_automation_signals(payload: dict) -> None:
    def scan(value: object) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                if isinstance(key, str) and key.casefold() in FORBIDDEN_DECISION_KEYS:
                    raise ValueError('内容含有禁用字段')
                scan(key)
                scan(child)
        elif isinstance(value, list):
            for child in value:
                scan(child)
        elif isinstance(value, str) and any(term in value for term in FORBIDDEN_DECISION_TERMS):
            raise ValueError('内容含有禁用表述')

    scan(payload)


class _Proposal(StrictModel):
    role: Literal['简历阅读员', '证据审查员', '要求拆解员', '要求复核员']
    skill: Skill
    source: Literal['claim', 'evidence', 'job']
    quote: Text


class AgentProposal(_Proposal):
    accepted: bool
    reason: str


class ReviewDeliberation(StrictModel):
    stage: Literal['pre_interview_review'] = 'pre_interview_review'
    proposals: list[AgentProposal]
    rejected_proposals: list[AgentProposal]
    review: Review
    deterministic: Literal[True] = True
    guardrail_passed: Literal[True] = True


class StrengtheningDeliberation(StrictModel):
    stage: Literal['post_interview_strengthening'] = 'post_interview_strengthening'
    proposals: list[AgentProposal]
    rejected_proposals: list[AgentProposal]
    strengthening: Strengthening
    deterministic: Literal[True] = True
    guardrail_passed: Literal[True] = True


def _verify(sources, roles, extras):
    proposals = []
    rejected = []
    candidates = [
        _Proposal(role=role, skill=skill, source=source, quote=quote)
        for source, role in roles.items()
        for skill in SKILLS
        if (quote := first_quote(sources[source], skill)) is not None
    ]
    candidates.extend(_Proposal.model_validate(extra) for extra in extras or [])
    for candidate in candidates:
        reviewer = '要求复核员' if 'job' in sources else '审查盖章'
        expected_quote = first_quote(sources.get(candidate.source, ''), candidate.skill)
        if candidate.source not in roles or candidate.role != roles[candidate.source]:
            accepted, reason = False, '角色与来源不匹配'
        elif not expected_quote or candidate.quote != expected_quote:
            accepted, reason = False, '原句未命中对应技能完整句段'
        else:
            accepted, reason = True, '已核对原句'
        reason = f'{reviewer}：{reason}'
        proposal = AgentProposal(**candidate.model_dump(), accepted=accepted, reason=reason)
        (proposals if accepted else rejected).append(proposal)
    return proposals, rejected


def deliberate_review(
    claim_text: str, evidence_text: str, *, extra_proposals: list[dict] | None = None,
) -> ReviewDeliberation:
    assert_no_automation_signals({
        'claim_text': claim_text, 'evidence_text': evidence_text, 'extra_proposals': extra_proposals,
    })
    proposals, rejected = _verify(
        {'claim': claim_text, 'evidence': evidence_text},
        {'claim': '简历阅读员', 'evidence': '证据审查员'},
        extra_proposals,
    )
    result = ReviewDeliberation(
        proposals=proposals, rejected_proposals=rejected,
        review=build_review(claim_text, evidence_text),
    )
    assert_no_automation_signals(result.model_dump())
    return result


def deliberate_strengthening(
    review: Review, job_text: str, *, interview_passed: StrictBool,
    extra_job_proposals: list[dict] | None = None,
) -> StrengtheningDeliberation:
    assert_no_automation_signals({
        'review': review.model_dump(), 'job_text': job_text, 'extra_job_proposals': extra_job_proposals,
    })
    if interview_passed is not True:
        raise ValueError('补强需要系统外明确确认通过面试')
    proposals, rejected = _verify({'job': job_text}, {'job': '要求拆解员'}, extra_job_proposals)
    result = StrengtheningDeliberation(
        proposals=proposals, rejected_proposals=rejected,
        strengthening=build_strengthening(review, job_text, interview_passed=interview_passed),
    )
    assert_no_automation_signals(result.model_dump())
    return result
