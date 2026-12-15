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
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.routing import APIRoute
from fastapi.staticfiles import StaticFiles
from mcp import ClientSession, StdioServerParameters, stdio_client
from pydantic import StrictBool, ValidationError
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agentarts_client
from .deliberation import (
    AutomationSignalError, FORBIDDEN_DECISION_KEYS,
    ReviewDeliberation, StrengtheningDeliberation, assert_no_automation_signals,
    deliberate_review, deliberate_strengthening,
)
from .learning_plan import LearningPlanDraft, build_learning_plan_draft
from .hiring_workspace import (
    BonusStrengthsPayload,
    CandidateCreatePayload,
    CandidateProfilePayload,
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
    save_candidate_cloud_insight,
    save_human_decision,
    save_interview_report,
    screen_resume_cards,
    update_candidate_materials,
    update_candidate_profile,
    update_job,
)
from .hr_archive import (
    SAMPLE_ROSTER_ROWS,
    build_excel_template_bytes,
    build_excel_workbook_bytes,
    compute_hr_analytics,
    extract_interview_meta_from_text,
    extract_profile_from_text,
    fetch_online_doc_text,
    parse_excel_or_csv_roster,
)
from .resume_scanner import (
    IMAGE_EXTENSIONS,
    draft_interview_from_notes,
    extract_text_from_file,
    scan_resume_text,
    suggest_best_job_id,
)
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
    allow_methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'], allow_headers=['*'],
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


_FIELD_LABELS = {
    'title': '岗位名称',
    'required_skills': '必备技能清单',
    'name': '姓名',
    'job_id': '关联岗位',
    'endpoint': 'Endpoint URL',
    'url': '在线文档链接',
    'reason': '人工判断理由',
    'raw_notes': '面试纪要',
    'claim_text': '自述内容',
    'evidence_text': '项目证据',
}


