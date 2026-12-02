"""도구 만들기(`tool_shim`) — 직접 호출 엔진이 쓰는 가벼운 도구(2026-12-02, 의존성 설치 옵션 점검 → #14 E3 CrewAI 제거로
하나만 남음). 예전 기본 설치(CrewAI 없음)에서 도구가 깨지던 문제(실측: "데이터분석" 답이 ModuleNotFoundError)의 회귀 방지."""

from __future__ import annotations

from hair_platform import pool_registry, tool_calling, tool_shim


def test_simple_tool_matches_what_the_direct_engine_uses():
    @tool_shim.tool("plus_one")
    def plus_one(query: str) -> str:
        """입력 숫자에 1을 더한다."""
        return str(int(query) + 1)

    assert isinstance(plus_one, tool_shim.SimpleTool)
    assert plus_one.name == "plus_one" and plus_one.run(query="41") == "42"
    schema = tool_calling.tool_schema_openai(plus_one)
    assert schema["function"]["description"] == "입력 숫자에 1을 더한다."
    assert schema["function"]["parameters"]["properties"]["query"]["type"] == "string"


def test_skill_tools_are_simple_tools(client_and_conn):
    _, conn = client_and_conn
    tools = tool_calling.resolve_callable_tools(conn, ["데이터분석"])
    assert tools and all(isinstance(t, tool_shim.SimpleTool) for t in tools)
    calc = next(t for t in tools if pool_registry.CUSTOM_TOOL_INPUT_SCHEMAS.get(t.name))
    assert "compare" in tool_calling._parameters(calc)["properties"]
