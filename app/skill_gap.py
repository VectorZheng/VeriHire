"""Deterministic rules shared by the HTTP API and MCP tools."""
import re
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Skill = Literal['SQL', '指标口径', '实验设计', 'Python']
SKILLS: tuple[Skill, ...] = ('SQL', '指标口径', '实验设计', 'Python')
Text = Annotated[str, Field(strict=True, max_length=20_000)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class ReviewItem(StrictModel):
    skill: Skill
    status: Literal['有证据', '只是自称']
    source: Literal['evidence', 'claim']
    quote: Text


def first_quote(text: str, skill: Skill) -> str | None:
    # Keep the original fragment, including punctuation and spaces.
    return next((part for part in re.findall(r'[^。！？；\n\r]+[。！？；]?', text) if skill in part), None)


def review_items(claim_text: str, evidence_text: str) -> list[ReviewItem]:
    items = []
    for skill in SKILLS:
        if quote := first_quote(evidence_text, skill):
            items.append(ReviewItem(skill=skill, status='有证据', source='evidence', quote=quote))
        elif quote := first_quote(claim_text, skill):
            items.append(ReviewItem(skill=skill, status='只是自称', source='claim', quote=quote))
    return items


class Review(StrictModel):
    claim_text: Text
    evidence_text: Text
    items: Annotated[list[ReviewItem], Field(max_length=4)]

    @model_validator(mode='after')
    def check_quotes(self) -> Self:
        if self.items != review_items(self.claim_text, self.evidence_text):
            raise ValueError('审查单与提供的原始材料不符；请使用审查工具返回的完整审查单')
        return self


class GapItem(StrictModel):
    skill: Skill
    action: Literal['先不补', '先核实', '要补']
    job_quote: Text
    review_quote: Text | None


class Strengthening(StrictModel):
    items: list[GapItem]


def build_review(claim_text: str, evidence_text: str) -> Review:
    return Review(claim_text=claim_text, evidence_text=evidence_text, items=review_items(claim_text, evidence_text))


def build_strengthening(review: Review, job_text: str, *, interview_passed: bool) -> Strengthening:
    if interview_passed is not True:
        raise ValueError('补强仅可在系统外已明确确认通过面试后运行')
    by_skill = {item.skill: item for item in review.items}
    items = []
    for skill in SKILLS:
        if not (quote := first_quote(job_text, skill)):
            continue
        item = by_skill.get(skill)
        action = '要补' if item is None else '先不补' if item.status == '有证据' else '先核实'
        items.append(GapItem(skill=skill, action=action, job_quote=quote, review_quote=item.quote if item else None))
    return Strengthening(items=items)
