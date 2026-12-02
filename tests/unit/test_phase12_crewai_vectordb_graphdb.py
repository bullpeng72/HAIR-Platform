"""Phase 12 — 실제 CrewAI 연동 + VectorDB/GraphDB 기반 Agent 구현
(사용자 요청, 2026-09-26, "실제 구현해줘").

**비용/네트워크 발생 방지(중요)**: 이 세션에서 CrewAI 검증 중 실제로 한 번
비용이 발생하는 사고가 있었다 — `crewai.LLM.call`을 patch해도 CrewAI 내부
재시도 로직이 그걸 우회해 실제 OpenAI로 새어나갔다(mock.called=False인데도
진짜 응답이 왔다). 안전하게 검증되는 유일한 경계는 **`crewai.Crew.kickoff`
그 자체**다 — 이 아래(LLM.call 등)는 절대 patch 대상으로 삼지 않는다. 이
파일의 모든 CrewAI 테스트는 `patch("crewai.Crew.kickoff", ...)`만 쓴다.
임베딩(OpenAI)도 마찬가지로 `openai.OpenAI` 클라이언트 자체를 mock한다.
"""

from __future__ import annotations

import json
from typing import ClassVar
from unittest.mock import MagicMock, patch

import pytest

from tests.unit.team_engine_fake import fake_engine  # 팀·크루 = 직접 호출 엔진(2026-12-02, #14 E2)

from hair_platform import (
    agent_runtime,
    documents,
    graphquery,
    vectorstore,
)


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


# ---------- crew_runtime: 단일 Agent 생성 ----------


# ---------- crew_runtime: 다중 Agent 협업 ----------


def _make_two_active_agents(conn):
    ids = []
    for role, skills in [("기획자", ["요구사항정의"]), ("분석가", ["요구사항분석"])]:
        cur = conn.execute(
            "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, ?, 'active')",
            (role, f'["{skills[0]}"]'),
        )
        ids.append(cur.lastrowid)
    conn.commit()
    return ids


def test_gc199_crew_run_endpoint_exposes_gate_scores(client_and_conn):
    """API 응답(`POST /api/crew/run`)에도 gate_scores/tcr이 그대로
    전달돼야 한다 — `run_crew_endpoint`가 `run_crew()`의 반환 dict를 그대로
    돌려주므로 엔드포인트 코드 변경 없이도 통과해야 한다."""
    client, conn = client_and_conn
    agent1, agent2 = _make_two_active_agents(conn)
    _login(client, "manager1", "managerpass")

    with fake_engine(["산출물1", "산출물2"]):
        resp = client.post(
            "/api/crew/run",
            json={
                "agent_ids": [agent1, agent2],
                "task_descriptions": ["a", "b"],
                "provider": "openai",
            },
        )
    assert resp.status_code == 201
    body = resp.json()
    assert set(body["gate_scores"].keys()) == {"A", "B", "C", "D", "E", "F", "G"}
    assert "tcr" in body


# ---------- hierarchical_with_manager — 위임 결과 합성(사용자 요청,
# 2026-11-04, "파이프라인 '구현' 단계가 위임 계획만 저장하고 실제 코드를
# 합성 안 함" 버그 수정 — 로드러너 게임 데모에서 실측) ----------


def test_gc82_crew_run_endpoint_rbac_and_errors(client_and_conn):
    client, conn = client_and_conn
    agent1, agent2 = _make_two_active_agents(conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        "/api/crew/run",
        json={"agent_ids": [agent1, agent2], "task_descriptions": ["a", "b"]},
    )
    assert resp.status_code == 403

    _login(client, "manager1", "managerpass")
    resp = client.post(
        "/api/crew/run",
        json={"agent_ids": [agent1], "task_descriptions": ["a", "b"]},
    )
    assert resp.status_code == 400

    with fake_engine(["산출물1", "산출물2"]):
        resp = client.post(
            "/api/crew/run",
            json={
                "agent_ids": [agent1, agent2],
                "task_descriptions": ["a", "b"],
                "provider": "openai",
            },
        )
    assert resp.status_code == 201
    assert resp.json()["final_output"] == "산출물2"  # 순차 릴레이 — 마지막 참여자 결과가 최종(2026-12-02, #14 E2)


# ---------- crew_runtime: CrewAI 기능 적용 리뷰에서 발견한 버그 수정
# (사용자 요청, 2026-09-27, "crewai 기능을 적절히 적용되었는지 분석해줘") ----------


