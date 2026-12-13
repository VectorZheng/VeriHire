"""Loopback-only demo: run the real MCP tools on bundled synthetic examples."""
from io import BytesIO
import json
from zipfile import ZIP_DEFLATED, ZipFile
import os
from pathlib import Path
import sys

import anyio
import uvicorn
from fastapi import APIRouter, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from mcp import ClientSession, StdioServerParameters, stdio_client
from pydantic import StrictBool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agentarts_client
from .deliberation import (
    ReviewDeliberation, StrengtheningDeliberation, assert_no_automation_signals,
    deliberate_review, deliberate_strengthening,
)
from .learning_plan import LearningPlanDraft, build_learning_plan_draft
from .hiring_workspace import (
    BonusStrengthsPayload,
    CandidateCreatePayload,
    CandidateUpdatePayload,
    DecisionPayload,
    ExtensionScreenPayload,
    InterviewPayload,
    JobPayload,
    LearningPlanApprovalPayload,
    create_candidate,
    create_job,
    delete_candidate,
    delete_job,
    generate_candidate_learning_plan,
    get_candidate,
    get_job,
    list_candidates,
    list_jobs,
    render_candidate_markdown,
    review_candidate_learning_plan,
    save_bonus_strengths,
    save_human_decision,
    save_interview_report,
    screen_resume_cards,
    update_candidate_materials,
    update_job,
)
from .resume_scanner import draft_interview_from_notes, extract_text_from_file, scan_resume_text
from .main import GuardedOutputRoute
from .skill_gap import Review, Strengthening, StrictModel, Text, build_review

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / 'app' / 'demo_web'
SAMPLES = {
    'walkthrough': '完整流程 · 三种补强档位',
    'evidenced': '岗位不要求的技能不会出现在补强清单',
    'claim_only': '只有自称，尚未核实',
    'missing': '材料没提到岗位技能',
    'empty': '没有可展示的材料',
}

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r'^(chrome-extension|edge-extension|moz-extension|extension)://.*|http://(127\.0\.0\.1|localhost)(:\d+)?$',
    allow_methods=['GET', 'POST', 'OPTIONS'], allow_headers=['*'],
)
_extra_hosts = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', '').split(',') if h.strip()]
app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', *_extra_hosts])


class Confirmation(StrictModel):
    interview_passed: StrictBool


class CustomReviewPayload(StrictModel):
    claim_text: Text
    evidence_text: Text


class CustomStrengthenPayload(StrictModel):
    claim_text: Text
    evidence_text: Text
    job_text: Text
    interview_passed: StrictBool


def sample(key):
    if key not in SAMPLES:
        raise HTTPException(404, '找不到演示样例')
    return json.loads((ROOT / 'examples' / f'{key}.json').read_text(encoding='utf-8'))


async def tool(session, name, arguments):
    result = await session.call_tool(name, arguments)
    if result.isError or result.structuredContent is None:
        raise RuntimeError('MCP tool did not return a structured result')
    return result.structuredContent


async def run_mcp(data, *, strengthen=False):
    params = StdioServerParameters(command=sys.executable, args=['-m', 'app.mcp_server'], cwd=ROOT)
    try:
        with anyio.fail_after(10):
            async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                payload = {key: data[key] for key in ('claim_text', 'evidence_text')}
                review = Review.model_validate(await tool(session, 'ict_review_skills', payload))
                if not strengthen:
                    return review
                result = await tool(session, 'ict_plan_strengthening', {
                    'review': review.model_dump(), 'job_text': data['job_text'], 'interview_passed': True,
                })
                return Strengthening.model_validate(result)
    except TimeoutError as exc:
        raise HTTPException(504, 'MCP 响应超时，请重试') from exc
    except Exception as exc:
        raise HTTPException(503, '暂时无法调用本地 MCP，请检查服务后重试') from exc


@app.get('/')
async def index():
    return FileResponse(WEB / 'index.html')


@app.get('/workspace')
async def workspace_page():
    return FileResponse(WEB / 'workspace.html')


@app.get('/demo/samples')
async def samples():
    return [
        {'id': key, 'label': label, **sample(key), 'supplement_available': key == 'walkthrough'}
        for key, label in SAMPLES.items()
    ]


@app.post('/demo/review/{key}', response_model=Review)
async def review(key: str):
    return await run_mcp(sample(key))


@app.post('/demo/strengthen/{key}', response_model=Strengthening)
async def strengthen(key: str, confirmation: Confirmation):
    if not confirmation.interview_passed:
        raise HTTPException(409, '请先确认样例已在系统外通过面试')
    return await run_mcp(sample(key), strengthen=True)


