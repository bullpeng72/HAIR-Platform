"""MCP 도구를 공식 `mcp` SDK로 직접(2026-12-02, #14 E1 — 에이전트 실행엔진 단일화). 예전엔 CrewAI의 MCP 어댑터로만 접속해
MCP에 CrewAI 묶음이 필요했다. 테스트용 stdio 서버(`tests/fixtures/mcp_echo_server.py`)를 하위 프로세스로 띄워 실제로 접속한다."""

from __future__ import annotations

import contextlib
import pathlib
import sys

import pytest

pytest.importorskip("mcp")

from hair_platform import mcp_client, pool_registry, tool_calling, tool_shim  # noqa: E402

SERVER = {"command": sys.executable, "args": [str(pathlib.Path(__file__).resolve().parents[1] / "fixtures/mcp_echo_server.py")]}


def test_connect_list_and_call_through_the_direct_path():
    with contextlib.ExitStack() as stack:
        tools = {t.name: t for t in pool_registry.connect_mcp_tools(stack, SERVER)}
        assert {"add", "fail"} <= set(tools)
        schema = tool_calling._parameters(tools["add"])
        assert set(schema["properties"]) == {"a", "b"} and schema["properties"]["a"]["type"] == "integer"
        assert tool_calling.run_tool(tools, "add", {"a": 2, "b": 40}).endswith("42")
        assert "오류" in tool_calling.run_tool(tools, "fail", {"reason": "일부러"})


def test_tool_names_filter_and_simple_tool():
    with contextlib.ExitStack() as stack:
        tools = pool_registry.connect_mcp_tools(stack, {**SERVER, "tool_names": ["add"]})
        assert [t.name for t in tools] == ["add"]  # tool_names로 고른 것만
        assert isinstance(tools[0], tool_shim.SimpleTool) and tools[0].run(a=1, b=1) == "2"


def test_connection_failure_is_a_clear_error():
    with contextlib.ExitStack() as stack, pytest.raises(mcp_client.McpConnectionError):
        mcp_client.connect_tools(stack, {"command": sys.executable, "args": ["-c", "import sys; sys.exit(3)"]})


def test_no_module_uses_the_crewai_mcp_adapter():
    src = pathlib.Path(pool_registry.__file__).parent
    assert [f.name for f in src.glob("*.py") if "import MCPServerAdapter" in f.read_text()] == []