# ---------- crew_runtime: MCP 연동(사용자 요청 2026-09-27,
# "crewai-tools의 MCPServerAdapter... 참조해 mcp 기능을 구현해줘") ----------


def _fake_tool(name="웹검색"):
    """`crewai.tools.BaseTool`을 실제로 상속한 가짜 MCP 도구 — CrewAI의
    `Agent.tools: list[BaseTool]`는 pydantic이 타입을 검증하므로 아무
    객체나 넣으면 Agent 생성 자체가 실패한다(실측 확인)."""
    from crewai.tools import BaseTool

    class _Tool(BaseTool):
        def _run(self, **kwargs):
            return "ok"

    return _Tool(name=name, description="테스트용 가짜 MCP 도구")


class _FakeMCPServerAdapter:
    """`crewai_tools.MCPServerAdapter`의 안전한 mock 경계 — 실제 클래스는
    생성 시점에 진짜 네트워크/프로세스 접속을 시도하므로(`connect_timeout`
    기본 30초), 접속 가능한 MCP 서버가 없는 이 환경에서는 이 클래스 자체를
    patch하는 것이 유일하게 안전한 방법이다(`crewai.Crew.kickoff`를 patch
    하는 것과 같은 정신)."""

    calls: ClassVar[list[dict]] = []

    def __init__(self, serverparams, *tool_names, connect_timeout=30):
        self.serverparams = serverparams
        self.tool_names = tool_names
        self.stopped = False
        _FakeMCPServerAdapter.calls.append(
            {"serverparams": serverparams, "tool_names": tool_names}
        )

    def __enter__(self):
        return [_fake_tool()]

    def __exit__(self, *exc):
        self.stopped = True
        return False


def _fake_connect_tools(stack, cfg):
    """MCP 접속 경계(2026-12-02, #14 E1 — 이제 공식 SDK `mcp_client.connect_tools`)를 바꿔 끼운다. 예전 어댑터 가짜와 같은
    기록(`serverparams`)을 남겨 아래 검증을 그대로 쓴다."""
    _FakeMCPServerAdapter.calls.append(
        {"serverparams": {k: cfg[k] for k in ("url", "transport") if k in cfg} or cfg, "tool_names": tuple(cfg.get("tool_names") or [])}
    )
    return [_fake_tool()]


