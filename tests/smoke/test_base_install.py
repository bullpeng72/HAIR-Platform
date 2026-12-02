"""기본 설치(extra 없이 `pip install hair-platform`) 점검(2026-12-02, 의존성 설치 옵션 점검).

실측: 도구가 모두 `crewai.tools`로 만들어져, CrewAI 없는 기본 설치에서 "데이터분석" 스킬 답이 `ModuleNotFoundError`로 실패했다
(`tool_shim`으로 고침). CI의 "Base install" 잡이 extra 없이 설치한 환경에서 이 파일만 돌린다 — 전체 설치 환경에서도 통과한다.
"""

from __future__ import annotations

import importlib.util

from hair_platform import db, tool_calling


def test_app_and_pipeline_engine_import_without_extras():
    from hair_platform import app, execution_graph  # noqa: F401 — LangGraph는 기본 의존성

    assert importlib.util.find_spec("langgraph") is not None


def test_skill_tools_resolve_and_run(tmp_path):
    conn = db.get_connection(str(tmp_path / "base.db"))
    db.init_schema(conn)
    tools = tool_calling.resolve_callable_tools(conn, ["데이터분석"])
    assert tools, "데이터분석 스킬의 계산 도구가 만들어지지 않았다"
    schema = tool_calling.tool_schema_openai(tools[0])
    assert schema["function"]["name"] and schema["function"]["parameters"]["type"] == "object"
    conn.close()