def _format_validation_error(exc: RequestValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return '提交的数据格式有误，请检查必填项后再试。'
    first = errors[0]
    loc = [str(part) for part in first.get('loc', ()) if str(part) not in ('body', 'query', 'path')]
    if any(part.casefold() in FORBIDDEN_DECISION_KEYS for part in loc):
        return '提交数据包含不支持的自动打分、名次或决策字段，请只提交客观技能与事实信息。'
    field = loc[-1] if loc else ''
    label = _FIELD_LABELS.get(field, field or '提交字段')
    err_type = first.get('type', '')
    if 'missing' in err_type or 'too_short' in err_type:
        return f'「{label}」未填写或过短，请补充后再试。'
    return f'「{label}」填写格式有误，请检查后重试。'


class WorkspaceRoute(APIRoute):
    """Preserve clear, safe validation & compliance explanations for interactive HR users."""

    def get_route_handler(self):
        handler = super().get_route_handler()

        async def handle(request):
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise HTTPException(422, _format_validation_error(exc)) from exc
            except AutomationSignalError as exc:
                raise HTTPException(422, str(exc)) from exc
            except ValidationError as exc:
                raise HTTPException(422, '填写的地址或字段格式有误，请检查后重试（链接须以 http:// 或 https:// 开头）。') from exc
            except ValueError as exc:
                msg = str(exc).strip()
                if msg:
                    try:
                        assert_no_automation_signals({'msg': msg})
                        raise HTTPException(422, msg) from exc
                    except AutomationSignalError:
                        pass
                raise HTTPException(422, '输入内容包含受限字段或格式不符，请检查客观描述后重试。') from exc

        return handle


workspace_api = APIRouter(prefix='/api/v1', route_class=WorkspaceRoute)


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


class OnlineDocImportPayload(StrictModel):
    url: str
    job_id: str = ''
    name: str = ''


def _file_source_channel(filename: str) -> str:
    ext = Path(filename or '').suffix.lower()
    if ext == '.pdf':
        return 'PDF'
    if ext == '.docx':
        return 'Word'
    if ext in IMAGE_EXTENSIONS:
        return '图片OCR'
    return '文本'


def _match_job_id_by_title(job_title: str, jobs: list[dict], fallback_text: str) -> str:
    clean_title = (job_title or '').strip().lower()
    if clean_title and jobs:
        for job in jobs:
            if job['title'].strip().lower() == clean_title:
                return job['id']
        for job in jobs:
            jt = job['title'].strip().lower()
            if clean_title in jt or jt in clean_title:
                return job['id']
        for job in jobs:
            if any(kw in job['title'].lower() and kw in clean_title for kw in ('数据', '后端', 'python', 'ai', '前端', '算法', '测试')):
                return job['id']
    return suggest_best_job_id(fallback_text, jobs)


@workspace_api.post('/candidates/scan')
async def workspace_scan_resume(
    file: UploadFile | None = File(default=None),
    raw_text: str = Form(default=''),
    doc_url: str = Form(default=''),
    job_id: str = Form(default=''),
    name: str = Form(default=''),
):
    filename = ''
    extracted = raw_text.strip()
    clean_doc_url = doc_url.strip()
    source_channel = '文本'

    if clean_doc_url:
        doc_res = await fetch_online_doc_text(clean_doc_url)
        if not doc_res.get('ok'):
            raise HTTPException(422, doc_res.get('error') or '无法抓取该在线文档链接')
        doc_text = doc_res['text']
        extracted = f'{doc_text}\n{extracted}'.strip() if extracted else doc_text
        source_channel = '在线文档'

    if file is not None:
        filename = file.filename or ''
        content = await file.read()
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(413, '简历文件超过 5MB 上限')
        if content:
            file_text = extract_text_from_file(filename, content)
            extracted = f'{file_text}\n{extracted}'.strip() if extracted else file_text
            file_channel = _file_source_channel(filename)
            source_channel = f'{source_channel}/{file_channel}' if clean_doc_url else file_channel

    if not extracted:
        raise HTTPException(422, '请上传简历文件（PDF / Word / TXT / MD / 图片）、提供在线文档链接或粘贴简历文本')

    jobs = list_jobs()
    parsed = scan_resume_text(
        extracted,
        jobs=jobs,
        filename=filename,
        preferred_job_id=job_id.strip() or None,
        preferred_name=name.strip() or None,
    )
    profile = extract_profile_from_text(
        extracted,
        source_channel=source_channel,
        doc_url=clean_doc_url,
    )
    cand = create_candidate(
        job_id=parsed['job_id'],
        name=parsed['name'],
        claim_text=parsed['claim_text'],
        evidence_text=parsed['evidence_text'],
        profile=profile,
    )
    result = {'candidate': cand, 'scan': {'filename': filename, 'char_count': parsed['char_count'], 'matched_job_id': parsed['job_id']}}
    out = await enhanced('scan_resume', {'review_items': cand['review']['items']}, result)
    if out.get('engine_meta', {}).get('cloud_used'):
        saved = save_candidate_cloud_insight(
            cand['id'],
            summary=out.get('cloud_summary', ''),
            follow_ups=out.get('cloud_follow_ups', []),
            latency_ms=out.get('engine_meta', {}).get('latency_ms'),
        )
        if saved:
            out['candidate'] = saved
    return out


@workspace_api.post('/candidates/{candidate_id}/cloud-insight')
async def workspace_candidate_cloud_insight(candidate_id: str):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')
    job = get_job(cand['job_id'])
    payload = {
        'candidate_name': cand['name'],
        'job_title': job['title'] if job else '',
        'review_items': (cand.get('review') or {}).get('items', []),
    }
    out = await enhanced('scan_resume', payload, {'candidate': cand})
    if out.get('engine_meta', {}).get('cloud_used'):
        saved = save_candidate_cloud_insight(
            cand['id'],
            summary=out.get('cloud_summary', ''),
            follow_ups=out.get('cloud_follow_ups', []),
            latency_ms=out.get('engine_meta', {}).get('latency_ms'),
        )
        if saved:
            out['candidate'] = saved
    return out


@workspace_api.patch('/candidates/{candidate_id}/profile')
async def workspace_update_candidate_profile(candidate_id: str, payload: CandidateProfilePayload):
    updated = update_candidate_profile(candidate_id, payload.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(404, '找不到该候选人')
    return updated


@workspace_api.post('/candidates/{candidate_id}/interview/import')
async def workspace_import_interview_notes(
    candidate_id: str,
    file: UploadFile | None = File(default=None),
    raw_text: str = Form(default=''),
    doc_url: str = Form(default=''),
):
    cand = get_candidate(candidate_id)
    if not cand:
        raise HTTPException(404, '找不到该候选人')

    extracted = raw_text.strip()
    clean_doc_url = doc_url.strip()
    if clean_doc_url:
        doc_res = await fetch_online_doc_text(clean_doc_url)
        if not doc_res.get('ok'):
            raise HTTPException(422, doc_res.get('error') or '无法抓取该在线面试记录链接')
        doc_text = doc_res['text']
        extracted = f'{doc_text}\n{extracted}'.strip() if extracted else doc_text

    if file is not None:
        filename = file.filename or ''
        content = await file.read()
        if len(content) > 5 * 1024 * 1024:
            raise HTTPException(413, '面试记录文件超过 5MB 上限')
        if content:
            file_text = extract_text_from_file(filename, content)
            extracted = f'{file_text}\n{extracted}'.strip() if extracted else file_text

    if not extracted:
        raise HTTPException(422, '请上传面试记录文件（PDF / Word / TXT / MD / 图片）、提供在线文档链接或粘贴面试记录文本')

    meta = extract_interview_meta_from_text(extracted)
    existing_iv = cand.get('interview') or {}
    interviewer = meta['interviewer'] or existing_iv.get('interviewer', '')
    draft = draft_interview_from_notes(
        raw_notes=extracted,
        review=cand.get('review'),
        interviewer=interviewer,
    )
    save_interview_report(
        candidate_id,
        {
            **draft,
            'raw_notes': extracted,
            'checked_skills': existing_iv.get('checked_skills', []),
        },
    )

    profile_updates: dict[str, str] = {}
    if meta['interview_round']:
        profile_updates['interview_round'] = meta['interview_round']
    if meta['interview_time']:
        profile_updates['interview_time'] = meta['interview_time']
    if clean_doc_url and not (cand.get('profile') or {}).get('doc_url'):
        profile_updates['doc_url'] = clean_doc_url
    if profile_updates:
        update_candidate_profile(candidate_id, profile_updates)

    updated = get_candidate(candidate_id)
    return {
        'candidate': updated,
        'extracted': {
            'interviewer': draft['interviewer'],
            'interview_round': meta['interview_round'],
            'interview_time': meta['interview_time'],
            'char_count': len(extracted),
            'draft': draft,
        },
    }


def _import_roster_rows(rows: list[dict], clean_job_id: str, source_channel: str) -> dict:
    jobs = list_jobs()
    if not jobs:
        raise HTTPException(422, '请先创建至少一个招聘岗位')

    imported: list[dict] = []
    skipped_count = 0
    for row in rows:
        name = (row.get('name') or '').strip()
        if not name:
            skipped_count += 1
            continue
        fallback_text = ' '.join(
            part for part in (row.get('claim_text', ''), row.get('evidence_text', ''), row.get('major', '')) if part
        )
        target_job_id = clean_job_id or _match_job_id_by_title(row.get('job_title', ''), jobs, fallback_text)
        profile = {
            'first_degree': row.get('first_degree', ''),
            'first_school': row.get('first_school', ''),
            'second_degree': row.get('second_degree', ''),
            'second_school': row.get('second_school', ''),
            'highest_degree': row.get('highest_degree', ''),
            'school_tier': row.get('school_tier', ''),
            'major': row.get('major', ''),
            'grad_year': row.get('grad_year', ''),
            'interview_round': row.get('interview_round', '') or '简历初筛',
            'interview_time': row.get('interview_time', ''),
            'source_channel': source_channel,
            'doc_url': '',
        }
        cand = create_candidate(
            job_id=target_job_id,
            name=name,
            claim_text=row.get('claim_text', ''),
            evidence_text=row.get('evidence_text', ''),
            profile=profile,
        )
        notes = (row.get('interview_notes') or '').strip()
        if notes:
            draft = draft_interview_from_notes(
                raw_notes=notes,
                review=cand.get('review'),
                interviewer=row.get('interviewer', ''),
            )
            cand = save_interview_report(
                cand['id'],
                {**draft, 'raw_notes': notes, 'checked_skills': []},
            )
        imported.append(cand)

    analytics = compute_hr_analytics(list_candidates(), jobs)
    return {
        'imported_count': len(imported),
        'skipped_count': skipped_count,
        'candidates': imported,
        'analytics': analytics,
    }


@workspace_api.get('/import/excel/template')
async def workspace_excel_template():
    xlsx_bytes = build_excel_template_bytes()
    return Response(
        xlsx_bytes,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename="verihire-roster-template.xlsx"'},
    )


@workspace_api.post('/import/excel/sample')
async def workspace_import_sample_roster(job_id: str = Form(default='')):
    clean_job_id = job_id.strip()
    if clean_job_id and not get_job(clean_job_id):
        raise HTTPException(404, '找不到对应岗位')
    return _import_roster_rows(SAMPLE_ROSTER_ROWS, clean_job_id, '示例台账')


@workspace_api.post('/import/excel')
async def workspace_import_excel(
    file: UploadFile = File(...),
    job_id: str = Form(default=''),
):
    filename = file.filename or ''
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(413, '台账文件超过 10MB 上限')
    if not content:
        raise HTTPException(422, '上传的台账文件为空')

    clean_job_id = job_id.strip()
    if clean_job_id and not get_job(clean_job_id):
        raise HTTPException(404, '找不到对应岗位')

    rows = parse_excel_or_csv_roster(filename, content)
    return _import_roster_rows(rows, clean_job_id, '台账导入')


@workspace_api.post('/import/online-doc')
async def workspace_import_online_doc(payload: OnlineDocImportPayload):
    clean_url = payload.url.strip()
    if not clean_url:
        raise HTTPException(422, '请提供在线文档链接')
    clean_job_id = payload.job_id.strip()
    if clean_job_id and not get_job(clean_job_id):
        raise HTTPException(404, '找不到对应岗位')

    doc_res = await fetch_online_doc_text(clean_url)
    if not doc_res.get('ok'):
        raise HTTPException(422, doc_res.get('error') or '无法抓取该在线文档链接')

    jobs = list_jobs()
    parsed = scan_resume_text(
        doc_res['text'],
        jobs=jobs,
        filename=doc_res.get('title', ''),
        preferred_job_id=clean_job_id or None,
        preferred_name=payload.name.strip() or None,
    )
    profile = extract_profile_from_text(
        doc_res['text'],
        source_channel='在线文档',
        doc_url=clean_url,
    )
    cand = create_candidate(
        job_id=parsed['job_id'],
        name=parsed['name'],
        claim_text=parsed['claim_text'],
        evidence_text=parsed['evidence_text'],
        profile=profile,
    )
    return {
        'candidate': cand,
        'doc': {
            'title': doc_res.get('title', ''),
            'url': clean_url,
            'char_count': len(doc_res['text']),
        },
    }


@workspace_api.get('/analytics')
async def workspace_analytics(job_id: str | None = None):
    clean_job_id = job_id.strip() if isinstance(job_id, str) and job_id.strip() else None
    jobs = list_jobs()
    scoped_jobs = [j for j in jobs if j['id'] == clean_job_id] if clean_job_id else jobs
    candidates = list_candidates(job_id=clean_job_id)
    return compute_hr_analytics(candidates, scoped_jobs)


@workspace_api.get('/export/excel')
async def workspace_export_excel(job_id: str | None = None):
    clean_job_id = job_id.strip() if isinstance(job_id, str) and job_id.strip() else None
    jobs = list_jobs()
    scoped_jobs = [j for j in jobs if j['id'] == clean_job_id] if clean_job_id else jobs
    candidates = list_candidates(job_id=clean_job_id)
    analytics = compute_hr_analytics(candidates, scoped_jobs)
    xlsx_bytes = build_excel_workbook_bytes(candidates, jobs, analytics)
    return Response(
        xlsx_bytes,
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': 'attachment; filename="verihire-candidates-archive.xlsx"'},
    )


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
    if payload.decision != 'pending' and not payload.reason.strip():
        raise HTTPException(422, '请填写人工判断理由，以便留痕复查')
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