def test_gc105_agent_model_config_endpoint_persists_mcp_servers(client_and_conn):
    """`PATCH /api/agent-pool/{id}/model`로 저장한 mcp_servers가 실제로
    DB에 남고, mcp_servers를 아예 안 보내면(None) 기존 설정을 보존하는지
    확인한다(부분 갱신 계약)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    (agent1,) = _make_two_active_agents(conn)[:1]

    resp = client.patch(
        f"/api/agent-pool/{agent1}/model",
        json={
            "provider": "openai",
            "mcp_servers": [{"url": "http://localhost:9999/mcp", "transport": "sse"}],
        },
    )
    assert resp.status_code == 200

    row = conn.execute(
        "SELECT mcp_servers FROM agent_pool WHERE id = ?", (agent1,)
    ).fetchone()
    saved = json.loads(row["mcp_servers"])
    assert len(saved) == 1
    assert saved[0]["url"] == "http://localhost:9999/mcp"

    # mcp_servers를 안 보내면 기존 설정이 그대로 보존돼야 한다(부분 갱신).
    resp = client.patch(
        f"/api/agent-pool/{agent1}/model", json={"provider": "anthropic"}
    )
    assert resp.status_code == 200
    row = conn.execute(
        "SELECT mcp_servers FROM agent_pool WHERE id = ?", (agent1,)
    ).fetchone()
    assert json.loads(row["mcp_servers"]) == saved


# ---------- crew_runtime: CrewAI 개념 활용도 감사(사용자 요청, 2026-09-27,
# "CrewAI 기능/개념을 제대로 활용하도록 구현되어 있는지 확인해줘") ----------


# ---------- vectorstore(VectorDB 내부지식검색 Agent) ----------


def _fake_openai_embeddings(vectors: dict[str, list[float]]):
    """텍스트별 고정 벡터를 돌려주는 가짜 OpenAI 임베딩 클라이언트."""

    def _create(model, input):
        vec = vectors.get(input, [0.0, 0.0, 0.0])
        item = MagicMock()
        item.embedding = vec
        resp = MagicMock()
        resp.data = [item]
        return resp

    client = MagicMock()
    client.embeddings.create.side_effect = _create
    return client


def test_gc83_vectorstore_index_and_search_ranks_by_cosine_similarity(client_and_conn):
    _client, conn = client_and_conn
    fake_client = _fake_openai_embeddings(
        {
            "파이썬 백엔드 설계 문서": [1.0, 0.0, 0.0],
            "프론트엔드 UI 문서": [0.0, 1.0, 0.0],
            "백엔드 아키텍처가 궁금해": [0.9, 0.1, 0.0],
        }
    )
    with patch("openai.OpenAI", return_value=fake_client):
        vectorstore.index_text(conn, None, "파이썬 백엔드 설계 문서", provider="openai")
        vectorstore.index_text(conn, None, "프론트엔드 UI 문서", provider="openai")
        hits = vectorstore.search(
            conn, "백엔드 아키텍처가 궁금해", top_k=1, provider="openai"
        )

    assert len(hits) == 1
    assert hits[0]["text"] == "파이썬 백엔드 설계 문서"
    assert fake_client.embeddings.create.call_count == 3


def test_gc84_vectorstore_ignores_embeddings_from_different_model():
    conn = __import__("sqlite3").connect(":memory:")
    conn.row_factory = __import__("sqlite3").Row
    from hair_platform import db

    db.init_schema(conn)
    conn.execute(
        "INSERT INTO knowledge_chunks "
        "(source_agent_id, text, embedding, embedding_provider, embedding_model) "
        "VALUES (NULL, 'x', '[1.0, 0.0]', 'openai', 'text-embedding-old')"
    )
    conn.commit()
    fake_client = _fake_openai_embeddings({"query": [1.0, 0.0]})
    with patch("openai.OpenAI", return_value=fake_client):
        hits = vectorstore.search(conn, "query", provider="openai")
    assert hits == []  # 다른 임베딩 모델의 벡터와는 비교하지 않는다


def test_gc85_embed_text_rejects_non_openai_provider():
    with pytest.raises(ValueError):
        vectorstore.embed_text("텍스트", provider="anthropic")


def test_gc87_truncate_for_embedding_leaves_short_text_untouched():
    short = "짧은 텍스트"
    assert vectorstore._truncate_for_embedding(short, "text-embedding-3-small") == short


def test_gc87_truncate_for_embedding_caps_long_text_to_the_tail():
    limit = vectorstore._MAX_EMBED_CHARS_BY_MODEL["text-embedding-3-small"]
    long_text = "가" * (limit + 500)
    truncated = vectorstore._truncate_for_embedding(long_text, "text-embedding-3-small")
    assert len(truncated) == limit
    assert truncated == long_text[-limit:]


def test_gc87_truncate_for_embedding_uses_shorter_limit_for_mxbai():
    """실측으로 발견(2026-10-26, "mxbai-embed-large:latest로 맞춰줘") —
    mxbai-embed-large는 BERT 계열이라 컨텍스트가 512토큰뿐이다
    (text-embedding-3-small/nomic-embed-text의 8192토큰 대비 16분의 1).
    모델별로 다른 한도를 적용해야 한다."""
    limit = vectorstore._MAX_EMBED_CHARS_BY_MODEL["mxbai-embed-large:latest"]
    assert limit < vectorstore._MAX_EMBED_CHARS_BY_MODEL["text-embedding-3-small"]
    long_text = "가" * (limit + 100)
    truncated = vectorstore._truncate_for_embedding(
        long_text, "mxbai-embed-large:latest"
    )
    assert len(truncated) == limit


def test_gc87_embed_text_sends_truncated_input_to_openai():
    """사용자 보고(2026-10-14, "Error code: 400 - ... maximum context
    length is 8192 tokens") 재현 — 대화 transcript처럼 아주 긴 텍스트를
    그대로 넘겨도 실제 API 호출에는 잘린 입력만 전달돼야 한다."""
    captured = {}

    def _create(model, input):
        captured["input"] = input
        item = MagicMock()
        item.embedding = [0.1, 0.2]
        resp = MagicMock()
        resp.data = [item]
        return resp

    client = MagicMock()
    client.embeddings.create.side_effect = _create

    limit = vectorstore._MAX_EMBED_CHARS_BY_MODEL["text-embedding-3-small"]
    huge_text = "질문입니다 " * 3000  # limit(6000)보다 한참 긺
    assert len(huge_text) > limit
    with patch("openai.OpenAI", return_value=client):
        vectorstore.embed_text(huge_text, provider="openai")

    assert len(captured["input"]) == limit
    assert captured["input"] == huge_text[-limit:]


# ---------- graphquery(GraphDB 관계분석 Agent) + 성과 데이터 경계 ----------


def test_gc86_graphquery_never_selects_performance_columns():
    """경계를 소스 레벨에서 강제한다 — 실제 SQL 쿼리 문자열만 검사한다
    (docstring 설명 문구에 컬럼명이 언급되는 것과는 별개로, 진짜 SELECT
    구문에 성과 컬럼이 들어가면 이 테스트가 잡는다)."""
    import inspect
    import re

    source = inspect.getsource(graphquery)
    sql_snippets = re.findall(r'conn\.execute\(\s*"([^"]*(?:"\s*"[^"]*)*)"', source)
    assert sql_snippets, "SQL 쿼리를 하나도 못 찾았습니다 — 정규식을 다시 확인하세요"
    for sql in sql_snippets:
        assert "performance_score" not in sql
        assert "performance_consent" not in sql


def test_gc87_manager_chain_and_direct_reports(client_and_conn):
    client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    manager_id = conn.execute(
        "SELECT id FROM users WHERE username = 'manager1'"
    ).fetchone()["id"]
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (admin_id, manager_id))
    conn.commit()

    chain = graphquery.manager_chain(conn, manager_id)
    assert chain == [{"id": admin_id, "username": "admin1"}]

    reports = graphquery.direct_reports(conn, admin_id)
    assert reports == [{"id": manager_id, "username": "manager1"}]
    _client = client  # 픽스처 사용 흔적(사용하지 않으면 unused 경고)


def test_gc88_task_assignment_owner_and_context_for_prompt(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    resp = client.post("/api/briefs", json={"raw_text": "백엔드 개발자 1명"})
    brief_id = resp.json()["id"]
    resp = client.post(
        f"/api/briefs/{brief_id}/tasks",
        json={"tasks": [{"role_name": "백엔드 개발자", "required_skills": ["python"]}]},
    )
    task_id = resp.json()["tasks"][0]["id"]
    resp = client.post(
        "/api/human-pool",
        json={"name": "김하니", "role": "백엔드 개발자", "skill_tags": ["python"]},
    )
    human_id = resp.json()["id"]
    resp = client.post(
        f"/api/tasks/{task_id}/assignments",
        json={"resource_type": "human", "resource_id": human_id},
    )
    approval_id = resp.json()["approval_id"]
    _login(client, "admin1", "adminpass")
    client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})

    owner = graphquery.task_assignment_owner(conn, task_id)
    assert owner is not None  # 승인 직후라 확정 배정이 있어야 한다
    assert owner["resource_type"] == "human"
    assert owner["resource_id"] == human_id
    assert owner["requested_by_username"] == "manager1"

    context = graphquery.context_for_prompt(conn)
    assert f"task#{task_id}" in context
    assert "백엔드 개발자" in context


def test_gc89_context_for_prompt_handles_empty_org(client_and_conn):
    _client, conn = client_and_conn
    assert graphquery.context_for_prompt(conn) == "현재 확정된 배정 관계가 없습니다."


# ---------- agent_runtime: RAG/그래프 증강 실행 ----------


def test_gc90_execute_agent_augments_prompt_for_vectordb_role(client_and_conn):
    """(원래 "vectordb"/"내부지식검색" 두 별칭을 같이 넣어 테스트했으나, 자동완성
    중복 정리로 2026-10-06에 "vectordb"가 "내부지식검색"로 통합돼 "내부지식검색" 하나만
    남음.)"""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('내부지식검색 Agent', '[\"내부지식검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.vectorstore.search",
            return_value=[
                {
                    "id": 1,
                    "text": "과거 산출물 A",
                    "source_agent_id": None,
                    "score": 0.9,
                }
            ],
        ) as search_mock,
        patch(
            "hair_platform.llm.call_llm", return_value="검색 결과 기반 답변"
        ) as llm_mock,
    ):
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "결제 모듈 설계 사례 있어?", provider="openai"
        )

    search_mock.assert_called_once()
    assert output == "검색 결과 기반 답변"
    augmented_prompt = llm_mock.call_args[0][3]
    assert "과거 산출물 A" in augmented_prompt
    assert "결제 모듈 설계 사례 있어?" in augmented_prompt


def test_gc91_execute_agent_augments_prompt_for_graphdb_role(client_and_conn):
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('관계분석 Agent', '[\"조직배정관계조회\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with patch("hair_platform.llm.call_llm", return_value="관계 기반 답변") as llm_mock:
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "누가 이 업무를 맡고 있어?", provider="openai"
        )

    assert output == "관계 기반 답변"
    augmented_prompt = llm_mock.call_args[0][3]
    assert "확정된 배정" in augmented_prompt
    assert "누가 이 업무를 맡고 있어?" in augmented_prompt


def test_gc92_execute_agent_does_not_augment_normal_role(client_and_conn):
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('Backend 개발자', '[\"python\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with patch("hair_platform.llm.call_llm", return_value="일반 응답") as llm_mock:
        agent_runtime.execute_agent(
            conn, agent_id, admin_id, "API 만들어줘", provider="openai"
        )
    assert llm_mock.call_args[0][3] == "API 만들어줘"  # 증강 없이 그대로


def test_gc195_execute_agent_augments_prompt_for_realtime_search_role(client_and_conn):
    """사용자 요청(2026-09-29, "도구/스킬 Pool에 외부 자료 검색이 가능한
    API를... 추가해줘") — "실시간웹검색" skill_tags를 가진 Agent는
    vectordb·graphdb와 같은 방식으로 실행 전에
    `websearch.tavily_context_for_prompt()` 결과를 프롬프트에 덧붙여야
    한다. (원래 "외부검색"/Wikipedia로 검증했으나, 사용자 요청
    2026-10-26 "도구/skill에서 동작하지 않는 검색은 삭제해줘"로 지속
    차단된 그 스킬이 빠지면서 "실시간웹검색"/Tavily로 대체됨.)"""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('외부지식 Agent', '[\"실시간웹검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.websearch.tavily_context_for_prompt",
            return_value="실시간 웹 검색 결과(Tavily):\n- 원격근무: 원격근무 설명 (https://x)",
        ) as search_mock,
        patch(
            "hair_platform.llm.call_llm", return_value="외부 자료 기반 답변"
        ) as llm_mock,
    ):
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "원격근무 정책이 뭐야?", provider="openai"
        )

    search_mock.assert_called_once()
    assert output == "외부 자료 기반 답변"
    augmented_prompt = llm_mock.call_args[0][3]
    assert "원격근무 설명" in augmented_prompt
    assert "원격근무 정책이 뭐야?" in augmented_prompt


def test_execute_agent_augments_prompt_for_ai_news_briefing_role(client_and_conn):
    """사용자 요청(2026-11-17, "딥리서치 skill과, AI 빅테크와 AI기반
    개발/일반 업무 혁신 관련 최신(1주일) 뉴스와 인사이트를 제공해 주는
    Skill을 추가해줘") — "AI업계동향브리핑" skill_tags를 가진 Agent는
    `websearch.tavily_news_context_for_prompt()`(일반 검색이 아니라
    뉴스 전용 — 최신성 보장) 결과를 프롬프트에 덧붙여야 한다."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('AI 동향 브리퍼', '[\"AI업계동향브리핑\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.websearch.tavily_news_context_for_prompt",
            return_value="최근 7일 뉴스 검색 결과(Tavily):\n- OpenAI 신모델 발표: ... (https://x)",
        ) as news_mock,
        patch(
            "hair_platform.llm.call_llm", return_value="이번 주 AI 업계 브리핑"
        ) as llm_mock,
    ):
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "이번주 AI 업계 소식 알려줘", provider="openai"
        )

    news_mock.assert_called_once()
    assert output == "이번 주 AI 업계 브리핑"
    augmented_prompt = llm_mock.call_args[0][3]
    assert "OpenAI 신모델 발표" in augmented_prompt
    assert "이번주 AI 업계 소식 알려줘" in augmented_prompt


