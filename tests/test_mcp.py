import os
import socket
import subprocess
import sys
import time

import anyio
import httpx
import pytest
from mcp import ClientSession, StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client


async def check_tools(session):
    await session.initialize()
    tools = {t.name: t for t in (await session.list_tools()).tools}
    assert set(tools) == {'ict_review_skills', 'ict_plan_strengthening', 'verihire_scan_resume',
                          'verihire_draft_interview', 'verihire_build_learning_plan'}
    assert all(t.annotations.readOnlyHint for t in tools.values())
    review = await session.call_tool('ict_review_skills', {'claim_text': '自称 Python', 'evidence_text': '周报：用 SQL 取数'})
    assert not review.isError, review.content
    assert [i['status'] for i in review.structuredContent['items']] == ['有证据', '只是自称']
    args = {'review': review.structuredContent, 'job_text': 'SQL、实验设计、Python'}
    assert (await session.call_tool('ict_plan_strengthening', {**args, 'interview_passed': False})).isError
    assert (await session.call_tool('ict_plan_strengthening', args)).isError
    gap = await session.call_tool('ict_plan_strengthening', {**args, 'interview_passed': True})
    assert not gap.isError, gap.content
    assert [(i['skill'], i['action']) for i in gap.structuredContent['items']] == [('SQL', '先不补'), ('实验设计', '要补'), ('Python', '先核实')]


def test_real_stdio_protocol():
    async def run():
        async with stdio_client(StdioServerParameters(command=sys.executable, args=['-m', 'app.mcp_server'])) as (read, write):
            async with ClientSession(read, write) as session:
                with anyio.fail_after(10):
                    await check_tools(session)
    anyio.run(run)


def test_real_streamable_http_and_bearer_gate():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    token = 'integration-token-for-ict-mcp'
    env = dict(os.environ, ICT_MCP_BEARER_TOKEN=token)
    url = f'http://127.0.0.1:{port}/mcp'
    with subprocess.Popen([sys.executable, '-m', 'app.mcp_server', '--transport', 'streamable-http', '--port', str(port)], env=env) as process:
        try:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail(f'MCP exited with {process.returncode}')
                try:
                    assert httpx.post(url, json={}, timeout=0.2).status_code == 401
                    break
                except httpx.ConnectError:
                    time.sleep(0.02)
            else:
                pytest.fail('MCP did not listen')
            assert httpx.get(f'http://127.0.0.1:{port}/health').json() == {'ok': True, 'service': 'verihire-mcp', 'tools': 5}
            assert httpx.post(url, headers={'Authorization': 'Bearer wrong'}, json={}).status_code == 401
            assert httpx.post(url, headers={'Authorization': f'Bearer {token}', 'Origin': 'https://foreign.invalid'}, json={}).status_code == 403
            async def run():
                async with httpx.AsyncClient(headers={'Authorization': f'Bearer {token}'}) as client:
                    async with streamable_http_client(url, http_client=client) as (read, write, _):
                        async with ClientSession(read, write) as session:
                            with anyio.fail_after(10):
                                await check_tools(session)
            anyio.run(run)
        finally:
            process.terminate()
            process.wait(timeout=10)