@app.post('/demo/strengthen/{key}/supplemented', response_model=Strengthening)
async def strengthen_with_supplement(key: str, confirmation: Confirmation):
    if key != 'walkthrough':
        raise HTTPException(404, '这个样例没有补充证据')
    if not confirmation.interview_passed:
        raise HTTPException(409, '请先确认样例已在系统外通过面试')
    data = sample(key)
    data['evidence_text'] += '\n项目记录：使用 Python 编写脚本并校验报表数据。'
    return await run_mcp(data, strengthen=True)


extended_demo = APIRouter(route_class=GuardedOutputRoute)


@extended_demo.post('/demo/deliberate/review/{key}', response_model=ReviewDeliberation)
async def review_deliberation(key: str, simulate_forged: bool = False):
    data = sample(key)
    extras = None
    if simulate_forged:
        extras = [{
            'role': '证据审查员', 'skill': 'Python', 'source': 'evidence', 'quote': '伪造的项目证明',
        }]
    result = deliberate_review(data['claim_text'], data['evidence_text'], extra_proposals=extras)
    if result.review != await run_mcp(data):
        raise HTTPException(503, 'MCP 审查结果与会商盖章不一致')
    return result


@extended_demo.post('/demo/deliberate/strengthen/{key}', response_model=StrengtheningDeliberation)
async def strengthening_deliberation(key: str, confirmation: Confirmation):
    if confirmation.interview_passed is not True:
        raise HTTPException(409, '请先确认样例已在系统外通过面试')
    data = sample(key)
    review = build_review(data['claim_text'], data['evidence_text'])
    result = deliberate_strengthening(
        review, data['job_text'], interview_passed=confirmation.interview_passed,
    )
    if result.strengthening != await run_mcp(data, strengthen=True):
        raise HTTPException(503, 'MCP 补强结果与会商盖章不一致')
    return result


@extended_demo.post('/demo/learning-plan/{key}', response_model=LearningPlanDraft)
async def learning_plan(key: str, confirmation: Confirmation):
    strengthening = await strengthen(key, confirmation)
    return build_learning_plan_draft(strengthening, interview_passed=confirmation.interview_passed)


@extended_demo.post('/demo/learning-plan/{key}/supplemented', response_model=LearningPlanDraft)
async def learning_plan_with_supplement(key: str, confirmation: Confirmation):
    strengthening = await strengthen_with_supplement(key, confirmation)
    return build_learning_plan_draft(strengthening, interview_passed=confirmation.interview_passed)


@extended_demo.post('/demo/custom/review', response_model=Review)
async def custom_review(payload: CustomReviewPayload):
    data = payload.model_dump()
    assert_no_automation_signals(data)
    return await run_mcp(data)


@extended_demo.post('/demo/custom/deliberate/review', response_model=ReviewDeliberation)
async def custom_review_deliberation(payload: CustomReviewPayload, simulate_forged: bool = False):
    data = payload.model_dump()
    assert_no_automation_signals(data)
    extras = None
    if simulate_forged:
        extras = [{
            'role': '证据审查员', 'skill': 'Python', 'source': 'evidence', 'quote': '伪造的项目证明',
        }]
    result = deliberate_review(data['claim_text'], data['evidence_text'], extra_proposals=extras)
    if result.review != await run_mcp(data):
        raise HTTPException(503, 'MCP 审查结果与会商盖章不一致')
    return result


@extended_demo.post('/demo/custom/strengthen', response_model=Strengthening)
async def custom_strengthen(payload: CustomStrengthenPayload):
    data = payload.model_dump()
    assert_no_automation_signals(data)
    if payload.interview_passed is not True:
        raise HTTPException(409, '请先确认样例已在系统外通过面试')
    return await run_mcp(data, strengthen=True)


@extended_demo.post('/demo/custom/deliberate/strengthen', response_model=StrengtheningDeliberation)
async def custom_strengthening_deliberation(payload: CustomStrengthenPayload):
    data = payload.model_dump()
    assert_no_automation_signals(data)
    if payload.interview_passed is not True:
        raise HTTPException(409, '请先确认样例已在系统外通过面试')
    review = build_review(payload.claim_text, payload.evidence_text)
    result = deliberate_strengthening(
        review, payload.job_text, interview_passed=payload.interview_passed,
    )
    if result.strengthening != await run_mcp(data, strengthen=True):
        raise HTTPException(503, 'MCP 补强结果与会商盖章不一致')
    return result