def test_gc_retrieve_context_queries_all_matching_native_tools_not_just_first(
    client_and_conn,
):
    """실측으로 발견한 버그(2026-10-26, "외부 자료 조사가 에이전트...
    외부 검색 기능이 있는지 확인해줘") — `retrieve_context()`가 예전엔
    `if vectordb_search: ...return` → `if graphdb_query: ...return` →
    `if web_search: ...return` 순서의 if-체인이라, native 스킬을 2개
    이상 가진 Agent는 먼저 매칭되는 하나(rag)만 쓰고 나머지(당시
    외부검색/Wikipedia)는 vectordb 히트 여부와 무관하게 전혀 조회하지
    않았다. "외부검색"은 이후(2026-10-26, "도구/skill에서 동작하지 않는
    검색은 삭제해줘") 지속적인 Wikimedia IP 차단으로 "실시간웹검색"
    (Tavily)으로 대체됐지만, 이 테스트가 검증하는 "if-체인이 아니라
    매칭되는 native 스킬을 전부 조회하는지"라는 메커니즘 자체는 그대로
    유효하다 — rag+실시간웹검색을 같이 가진 Agent가 vectordb 히트
    여부와 무관하게 실시간 웹 검색도 함께 조회하는지 확인한다."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('외부 자료 조사가', '[\"실시간웹검색\", \"내부지식검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    for vectordb_hits in ([{"id": 1, "text": "과거산출물"}], []):
        with (
            patch(
                "hair_platform.vectorstore.search", return_value=vectordb_hits
            ) as vs_mock,
            patch(
                "hair_platform.websearch.tavily_context_for_prompt",
                return_value="실시간 웹 검색 결과(Tavily):\n- 원격근무: 원격근무 설명 (https://x)",
            ) as search_mock,
            patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock,
        ):
            agent_runtime.execute_agent(
                conn, agent_id, admin_id, "원격근무 정책이 뭐야?", provider="openai"
            )

        assert vs_mock.called  # vectordb(rag)도 여전히 조회된다
        search_mock.assert_called_once()  # tavily_search(실시간웹검색)도 같이 조회된다
        augmented_prompt = llm_mock.call_args[0][3]
        assert "원격근무 설명" in augmented_prompt


def test_gc_retrieve_context_exposes_vectordb_chunk_id_for_citation(client_and_conn):
    """사용자 요청(2026-11-17, "웹검색, 딥리서치, RAG 등 조사 관련
    skill의 경우 출처를 반드시 명시하도록 해줘") — "출처를 밝히라"고
    스킬 제약사항에 적어도, 인용할 구체적인 식별자 자체가 프롬프트에
    없으면 LLM이 지어낼 수밖에 없다. 청크 `id`를 텍스트에 노출해 실제
    인용이 가능하게 한다."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('내부지식검색가', '[\"내부지식검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.vectorstore.search",
            return_value=[{"id": 42, "text": "과거 산출물 내용", "source_agent_id": None, "score": 0.9}],
        ),
        patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock,
    ):
        agent_runtime.execute_agent(
            conn, agent_id, admin_id, "질문", provider="openai"
        )

    augmented_prompt = llm_mock.call_args[0][3]
    assert "[청크#42]" in augmented_prompt


