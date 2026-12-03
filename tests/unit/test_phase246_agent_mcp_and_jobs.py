"""에이전트별 MCP 서버와 작업마다 MCP 접속(2026-12-03 — 도움말 현행화 중 발견).

실행 엔진을 하나로 합칠 때(2026-12-02) "AI 에이전트 관리 → ⚙ 설정 → MCP 서버"가 저장만 되고 어떤 실행에도 붙지 않게
됐고, MCP 접속 세션은 대화·워크스페이스 실행 작업에만 열려 파이프라인 단계·팀·Crew 실행에서는 MCP 도구가 조용히 빠졌다."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import db, job_queue, pool_registry, tool_calling


@pytest.fixture
def conn():
    c = db.get_connection(":memory:")
    db.init_schema(c)
    return c


class _FakeTool:
    name = "crm_lookup"


def _agent_with_mcp(conn, servers):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, mcp_servers) VALUES ('영업 분석가', '[]', 'active', ?)",
                       (json.dumps(servers),)).lastrowid
    conn.commit()
    return aid


def test_agent_mcp_servers_are_attached_inside_session(conn):
    aid = _agent_with_mcp(conn, [{"url": "http://localhost:9/mcp", "transport": "streamable-http"}])
    with patch("hair_platform.pool_registry.connect_mcp_tools", return_value=[_FakeTool()]) as connect:
        assert tool_calling.resolve_callable_tools(conn, [], agent_id=aid) == []  # 세션 밖에서는 접속하지 않는다
        with tool_calling.mcp_session():
            tools = tool_calling.resolve_callable_tools(conn, [], agent_id=aid)
    assert [t.name for t in tools] == ["crm_lookup"]
    assert connect.call_args[0][1] == {"url": "http://localhost:9/mcp", "transport": "streamable-http"}
    # 무엇을 하는 도구인지 모르므로 외부 데이터·쓰기 도구로 본다
    assert pool_registry.TOOL_META["crm_lookup"]["external"] is True
    assert pool_registry.TOOL_META["crm_lookup"]["side_effects"] is True


def test_failed_agent_mcp_server_is_skipped(conn):
    aid = _agent_with_mcp(conn, [{"url": "http://localhost:9/mcp"}, "not-a-config"])
    with patch("hair_platform.pool_registry.connect_mcp_tools", side_effect=ConnectionError("down")), \
            tool_calling.mcp_session():
        assert tool_calling.resolve_callable_tools(conn, [], agent_id=aid) == []


def test_every_queued_job_runs_inside_an_mcp_session(conn, monkeypatch):
    monkeypatch.setenv("HAIR_WORKER_MODE", "external")  # 기록만 — 아래에서 직접 실행한다
    seen = []

    def probe(*_args, **_kwargs):
        seen.append(tool_calling._MCP_STACK.get())

    monkeypatch.setitem(job_queue.KINDS, "test.mcp_probe", "unused:probe")
    monkeypatch.setattr(job_queue, "_resolve", lambda _kind: probe)
    job_id = job_queue.enqueue(conn, "test.mcp_probe")
    job_queue.run_job(conn, job_id, "test-worker", reraise=True)
    assert seen and seen[0] is not None
    assert tool_calling._MCP_STACK.get() is None  # 작업이 끝나면 닫힌다
