"""Local prototype HTTP API, reusing the same deterministic MCP rules."""
from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import StrictBool

from .deliberation import (
    ReviewDeliberation, StrengtheningDeliberation, assert_no_automation_signals,
    deliberate_review, deliberate_strengthening,
)
from .learning_plan import LearningPlanDraft, build_learning_plan_draft
from .skill_gap import Review, Strengthening, StrictModel, Text, build_review, build_strengthening

app = FastAPI(title='ICT 技能缺口')


class ReviewRequest(StrictModel):
    claim_text: Text
    evidence_text: Text


class StrengtheningRequest(StrictModel):
    review: Review
    job_text: Text
    interview_passed: StrictBool


@app.post('/review', response_model=Review)
def review(request: ReviewRequest) -> Review:
    return build_review(request.claim_text, request.evidence_text)


@app.post('/strengthen', response_model=Strengthening)
def strengthen(request: StrengtheningRequest) -> Strengthening:
    if not request.interview_passed:
        raise HTTPException(status_code=409, detail='补强需要系统外明确确认通过面试')
    return build_strengthening(request.review, request.job_text, interview_passed=request.interview_passed)


class GuardedOutputRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(422, '请求字段或类型有误') from exc
            except ValueError as exc:
                raise HTTPException(422, '请求内容无法生成安全输出') from exc

        return handle


extended_api = APIRouter(route_class=GuardedOutputRoute)


class LearningPlanRequest(StrictModel):
    review: Review
    job_text: Text
    interview_passed: StrictBool
    strengthening: Strengthening | None = None


@extended_api.post('/deliberate/review', response_model=ReviewDeliberation)
def review_deliberation(request: ReviewRequest) -> ReviewDeliberation:
    return deliberate_review(request.claim_text, request.evidence_text)


@extended_api.post('/deliberate/strengthen', response_model=StrengtheningDeliberation)
def strengthening_deliberation(request: StrengtheningRequest) -> StrengtheningDeliberation:
    assert_no_automation_signals(request.model_dump())
    if request.interview_passed is not True:
        raise HTTPException(409, '补强需要系统外明确确认通过面试')
    return deliberate_strengthening(
        request.review, request.job_text, interview_passed=request.interview_passed,
    )


@extended_api.post('/learning-plan', response_model=LearningPlanDraft)
def learning_plan(request: LearningPlanRequest) -> LearningPlanDraft:
    assert_no_automation_signals(request.model_dump())
    if request.interview_passed is not True:
        raise HTTPException(409, '学习计划需要系统外明确确认通过面试')
    strengthening = build_strengthening(request.review, request.job_text, interview_passed=True)
    if request.strengthening is not None and request.strengthening != strengthening:
        raise ValueError('补强单与服务端重算结果不一致')
    return build_learning_plan_draft(strengthening, interview_passed=True)


app.include_router(extended_api)