def test_gc_retrieve_context_reports_vectordb_zero_hits_explicitly(client_and_conn):
    """사용자 요청(2026-11-17, "Human Agency Scale... 단발 경로는 검색
    결과가 부족해도 다시 찾아보지 못한다는 한계를 최소한 투명하게라도
    드러내야 한다" → "구현 시작") — 전엔 VectorDB가 0건이면 섹션 자체를
    조용히 생략해, LLM이 "검색을 안 해봤다"와 "검색했는데 없었다"를
    구분할 수 없었다(graphdb/Tavily는 이미 이 구분을 지킴 — 이 비대칭을
    없앤다)."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('내부지식검색가', '[\"내부지식검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch("hair_platform.vectorstore.search", return_value=[]),
        patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock,
    ):
        agent_runtime.execute_agent(
            conn, agent_id, admin_id, "아무 질문", provider="openai"
        )

    augmented_prompt = llm_mock.call_args[0][3]
    assert "VectorDB에서 관련된 과거 산출물을 찾지 못했습니다." in augmented_prompt


def test_gc_retrieve_context_survives_vectordb_embedding_failure(client_and_conn):
    """실측으로 재현한 크래시(2026-10-26, "외부 자료 조사가" Agent가
    대화창 `@멘션`에서 "Error code: 401 - ... Missing credentials"로
    전체 실행이 죽음) — `vectorstore.search()`(임베딩 API 호출, OpenAI
    키 누락·quota·일시 장애로 실패할 수 있음)가 예외를 올려도 Agent의
    나머지 응답(여기선 실시간웹검색 결과)까지 전부 날아가면 안 된다 —
    websearch.py가 이미 지키는 "검색 실패가 전체 실행을 막으면 안
    된다" 원칙을 vectordb에도 적용한다."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('외부 자료 조사가', '[\"실시간웹검색\", \"내부지식검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.vectorstore.search",
            side_effect=RuntimeError(
                "Error code: 401 - {'error': {'message': 'Your API key has "
                "been invalidated.'}}"
            ),
        ),
        patch(
            "hair_platform.websearch.tavily_context_for_prompt",
            return_value="실시간 웹 검색 결과(Tavily):\n- 원격근무: 원격근무 설명 (https://x)",
        ),
        patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock,
    ):
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "원격근무 정책이 뭐야?", provider="openai"
        )

    assert output == "답변"  # 전체 실행이 죽지 않고 끝까지 완료된다
    augmented_prompt = llm_mock.call_args[0][3]
    assert "원격근무 설명" in augmented_prompt  # 실시간웹검색 결과는 그대로 살아있다


