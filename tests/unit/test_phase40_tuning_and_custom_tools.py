"""Phase 40 — CrewAI 벤치마크 분석(2026-10-13, "CrewAI... HAIR-Platform에
필요한 기능들을 분석하고 충분히 자유도 높게 지원되고 있는지 분석해줘")에서
"1,2까지 반영하고, 생성된 CrewAI 에이전트를 선택해 Finetuning 하는 기능을
구현해줘, @데코레이터 툴을 추가 생성할 수 있는 기능을 제공해줘"로 이어진
4가지 구현을 검증한다:

1. `max_rpm`/`max_execution_time`(Agent·Crew 동작 안전장치)
2. `Task.guardrail`(Gate A-G 이전 1차 품질 방어선 — 빈/너무 짧은 산출물 차단)
3. "파인튜닝"(사용자 확인: 실제 LLM 재학습이 아니라 CrewAI Agent/LLM
   동작 파라미터 조정) — `PATCH /api/agent-pool/{id}/tuning`
4. `tool_pool.kind='custom_python'` — `@tool` 데코레이터 기반 커스텀
   Tool을 코드 수정 없이 등록(admin 전용 — mcp_stdio와 같은 신뢰 등급)
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import agent_runtime, pool_registry


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _make_active_agent(conn, role_name):
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        (role_name,),
    )
    conn.commit()
    return cur.lastrowid


# ---------- 1) max_rpm/max_execution_time + 3) 파인튜닝 설정 ----------


def test_set_agent_tuning_config_requires_admin_or_manager_and_persists(
    client_and_conn,
):
    client, conn = client_and_conn
    agent_id = _make_active_agent(conn, "백엔드 개발자")

    _login(client, "member1", "memberpass")
    resp = client.patch(f"/api/agent-pool/{agent_id}/tuning", json={"max_iter": 5})
    assert resp.status_code == 403

    _login(client, "manager1", "managerpass")
    resp = client.patch(
        f"/api/agent-pool/{agent_id}/tuning",
        json={
            "max_iter": 5,
            "max_rpm": 10,  # CrewAI 전용이던 설정(2026-12-02 제거) — 보내도 저장되지 않는다
            "max_execution_time": 120,
            "reasoning": True,
            "temperature": 0.3,
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tuning_config"] == {
        "max_iter": 5,
        "max_execution_time": 120,
        "reasoning": True,
        "temperature": 0.3,
    }

    resp = client.get("/api/agent-pool")
    row = next(a for a in resp.json() if a["id"] == agent_id)
    assert row["tuning_config"]["max_iter"] == 5
    assert row["tuning_config"]["temperature"] == 0.3

    # None으로 보낸 필드는 저장에서 빠진다(지정 안 함 = 기본값).
    resp = client.patch(
        f"/api/agent-pool/{agent_id}/tuning", json={"max_iter": None, "temperature": 0.7}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["tuning_config"] == {"temperature": 0.7}


def test_set_agent_tuning_config_404_for_missing_agent(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.patch("/api/agent-pool/999999/tuning", json={"max_iter": 5})
    assert resp.status_code == 404


def _admin_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[
        "id"
    ]


# ---------- 2) Task.guardrail(1차 품질 방어선) ----------


# ---------- 4) custom_python 도구 ----------


def test_create_custom_python_tool_requires_admin(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "커스텀 도구",
            "kind": "custom_python",
            "config": {
                "function_source": "def tool_fn(query: str) -> str:\n    return query"
            },
        },
    )
    assert resp.status_code == 403

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "커스텀 도구",
            "kind": "custom_python",
            "config": {
                "function_source": "def tool_fn(query: str) -> str:\n    return query"
            },
        },
    )
    assert resp.status_code == 201, resp.text


def test_create_custom_python_tool_rejects_invalid_source(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")

    resp = client.post(
        "/api/tool-pool",
        json={"name": "빈 소스", "kind": "custom_python", "config": {}},
    )
    assert resp.status_code == 400

    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "함수명 틀림",
            "kind": "custom_python",
            "config": {
                "function_source": "def other_fn(query: str) -> str:\n    return query"
            },
        },
    )
    assert resp.status_code == 400

    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "문법 오류",
            "kind": "custom_python",
            "config": {
                "function_source": "def tool_fn(query: str) -> str:\n    return query("
            },
        },
    )
    assert resp.status_code == 400


def test_custom_python_tool_executes_via_resolve_pool_tools(client_and_conn):
    """등록한 Python 소스가 skill_pool 매칭을 거쳐 실제로 호출 가능한
    CrewAI Tool로 만들어지고, 그 Tool을 실제로 실행하면(서브프로세스로)
    진짜 결과가 돌아오는지 확인한다(Docker 유무와 무관하게 동작해야
    한다 — 이 테스트 환경엔 Docker가 없다)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "대문자 변환",
            "kind": "custom_python",
            "description": "질의를 대문자로 바꿔 돌려준다",
            "config": {
                "function_source": (
                    "def tool_fn(query: str) -> str:\n" "    return query.upper()\n"
                ),
                "timeout_seconds": 10,
            },
        },
    )
    assert resp.status_code == 201, resp.text
    tool_id = resp.json()["id"]

    resp = client.post(
        "/api/skill-pool",
        json={
            "name": "대문자화",
            "description": "테스트용",
            "default_tool_pool_ids": [tool_id],
            "augmentation_mode": "tool",
        },
    )
    assert resp.status_code == 201, resp.text

    from contextlib import ExitStack

    with ExitStack() as stack:
        tools = pool_registry.resolve_pool_tools(conn, stack, ["대문자화"])
    assert len(tools) == 1
    assert tools[0].run(query="hello") == "HELLO"


