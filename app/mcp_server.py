"""ICT skill evidence MCP: local stdio or authenticated Streamable HTTP."""
import argparse
import hmac
import os
from typing import Any

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import StrictBool
from starlette.responses import JSONResponse

from .deliberation import assert_no_automation_signals
from .hiring_workspace import build_workspace_learning_plan, run_fact_review
from .resume_scanner import infer_candidate_name, split_resume_sections, draft_interview_from_notes
from .skill_gap import Review, Strengthening, Text, build_review, build_strengthening

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


def make_server(port: int = 8000) -> FastMCP:
    hosts = [f'127.0.0.1:{port}', f'localhost:{port}', f'[::1]:{port}']
    hosts.extend(x.strip() for x in os.environ.get('ICT_MCP_ALLOWED_HOSTS', '').split(',') if x.strip())
    security = TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=[])
    server = FastMCP('ict_skill_gap_mcp', port=port, json_response=True, stateless_http=True,
                     transport_security=security, max_request_body_size=256 * 1024)

    @server.tool(annotations=READ_ONLY)
    def ict_review_skills(claim_text: Text, evidence_text: Text) -> Review:
        """Extract exact fragments for the four supported skills before the interview. No job text or hiring judgment. Return the complete review for later use; claimed skills are not verified. Use synthetic or approved minimized text only."""
        return build_review(claim_text, evidence_text)

    @server.tool(annotations=READ_ONLY)
    def ict_plan_strengthening(review: Review, job_text: Text, interview_passed: StrictBool) -> Strengthening:
        """Only after a human or trusted upstream workflow confirms an interview passed, compare the unmodified review with job text. Never infer interview_passed. Report only job skills and training actions, not a hire/reject decision."""
        return build_strengthening(review, job_text, interview_passed=interview_passed)

    @server.tool(annotations=READ_ONLY)
    def verihire_scan_resume(raw_text: Text, required_skills: list[str], candidate_name: str = '') -> dict[str, Any]:
        """拆解获准使用的简历，逐项核对岗位技能与原文证据。"""
        assert_no_automation_signals({'text': raw_text, 'skills': required_skills, 'name': candidate_name})
        if not raw_text.strip():
            raise ValueError('简历内容为空')
        claim, evidence = split_resume_sections(raw_text.strip())
        review = run_fact_review(required_skills=required_skills, claim_text=claim, evidence_text=evidence)
        return {'candidate_name': candidate_name.strip() or infer_candidate_name(raw_text),
                'claim_text': claim, 'evidence_text': evidence, 'review': review}

    @server.tool(annotations=READ_ONLY)
    def verihire_draft_interview(raw_notes: Text, interviewer: str = '') -> dict[str, Any]:
        """将面试纪要整理为 T2 四维报告草稿。"""
        return draft_interview_from_notes(raw_notes=raw_notes, interviewer=interviewer, review=None)

    @server.tool(annotations=READ_ONLY)
    def verihire_build_learning_plan(job_title: Text, review_items: list[dict], interview_passed: StrictBool) -> dict[str, Any]:
        """仅在人工确认通过面试后，使用扫描结果 review.items 生成学习计划草稿。"""
        if interview_passed is not True:
            raise ValueError('需要人工确认通过面试')
        assert_no_automation_signals({'title': job_title, 'items': review_items})
        for item in review_items:
            if not isinstance(item.get('skill'), str) or not item['skill'].strip() or item.get('status_code') not in ('missing', 'claim_only', 'evidenced'):
                raise ValueError('核查项缺少技能或有效状态')
        return build_workspace_learning_plan(job={'title': job_title}, review={'items': review_items},
                                             interview=None, human_decision='passed')

    @server.custom_route('/health', methods=['GET'])
    async def health(request):
        return JSONResponse({'ok': True, 'service': 'verihire-mcp', 'tools': len(await server.list_tools())})

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--transport', choices=['stdio', 'streamable-http'], default='stdio')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    args = parser.parse_args()
    server = make_server(args.port)
    if args.transport == 'stdio':
        server.run(transport='stdio')
        return

    token = os.environ.get('ICT_MCP_BEARER_TOKEN', '')
    if len(token) < 16 or not token.isascii() or any(c.isspace() for c in token):
        parser.error('HTTP requires ICT_MCP_BEARER_TOKEN (16+ ASCII characters, no whitespace)')
    expected = b'Bearer ' + token.encode('ascii')
    upstream = server.streamable_http_app()

    async def authenticated(scope, receive, send):
        if scope['type'] == 'http' and not (scope['method'] == 'GET' and scope['path'] == '/health'):
            headers = dict(scope.get('headers', []))
            if not hmac.compare_digest(headers.get(b'authorization', b''), expected):
                await JSONResponse({'error': 'unauthorized'}, status_code=401, headers={'WWW-Authenticate': 'Bearer'})(scope, receive, send)
                return
        await upstream(scope, receive, send)

    uvicorn.run(authenticated, host=args.host, port=args.port, access_log=False)


if __name__ == '__main__':
    main()