def test_gc_retrieve_context_includes_tavily_realtime_search_in_conversation_path(
    client_and_conn,
):
    """사용자 요청(2026-10-26, "대화에서 외부 검색이 가능한 방법을
    제안해줘") — "일반웹검색"(Parallel MCP)은 대화창(도구 호출 루프
    없는 단일 실행 경로)에서 구조적으로 호출이 안 됐다. "실시간웹검색"
    (Tavily, 네이티브 함수)은 같은 경로에서도 정적 주입으로 동작해야
    한다."""
    _client, conn = client_and_conn
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "('외부 자료 조사가', '[\"실시간웹검색\"]', 'active')"
    )
    agent_id = cur.lastrowid
    conn.commit()

    with (
        patch(
            "hair_platform.websearch.tavily_context_for_prompt",
            return_value="실시간 웹 검색 결과(Tavily):\n- T3Q: 데이터 분석 기업 (https://t3q.example)",
        ) as tavily_mock,
        patch("hair_platform.llm.call_llm", return_value="답변") as llm_mock,
    ):
        agent_runtime.execute_agent(
            conn, agent_id, admin_id, "T3Q 한국 기업 실시간 검색", provider="openai"
        )

    tavily_mock.assert_called_once_with("T3Q 한국 기업 실시간 검색")
    augmented_prompt = llm_mock.call_args[0][3]
    assert "T3Q: 데이터 분석 기업" in augmented_prompt