def test_custom_python_tool_timeout_returns_error_string_not_exception(
    client_and_conn,
):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/tool-pool",
        json={
            "name": "무한루프",
            "kind": "custom_python",
            "config": {
                "function_source": (
                    "def tool_fn(query: str) -> str:\n"
                    "    while True:\n"
                    "        pass\n"
                ),
                "timeout_seconds": 1,
            },
        },
    )
    tool_id = resp.json()["id"]
    row = conn.execute("SELECT * FROM tool_pool WHERE id = ?", (tool_id,)).fetchone()
    tool = pool_registry._custom_python_tool(row)
    output = tool.run(query="x")
    assert "오류" in output or "시간 초과" in output or "sandbox timeout" in output


# ---------- 고급 에이전트 관리(2026-10-20, "CrewAI 에이전트... role,
# goal, backstory, tool... 상세조정하고 수정하기 위한 고급 에이전트 관리
# 기능을 기획해줘") — goal/backstory/expected_output ----------


def test_set_agent_persona_404_for_missing_agent(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.patch("/api/agent-pool/999999/persona", json={"goal": "x"})
    assert resp.status_code == 404


def test_execute_agent_honors_stored_expected_output(client_and_conn):
    """사용자 요청(2026-10-26, "프레젠테이션 자료 작성자의 최종 결과를
    HTML 형태로 생성되도록 개선해줘") 재발 방지 — `agent_pool.
    expected_output`은 지금까지 `crew_runtime.py`의 실제 Crew 실행
    (Task.expected_output)에서만 반영되고, 대화창 `@멘션`/"LLM으로
    도와줘"급 단발 호출(`agent_runtime.execute_agent()`)에서는 완전히
    무시됐다 — admin이 persona 화면에서 저장한 형식 지시가 @멘션으로
    부르면 전혀 안 먹혀 Crew 실행과 결과 형식이 달라지는 비일관이
    있었다. 이제 단발 호출에서도 반영돼야 한다."""
    _client, conn = client_and_conn
    agent_id = _make_active_agent(conn, "프레젠테이션 자료 작성자")
    admin_id = _admin_id(conn)
    agent_runtime.set_persona(
        conn,
        agent_id,
        admin_id,
        expected_output=(
            "완전한 HTML 문서(<!DOCTYPE html>부터 </html>까지, 인라인 "
            "<style>만 사용, 외부 리소스 참조 금지)로 작성하세요."
        ),
    )

    with patch(
        "hair_platform.llm.call_llm", return_value="<!DOCTYPE html>..."
    ) as llm_mock:
        agent_runtime.execute_agent(
            conn, agent_id, admin_id, "발표자료 만들어줘", provider="openai"
        )

    system_prompt = llm_mock.call_args[0][2]
    assert "완전한 HTML 문서" in system_prompt

    # 대조군 — expected_output을 설정 안 한 Agent는 기존처럼 영향이 없다.
    other_id = _make_active_agent(conn, "다른 역할")
    with patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock2:
        agent_runtime.execute_agent(
            conn, other_id, admin_id, "아무거나", provider="openai"
        )
    assert "기대 산출물 형식" not in llm_mock2.call_args[0][2]


# ---------- Agent 직접 생성(2026-10-21, CrewAI Studio UI 참조) ----------


def test_create_agent_directly_persists_fields_and_starts_pending_onboarding(
    client_and_conn,
):
    _client, conn = client_and_conn
    from hair_platform import agent_runtime

    admin_id = _admin_id(conn)
    agent_id = agent_runtime.create_agent_directly(
        conn,
        admin_id,
        "  보안 전문가  ",
        ["security", "pentest"],
        goal="취약점을 찾아낸다.",
        backstory="10년차 보안 엔지니어.",
        expected_output="취약점 리포트",
    )
    row = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    assert row["role_name"] == "보안 전문가"  # strip됨
    assert json.loads(row["skill_tags"]) == ["security", "pentest"]
    assert row["goal"] == "취약점을 찾아낸다."
    assert row["backstory"] == "10년차 보안 엔지니어."
    assert row["expected_output"] == "취약점 리포트"
    assert row["status"] == "pending_onboarding"
    assert row["framework"] == "manual"
    # 추론 최적값·표준 보안 시나리오 사전 셋팅(2026-12-23, 사용자 요청 "신규 에이전트 생성 시 설정 작업 진행")
    from hair_platform import agent_tests

    assert json.loads(row["tuning_config"] or "{}")  # 비어 있지 않다 — classify_role() 추천이 들어갔다
    cases = agent_tests.list_cases(conn, agent_id)
    assert len(cases) == len(agent_tests.STANDARD_SECURITY_CASES)
    assert all(c["category"] == "security" for c in cases)


def test_create_agent_directly_rejects_empty_role_name(client_and_conn):
    _client, conn = client_and_conn
    from hair_platform import agent_runtime

    admin_id = _admin_id(conn)
    with pytest.raises(ValueError, match="empty_role_name"):
        agent_runtime.create_agent_directly(conn, admin_id, "   ", [])


def test_create_agent_direct_endpoint_requires_admin_or_manager(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    resp = client.post("/api/agent-pool", json={"role_name": "테스터"})
    assert resp.status_code == 403, resp.text


def test_create_agent_direct_endpoint_rejects_blank_role_name(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    resp = client.post("/api/agent-pool", json={"role_name": "   "})
    assert resp.status_code == 400, resp.text


def test_create_agent_direct_endpoint_happy_path_then_onboardable(client_and_conn):
    """직접 생성 → pending_onboarding → 기존 온보딩 승인 엔드포인트로
    active 전환까지 — 기존 상태 머신과의 통합 확인."""
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    resp = client.post(
        "/api/agent-pool",
        json={
            "role_name": "디자이너",
            "skill_tags": ["figma"],
            "goal": "일관된 디자인 시스템을 유지한다.",
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["role_name"] == "디자이너"
    assert body["status"] == "pending_onboarding"
    agent_id = body["id"]

    resp = client.get("/api/agent-pool")
    row = next(a for a in resp.json() if a["id"] == agent_id)
    assert row["status"] == "pending_onboarding"
    assert row["skill_tags"] == ["figma"]
    assert row["goal"] == "일관된 디자인 시스템을 유지한다."

    # manager는 온보딩 승인을 못 한다(admin 전용) — 기존 제약 그대로.
    resp = client.post(f"/api/agent-pool/{agent_id}/onboard")
    assert resp.status_code == 403, resp.text

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/agent-pool/{agent_id}/onboard", json={"reason": "표준 보안 체크리스트로 점검"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "active"