@extended_demo.post('/demo/custom/learning-plan', response_model=LearningPlanDraft)
async def custom_learning_plan(payload: CustomStrengthenPayload):
    strengthening = await custom_strengthen(payload)
    return build_learning_plan_draft(strengthening, interview_passed=payload.interview_passed)


workspace_api = APIRouter(prefix='/api/v1', route_class=GuardedOutputRoute)


@app.get('/extension-demo')
def extension_demo():
    return FileResponse(WEB / 'extension-demo.html')


@workspace_api.post('/extension/screen')
def extension_screen(payload: ExtensionScreenPayload):
    job = get_job(payload.job_id)
    if not job:
        raise HTTPException(404, '找不到该岗位')
    return screen_resume_cards(job=job, **payload.model_dump(exclude={'job_id'}))


@workspace_api.get('/extension/download')
def extension_download():
    directory = ROOT / 'browser-extension'
    if not directory.is_dir() or directory.is_symlink():
        raise HTTPException(404, '插件目录不存在')
    buffer = BytesIO()
    with ZipFile(buffer, 'w', ZIP_DEFLATED) as archive:
        for path in sorted(directory.rglob('*')):
            relative = path.relative_to(directory)
            if (
                path.is_file()
                and not path.is_symlink()
                and not any(part.startswith('.') or part == '__pycache__' for part in relative.parts)
                and path.suffix != '.pyc'
            ):
                archive.write(path, relative.as_posix())
    return Response(buffer.getvalue(), media_type='application/zip', headers={
        'Content-Disposition': 'attachment; filename="verihire-browser-extension.zip"',
    })


class AgentArtsConfig(StrictModel):
    endpoint: str
    app_id: str = ''
    api_key: str | None = None
    clear_api_key: StrictBool = False


@workspace_api.get('/agentarts/status')
def agentarts_status():
    return agentarts_client.get_agentarts_status()


@workspace_api.post('/agentarts/config')
def agentarts_config(payload: AgentArtsConfig):
    return agentarts_client.save_agentarts_config(**payload.model_dump())


@workspace_api.post('/agentarts/test')
def agentarts_test():
    return agentarts_client.test_agentarts_connection()


async def enhanced(task_type, payload, result):
    output, meta = await anyio.to_thread.run_sync(agentarts_client.enhance_with_agentarts, task_type, payload, result)
    return {**output, 'engine_meta': meta}


@workspace_api.get('/dashboard')
async def workspace_dashboard(job_id: str | None = None, stage: str | None = None, q: str | None = None):
    jobs = list_jobs()
    all_candidates = list_candidates()
    filtered = list_candidates(job_id=job_id, stage=stage, q=q)
    counts = {'total': len(all_candidates), 'resume_review': 0, 'interview': 0, 'decision': 0, 'learning_plan': 0, 'archived': 0}
    by_job: dict[str, int] = {}
    for c in all_candidates:
        counts[c['stage']] = counts.get(c['stage'], 0) + 1
        by_job[c['job_id']] = by_job.get(c['job_id'], 0) + 1
    return {
        'jobs': [{**j, 'candidate_count': by_job.get(j['id'], 0)} for j in jobs],
        'candidates': filtered,
        'counts': counts,
        'compliance_notice': 'AI 仅做原文事实整理、追问提示与学习计划草稿；不包含评分、排名或录用/淘汰建议。',
    }


@workspace_api.get('/jobs')
async def workspace_list_jobs():
    return {'jobs': list_jobs()}


@workspace_api.post('/jobs')
async def workspace_create_job(payload: JobPayload):
    return create_job(**payload.model_dump())


@workspace_api.put('/jobs/{job_id}')
async def workspace_update_job(job_id: str, payload: JobPayload):
    updated = update_job(job_id, **payload.model_dump())
    if not updated:
        raise HTTPException(404, '找不到该岗位')
    return updated


@workspace_api.delete('/jobs/{job_id}')
async def workspace_delete_job(job_id: str):
    if not delete_job(job_id):
        raise HTTPException(404, '找不到该岗位')
    return {'ok': True}


class InterviewDraftPayload(StrictModel):
    raw_notes: Text
    interviewer: str = ''