# ---------- index-knowledge ----------
# gc93/gc94(Agent `last_output` 즉시 색인 엔드포인트)는 2026-11-20 지식베이스
# 등록 체계 개편으로 엔드포인트와 함께 삭제했다 — 결재 없는 입구가 다시
# 생기지 않는지는 `test_phase81_knowledge_submissions.py`가 검증한다.


# ---------- Admin "지식 베이스" 탭(2026-10-26, "공통의 지식을 관리하기
# 위해 Admin에 VectorDB, GraphDB 관리 기능을 추가해줘") ----------


def _admin_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[
        "id"
    ]


def _fake_embed(text, provider=None, model=None):
    return (provider or "openai", model or "text-embedding-3-small", [0.1, 0.2, 0.3])


def test_gc95_list_chunks_paginates_and_joins_source_labels(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    agent_cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status, last_output) VALUES "
        "('기획자', '[]', 'active', '기획서')"
    )
    agent_id = agent_cur.lastrowid
    conn.commit()

    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        vectorstore.index_text(conn, agent_id, "에이전트 산출물 조각")
        documents.ingest_text(conn, admin_id, "업로드된 텍스트 조각", label="메모")

    page = vectorstore.list_chunks(conn, limit=1, offset=0)
    assert page["total"] == 2
    assert len(page["items"]) == 1
    assert page["items"][0]["text"] == "업로드된 텍스트 조각"  # id DESC
    assert page["items"][0]["source_document_filename"] == "메모"

    page2 = vectorstore.list_chunks(conn, limit=1, offset=1)
    assert page2["items"][0]["text"] == "에이전트 산출물 조각"
    assert page2["items"][0]["source_agent_role_name"] == "기획자"


def test_gc96_delete_chunk_removes_row_and_rejects_missing(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        vectorstore.index_text(conn, None, "지울 조각")
    chunk_id = conn.execute("SELECT id FROM knowledge_chunks").fetchone()["id"]

    vectorstore.delete_chunk(conn, admin_id, chunk_id)
    assert (
        conn.execute(
            "SELECT 1 FROM knowledge_chunks WHERE id = ?", (chunk_id,)
        ).fetchone()
        is None
    )

    with pytest.raises(ValueError, match="chunk_not_found"):
        vectorstore.delete_chunk(conn, admin_id, chunk_id)


def test_gc97_vectorstore_stats_counts_by_model_and_source(client_and_conn):
    _, conn = client_and_conn
    admin_id = _admin_id(conn)
    agent_cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status, last_output) VALUES "
        "('기획자', '[]', 'active', '기획서')"
    )
    agent_id = agent_cur.lastrowid
    conn.commit()

    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        vectorstore.index_text(conn, agent_id, "산출물")
        documents.ingest_text(conn, admin_id, "업로드 텍스트")

    result = vectorstore.stats(conn)
    assert result["total_chunks"] == 2
    assert result["total_characters"] == len("산출물") + len("업로드 텍스트")
    assert result["by_source"]["agent_output"] == 1
    assert result["by_source"]["uploaded_document"] == 1
    assert result["by_source"]["other"] == 0
    assert sum(m["count"] for m in result["by_model"]) == 2


def test_gc98_graphquery_stats_counts_relationships_without_performance_columns(
    client_and_conn,
):
    _client, conn = client_and_conn
    manager_id = conn.execute(
        "SELECT id FROM users WHERE username = 'manager1'"
    ).fetchone()["id"]
    conn.execute(
        "UPDATE users SET manager_id = ? WHERE username = 'member1'", (manager_id,)
    )
    brief_cur = conn.execute(
        "INSERT INTO briefs (raw_text, submitted_by) VALUES ('테스트 브리프', ?)",
        (manager_id,),
    )
    brief_id = brief_cur.lastrowid
    task_cur = conn.execute(
        "INSERT INTO tasks (brief_id, role_name, status) VALUES (?, '개발자', 'queued')",
        (brief_id,),
    )
    task_id = task_cur.lastrowid
    member_id = conn.execute(
        "SELECT id FROM users WHERE username = 'member1'"
    ).fetchone()["id"]
    conn.execute(
        "INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
        "VALUES (?, 'human', ?, ?, 'confirmed')",
        (task_id, member_id, member_id),
    )
    conn.commit()

    result = graphquery.stats(conn)
    assert result["users_with_manager_count"] >= 1
    assert result["distinct_managers_count"] >= 1
    assert result["confirmed_assignments_count"] >= 1
    assert "performance_score" not in str(result)


def test_gc99_knowledge_base_endpoints_require_admin_or_manager(client_and_conn):
    client, conn = client_and_conn
    _admin_id(conn)
    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        vectorstore.index_text(conn, None, "조각")
    chunk_id = conn.execute("SELECT id FROM knowledge_chunks").fetchone()["id"]

    _login(client, "member1", "memberpass")
    assert client.get("/api/knowledge-chunks").status_code == 403
    assert client.get("/api/knowledge-chunks/stats").status_code == 403
    assert client.delete(f"/api/knowledge-chunks/{chunk_id}").status_code == 403
    assert client.get("/api/graph/relationships").status_code == 403
    assert client.get("/api/graph/stats").status_code == 403

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/knowledge-chunks")
    assert resp.status_code == 200, resp.text
    assert resp.json()["total"] >= 1
    assert client.get("/api/knowledge-chunks/stats").status_code == 200
    assert client.get("/api/graph/relationships").status_code == 200
    assert client.get("/api/graph/stats").status_code == 200

    resp = client.delete(f"/api/knowledge-chunks/{chunk_id}")
    assert resp.status_code == 200, resp.text
    assert client.delete(f"/api/knowledge-chunks/{chunk_id}").status_code == 404


def test_gc100_manual_text_endpoint_requires_admin_or_manager_and_rejects_empty(
    client_and_conn,
):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        resp = client.post("/api/documents/text", json={"text": "내용"})
    assert resp.status_code == 403

    _login(client, "admin1", "adminpass")
    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        resp = client.post("/api/documents/text", json={"text": "   "})
    assert resp.status_code == 400

    with patch("hair_platform.vectorstore.embed_text", side_effect=_fake_embed):
        resp = client.post(
            "/api/documents/text", json={"text": "실제 내용", "label": "메모"}
        )
    assert resp.status_code == 201, resp.text
    assert resp.json()["filename"] == "메모"