@workspace_api.post('/candidates/scan')
async def workspace_scan_resume(
    file: UploadFile | None = File(default=None),
    raw_text: str = Form(default=''),
    job_id: str = Form(default=''),
    name: str = Form(default=''),
):
    filename = ''
    extracted = raw_text.strip()
    if file is not None:
        filename = file.filename or ''
        content = await file.read()
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(413, '简历文件超过 5MB 上限')
        if content:
            file_text = extract_text_from_file(filename, content)
            extracted = f'{file_text}\n{extracted}'.strip() if extracted else file_text
    if not extracted:
        raise HTTPException(422, '请上传简历文件（PDF / Word / TXT / MD）或粘贴简历文本')

    jobs = list_jobs()
    parsed = scan_resume_text(
        extracted,
        jobs=jobs,
        filename=filename,
        preferred_job_id=job_id.strip() or None,
        preferred_name=name.strip() or None,
    )
    cand = create_candidate(
        job_id=parsed['job_id'],
        name=parsed['name'],
        claim_text=parsed['claim_text'],
        evidence_text=parsed['evidence_text'],
    )
    result = {'candidate': cand, 'scan': {'filename': filename, 'char_count': parsed['char_count'], 'matched_job_id': parsed['job_id']}}
    return await enhanced('scan_resume', {'review_items': cand['review']['items']}, result)


@workspace_api.post('/candidates/{candidate_id}/interview/draft')
async def workspace_draft_interview(candidate_id: str, payload: InterviewDraftPayload):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')
    draft = draft_interview_from_notes(
        raw_notes=payload.raw_notes,
        review=cand.get('review'),
        interviewer=payload.interviewer,
    )
    return await enhanced('draft_interview', {'raw_notes': payload.raw_notes}, draft)


@workspace_api.post('/candidates')
async def workspace_create_candidate(payload: CandidateCreatePayload):
    try:
        return create_candidate(**payload.model_dump())
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc


@workspace_api.get('/candidates/{candidate_id}')
async def workspace_get_candidate(candidate_id: str):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')
    return cand


@workspace_api.put('/candidates/{candidate_id}')
async def workspace_update_candidate(candidate_id: str, payload: CandidateUpdatePayload):
    try:
        updated = update_candidate_materials(candidate_id, **payload.model_dump())
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    if not updated:
        raise HTTPException(404, '找不到该候选人')
    return updated


@workspace_api.delete('/candidates/{candidate_id}')
async def workspace_delete_candidate(candidate_id: str):
    if not delete_candidate(candidate_id):
        raise HTTPException(404, '找不到该候选人')
    return {'ok': True}


@workspace_api.post('/candidates/{candidate_id}/strengths')
async def workspace_save_strengths(candidate_id: str, payload: BonusStrengthsPayload):
    updated = save_bonus_strengths(candidate_id, payload.model_dump()['strengths'])
    if not updated:
        raise HTTPException(404, '找不到该候选人')
    return updated


@workspace_api.post('/candidates/{candidate_id}/interview')
async def workspace_save_interview(candidate_id: str, payload: InterviewPayload):
    updated = save_interview_report(candidate_id, payload.model_dump())
    if not updated:
        raise HTTPException(404, '找不到该候选人')
    return updated


@workspace_api.post('/candidates/{candidate_id}/decision')
async def workspace_save_decision(candidate_id: str, payload: DecisionPayload):
    updated = save_human_decision(candidate_id, **payload.model_dump())
    if not updated:
        raise HTTPException(404, '找不到该候选人')
    return updated


@workspace_api.post('/candidates/{candidate_id}/learning-plan')
async def workspace_generate_plan(candidate_id: str):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')
    if cand['human_decision'] != 'passed':
        raise HTTPException(409, '仅可在 HR 人工确认「通过面试」后生成学习计划草稿')
    return generate_candidate_learning_plan(candidate_id)


@workspace_api.post('/candidates/{candidate_id}/learning-plan/approve')
async def workspace_approve_plan(candidate_id: str, payload: LearningPlanApprovalPayload):
    updated = review_candidate_learning_plan(candidate_id, **payload.model_dump())
    if not updated:
        raise HTTPException(404, '找不到该候选人或尚未生成学习计划草稿')
    return updated


@workspace_api.get('/candidates/{candidate_id}/export')
async def workspace_export_candidate(candidate_id: str):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')
    job = get_job(cand['job_id'])
    if not job:
        raise HTTPException(404, '找不到对应岗位')
    markdown = render_candidate_markdown(job, cand)
    return PlainTextResponse(markdown, media_type='text/markdown; charset=utf-8')


app.include_router(extended_demo)
app.include_router(workspace_api)
app.mount('/assets', StaticFiles(directory=WEB), name='assets')


if __name__ == '__main__':
    host = os.environ.get('HOST', '127.0.0.1')
    port = int(os.environ.get('PORT', '8812'))
    uvicorn.run(app, host=host, port=port, access_log=False)
