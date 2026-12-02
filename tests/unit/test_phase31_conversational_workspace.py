"""Phase 31 — 대화 중심 작업공간(Conversational Workspace)(2026-10-08,
사용자 요청 "현재 방식의
업무 처리는... 유연성이나 Agility가 부족해. 사용자가 로그인하면
기본적으로 대화창이 주어지고, 다른 사용자나 에이전트(에이전트 그룹)을
호출하거나 skill을 사용하여 업무를 수행하는 방식으로... 기존 방식과의
공존(업무 성격에 따라 선택)도 좋아" → 뒤이어 "1인당 대화 여러 개,
Team은 워커별 메시지 각각, skill 조회해 모델에 일을 시킴, 멘션 검색은
조직 전체, ai_auto_reply 기본 켜짐, 로드맵은 전체"로 전부 결정).

`conversations`는 Task 존재 여부와 무관한 독립 엔티티다 —
`linked_task_id`가 NULL이면 로그인 직후 바로 쓰는 "내 대화", 채워지면
특정 Task에 종속된 대화(이전에 노리던 것을 흡수)다. 이 테스트는
세 가지 응답 경로(기본 AI 자동응답/특정 Agent 멘션/특정 Team 멘션)가
서로 독립적으로, 그리고 멘션이 있으면 기본 AI가 끼어들지 않는다는
핵심 규칙을 전부 검증한다. 실제 LLM/CrewAI 호출은 `unittest.mock.patch`
로 대체한다(다른 Phase 테스트 파일들과 같은 관례)."""

from __future__ import annotations

import json
from unittest.mock import patch

from hair_platform import agent_runtime, conversations, db


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _create_outsider(client, username="outsider1"):
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/users",
        json={"username": username, "password": "outsiderpass", "role": "member"},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _make_agent(conn, role_name="테스트 Agent"):
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        (role_name,),
    )
    conn.commit()
    return cur.lastrowid


def _make_team_with_agent(conn, agent_id, team_name="테스트 팀"):
    cur = conn.execute("INSERT INTO teams (name) VALUES (?)", (team_name,))
    conn.commit()
    team_id = cur.lastrowid
    conn.execute(
        "INSERT INTO team_members (team_id, member_type, member_id) VALUES (?, 'agent', ?)",
        (team_id, agent_id),
    )
    conn.commit()
    return team_id


def _make_task(client, task_name="백엔드 개발자"):
    _login(client, "manager1", "managerpass")
    resp = client.post("/api/briefs", json={"raw_text": task_name})
    brief_id = resp.json()["id"]
    resp = client.post(
        f"/api/briefs/{brief_id}/tasks",
        json={"tasks": [{"role_name": task_name, "required_skills": []}]},
    )
    return resp.json()["tasks"][0]["id"]


def _member1_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[
        "id"
    ]


def _make_task_with_member1_participant(client, conn, task_name="백엔드 개발자"):
    """`task_participant_relationship()`은 confirmed 배정 기준이라,
    브리프를 제출/분해한 것만으로는 참가자가 안 된다 — member1을
    실제로 confirmed human 배정해 진짜 참가자로 만든다(다른 Phase
    테스트 파일들과 같은 설정 패턴)."""
    task_id = _make_task(client, task_name)
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "member1의 사람", "role": task_name, "skill_tags": []},
    )
    human_id = resp.json()["id"]
    member1_id = _member1_id(conn)
    client.patch(f"/api/human-pool/{human_id}", json={"user_id": member1_id})

    _login(client, "manager1", "managerpass")
    resp = client.post(
        f"/api/tasks/{task_id}/assignments",
        json={"resource_type": "human", "resource_id": human_id},
    )
    approval_id = resp.json()["approval_id"]
    _login(client, "admin1", "adminpass")
    client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    return task_id


# ---------- 생성/목록/권한 ----------


def test_gc_create_standalone_conversation_auto_adds_creator(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    resp = client.post("/api/conversations", json={"title": "잡담방"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["linked_task_id"] is None
    assert body["ai_auto_reply"] == 1  # 사용자 결정: 기본 켜짐

    resp = client.get(f"/api/conversations/{body['id']}/participants")
    assert resp.status_code == 200, resp.text
    assert len(resp.json()) == 1
    assert resp.json()[0]["participant_type"] == "human"


def test_gc_user_can_have_multiple_conversations(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    client.post("/api/conversations", json={"title": "방1"})
    client.post("/api/conversations", json={"title": "방2"})
    resp = client.get("/api/conversations")
    assert resp.status_code == 200, resp.text
    assert len(resp.json()) == 2


def test_gc_non_participant_cannot_view_or_message(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "비공개"}).json()["id"]

    _create_outsider(client)
    _login(client, "outsider1", "outsiderpass")
    resp = client.get(f"/api/conversations/{conv_id}")
    assert resp.status_code == 403, resp.text
    resp = client.post(
        f"/api/conversations/{conv_id}/messages", json={"content": "몰래"}
    )
    assert resp.status_code == 403, resp.text


def test_gc_linked_conversation_requires_task_participation(client_and_conn):
    client, _conn = client_and_conn
    task_id = _make_task(client)
    _create_outsider(client)
    _login(client, "outsider1", "outsiderpass")
    resp = client.post(
        "/api/conversations", json={"title": "업무 대화", "linked_task_id": task_id}
    )
    assert resp.status_code == 403, resp.text


# ---------- 기본 AI 자동응답 ----------


def test_gc_plain_message_triggers_default_ai_when_auto_reply_on(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "AI방"}).json()["id"]

    with patch("hair_platform.llm.call_llm", return_value="안녕하세요!") as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "안녕"}
        )
        assert resp.status_code == 201, resp.text
        assert len(resp.json()["triggered_jobs"]) == 1
        assert resp.json()["triggered_jobs"][0]["trigger_type"] == "auto_reply"
        mock_call.assert_called_once()

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert len(messages) == 2
    assert messages[1]["author_type"] == "agent"
    assert messages[1]["author_id"] == 0  # 예약 sentinel
    assert messages[1]["content"] == "안녕하세요!"


def test_gc_auto_reply_off_means_plain_message_gets_no_response(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "조용한방"}).json()["id"]
    resp = client.patch(
        f"/api/conversations/{conv_id}/ai-auto-reply", json={"enabled": False}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ai_auto_reply"] == 0

    with patch("hair_platform.llm.call_llm") as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "사람끼리"}
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["triggered_jobs"] == []
        mock_call.assert_not_called()


def test_gc_model_settings_are_used_for_default_ai(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "모델방"}).json()["id"]
    resp = client.patch(
        f"/api/conversations/{conv_id}/model",
        json={"provider": "ollama", "model": "qwen3-coder:latest"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["llm_provider"] == "ollama"

    with patch("hair_platform.llm.call_llm", return_value="응답") as mock_call:
        client.post(f"/api/conversations/{conv_id}/messages", json={"content": "안녕"})
        called_provider, called_model = (
            mock_call.call_args[0][0],
            mock_call.call_args[0][1],
        )
        assert called_provider == "ollama"
        assert called_model == "qwen3-coder:latest"


# ---------- Agent 멘션 ----------


def test_gc_agent_mention_suppresses_default_ai(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "멘션방"}).json()["id"]
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )
    assert resp.status_code == 201, resp.text

    with (
        patch(
            "hair_platform.agent_runtime.execute_agent", return_value="에이전트 답변"
        ) as mock_exec,
        patch("hair_platform.llm.call_llm") as mock_default,
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@테스트 Agent 이거 봐줘"},
        )
        assert resp.status_code == 201, resp.text
        jobs = resp.json()["triggered_jobs"]
        assert len(jobs) == 1
        assert jobs[0]["trigger_type"] == "agent_mention"
        mock_exec.assert_called_once()
        mock_default.assert_not_called()  # 기본 AI는 끼어들지 않는다

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[1]["author_type"] == "agent"
    assert messages[1]["author_id"] == agent_id
    assert messages[1]["content"] == "에이전트 답변"


def test_gc_agent_mention_with_custom_python_skill_has_no_warning(
    client_and_conn,
):
    """사용자 요청(2026-11-18, "...Skill, tool 사용 제약을 없애고...
    엔터프라이즈 환경 적용이 가능한 수준의 확실한 개선 방안을 도출해줘"
    개선축 A) 구현 이후 — 단일 Agent 멘션도 "기본 AI"와 똑같이 이제
    provider 네이티브 함수 호출로 custom_python 도구를 실제 호출한다
    (`agent_runtime.execute_agent()` 내부의 `tool_calling.
    resolve_callable_tools()` 호출). 그래서 "구조적 제약" 경고가 더는
    붙지 않아야 한다(`pool_registry.unsupported_realtime_skill_
    names()`가 custom_python을 더는 "불가능"으로 안 봄) — 이 HTTP
    레벨 테스트는 `execute_agent()` 자체를 모킹해 경고 메커니즘만
    검증한다(실제 도구 호출 자체는 아래 `test_execute_agent_with_
    custom_python_skill_calls_real_tool`이 더 낮은 레벨에서 검증)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "(?, '[\"데이터분석\"]', 'active')",
        ("데이터 분석 Agent",),
    )
    conn.commit()
    agent_id = cur.lastrowid

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "멘션방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with patch(
        "hair_platform.agent_runtime.execute_agent", return_value="계산했습니다"
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@데이터 분석 Agent 평균 계산해줘"},
        )
        assert resp.status_code == 201, resp.text

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    content = messages[-1]["content"]
    assert "구조적 제약" not in content
    assert content == "계산했습니다"


def test_execute_agent_with_custom_python_skill_calls_real_tool(client_and_conn):
    """`execute_agent()` 레벨에서 직접 검증 — "데이터분석" 스킬을
    가진 Agent는 `tool_calling.resolve_callable_tools()`로 "수치 데이터
    분석기"를 찾아 `llm.call_llm_with_tools()`에 넘겨야 한다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES "
        "(?, '[\"데이터분석\"]', 'active')",
        ("데이터 분석 Agent",),
    )
    conn.commit()
    agent_id = cur.lastrowid
    admin_id = conn.execute(
        "SELECT id FROM users WHERE username = 'admin1'"
    ).fetchone()["id"]

    with patch(
        "hair_platform.llm.call_llm_with_tools", return_value="평균은 20입니다"
    ) as mock_call, patch("hair_platform.llm.call_llm") as mock_call_no_tools:
        output = agent_runtime.execute_agent(
            conn, agent_id, admin_id, "10, 20, 30의 평균을 계산해줘"
        )

    assert output == "평균은 20입니다"
    mock_call.assert_called_once()
    mock_call_no_tools.assert_not_called()
    tools_arg = mock_call.call_args[0][4]
    assert len(tools_arg) == 1
    analyzer_id = conn.execute(
        "SELECT id FROM tool_pool WHERE name = '수치 데이터 분석기'"
    ).fetchone()[0]
    assert tools_arg[0].name == f"custom_tool_{analyzer_id}"


def test_gc_agent_mention_without_unsupported_skill_has_no_warning(client_and_conn):
    """회귀 가드 — skill_tags가 비어 있거나 native 도구만 쓰는 Agent는
    지금까지처럼 경고 없이 그대로 응답해야 한다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "멘션방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with patch(
        "hair_platform.agent_runtime.execute_agent", return_value="일반 답변"
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@테스트 Agent 이거 봐줘"},
        )
        assert resp.status_code == 201, resp.text

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[-1]["content"] == "일반 답변"


def test_gc_uninvited_agent_mention_warns_in_default_ai_reply(client_and_conn):
    """사용자 보고(2026-10-19, "'기획서 작성자'로 설정했는데 기본 AI
    (openai/gpt-4o-mini)가 대신 응답했다") — 자동완성 드롭다운을 거치지
    않고 `@역할명`을 직접 타이핑하면, 그 Agent가 아직 이 대화의
    참가자가 아닌 한 멘션으로 인식되지 않아 기본 AI가 조용히 대신
    응답했다. 자동 초대는 여전히 하지 않되(기존 안전 설계 유지), 기본
    AI 응답 맨 앞에 "이 이름을 찾았지만 초대가 안 돼 있다"는 경고를
    붙인다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    _make_agent(conn, role_name="기획서 작성자")  # 참가자로 초대하지 않음
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "미초대방"}).json()["id"]

    with patch("hair_platform.llm.call_llm", return_value="기본 AI 응답") as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@기획서 작성자 기획해줘"},
        )
        assert resp.status_code == 201, resp.text
        jobs = resp.json()["triggered_jobs"]
        assert len(jobs) == 1
        assert jobs[0]["trigger_type"] == "auto_reply"  # 멘션으로 인식되지 않음
        mock_call.assert_called_once()

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    reply = messages[1]
    assert reply["author_type"] == "agent"
    assert reply["author_id"] == 0  # 기본 AI sentinel — 실제 Agent 아님
    assert '"@기획서 작성자"' in reply["content"]
    assert "아직 이 대화에 초대되지 않아" in reply["content"]
    assert reply["content"].endswith("기본 AI 응답")


def test_gc_invited_agent_mention_has_no_warning(client_and_conn):
    """반대 사례 — 정상적으로 초대된 뒤 멘션하면 경고 없이 그 Agent가
    직접 응답한다(기본 AI로 새지 않음)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn, role_name="기획서 작성자")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "초대방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with patch(
        "hair_platform.agent_runtime.execute_agent", return_value="기획서 작성자 응답"
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@기획서 작성자 기획해줘"},
        )
        assert resp.json()["triggered_jobs"][0]["trigger_type"] == "agent_mention"

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[1]["author_id"] == agent_id
    assert messages[1]["content"] == "기획서 작성자 응답"  # 경고 없음


def test_gc_skill_selected_with_agent_mention_does_not_also_trigger_default_ai(
    client_and_conn,
):
    """사용자 보고(2026-10-22, 스크린샷 — 스킬을 고른 채로 "@기획서
    작성자"를 멘션해 보냈더니 Agent 응답과 별개로 "기본 AI" job이 하나
    더 떴다) — `skill`이 있으면 멘션 여부와 무관하게 무조건 기본 AI도
    같이 트리거하던 버그. 멘션이 있으면 스킬이 선택돼 있어도 기본 AI를
    더 띄우지 않아야 한다(멘션 대상만 응답)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn, role_name="기획서 작성자")
    conn.execute(
        "INSERT INTO skill_pool (name, description) VALUES ('RAG', '지식베이스 검색')"
    )
    conn.commit()
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with (
        patch(
            "hair_platform.agent_runtime.execute_agent",
            return_value="기획서 작성자 응답",
        ),
        patch("hair_platform.llm.call_llm") as mock_default,
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@기획서 작성자 기획해줘", "skill": "RAG"},
        )
        assert resp.status_code == 201, resp.text
        jobs = resp.json()["triggered_jobs"]
        assert len(jobs) == 1
        assert jobs[0]["trigger_type"] == "agent_mention"
        mock_default.assert_not_called()


def test_gc_mentioning_human_participant_suppresses_default_ai(client_and_conn):
    """버그 재현(사용자 보고, 2026-10-14, "대화 중 Human을 호출했지만
    AI가 자동 응답을 했다") — 사람을 멘션하면 실행할 job은 없지만
    (사람은 트리거 대상이 아니다), 기본 AI 자동응답도 끼어들면 안
    된다. 수정 전엔 `_detect_mentions()`가 사람 참가자를 아예 조회
    대상에서 빼서 `has_mentions=False`로 잘못 판정됐었다."""
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "사람호출방"}).json()[
        "id"
    ]
    manager_id = conn.execute(
        "SELECT id FROM users WHERE username = 'manager1'"
    ).fetchone()["id"]
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "human", "participant_id": manager_id},
    )
    assert resp.status_code == 201, resp.text

    with patch("hair_platform.llm.call_llm") as mock_default:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@manager1 이거 확인해주세요"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["triggered_jobs"] == []
        mock_default.assert_not_called()


def test_gc_self_mention_does_not_suppress_default_ai(client_and_conn):
    """버그 재현(사용자 보고, 2026-10-14, "본인이 본인에게 멘션을 보낼
    수 있는데, 이 기능이 맞는지/필요한지 확인해줘" — 직접 재현해 확인한
    버그) — "@내아이디"가 메시지에 들어가도 실제로 부른 대상은 아무도
    없다. 수정 전엔 이걸 "사람을 호출함"으로 오판정해 기본 AI 자동응답
    까지 조용히 꺼졌다 — 아무도 안 부른 평범한 메시지와 똑같이 취급돼야
    한다(브라우저 알림 경로 `list_my_recent_mentions()`는 처음부터
    자기 자신을 제외하고 있었는데, 이 경로만 빠져 있었다)."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "메모방"}).json()["id"]

    with patch(
        "hair_platform.llm.call_llm", return_value="기본 AI 응답"
    ) as mock_default:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@member1 나한테 메모"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["triggered_jobs"][0]["trigger_type"] == "auto_reply"
        mock_default.assert_called_once()


def test_gc_mentioning_uninvited_agent_name_does_not_trigger(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    _make_agent(conn, "초대 안 된 Agent")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    with (
        patch("hair_platform.agent_runtime.execute_agent") as mock_exec,
        patch("hair_platform.llm.call_llm", return_value="기본 응답") as mock_default,
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@초대 안 된 Agent 도와줘"},
        )
        assert resp.status_code == 201, resp.text
        # 멘션 감지가 안 되므로(초대 안 됨) 평범한 메시지로 취급 — 기본 AI가 응답
        assert resp.json()["triggered_jobs"][0]["trigger_type"] == "auto_reply"
        mock_exec.assert_not_called()
        mock_default.assert_called_once()


def test_gc_agent_mention_job_failure_recorded(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with patch(
        "hair_platform.agent_runtime.execute_agent", side_effect=RuntimeError("boom")
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@테스트 Agent 실패 테스트"},
        )
        assert resp.status_code == 201, resp.text

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    assert jobs[0]["error"]


# ---------- Team(에이전트 그룹) 멘션 ----------


def test_gc_team_mention_posts_one_message_per_worker_agent(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent1 = _make_agent(conn, "워커1")
    agent2 = _make_agent(conn, "워커2")
    cur = conn.execute("INSERT INTO teams (name) VALUES ('협업팀')")
    conn.commit()
    team_id = cur.lastrowid
    conn.executemany(
        "INSERT INTO team_members (team_id, member_type, member_id) VALUES (?, 'agent', ?)",
        [(team_id, agent1), (team_id, agent2)],
    )
    conn.commit()

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "팀방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    crew_result = {
        "agents": [
            {"agent_id": agent1, "role_name": "워커1", "output": "워커1의 답변"},
            {"agent_id": agent2, "role_name": "워커2", "output": "워커2의 답변"},
        ],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch(
        "hair_platform.crew_runtime.run_crew", return_value=crew_result
    ) as mock_crew:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@협업팀 검토해줘"},
        )
        assert resp.status_code == 201, resp.text
        mock_crew.assert_called_once()
        call_args = mock_crew.call_args[0]
        assert sorted(call_args[1]) == sorted([agent1, agent2])  # agent_ids

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_messages = [m for m in messages if m["author_type"] == "agent"]
    assert len(agent_messages) == 2
    assert {m["content"] for m in agent_messages} == {"워커1의 답변", "워커2의 답변"}


def test_gc_team_mention_skips_manager_with_no_output(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent1 = _make_agent(conn, "매니저")
    team_id = _make_team_with_agent(conn, agent1, "매니저팀")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    crew_result = {
        "agents": [{"agent_id": agent1, "role_name": "매니저", "output": None}],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch("hair_platform.crew_runtime.run_crew", return_value=crew_result):
        client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "@매니저팀 안녕"}
        )

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_messages = [m for m in messages if m["author_type"] == "agent"]
    assert len(agent_messages) == 0  # 매니저는 산출물이 없어 메시지가 안 생긴다


def test_gc_team_mention_without_manager_resolves_platform_default_provider(
    client_and_conn,
):
    """버그 수정(2026-11-18, 신규 "데이터 분석·시각화 전담팀" 라이브
    검증 중 실측) — 매니저 없는 팀은 `run_crew()`에 provider/model을
    전혀 안 넘겨 admin이 설정한 플랫폼 공통 기본 LLM(`platform_llm_
    config`)을 무시하고 ANTHROPIC_API_KEY/OPENAI_API_KEY 자동판별로
    떨어졌다(그 키들이 없는 환경에서는 그대로 실패). 매니저가 있는
    팀은 이미 매니저 자신의 provider/model을 명시적으로 넘기고
    있었다 — 매니저 없는 팀도 같은 원리로 플랫폼 공통 기본값을
    명시적으로 풀어 넘겨야 한다."""
    client, conn = client_and_conn
    conn.execute(
        "INSERT INTO platform_llm_config (id, provider, model) "
        "VALUES (1, 'ollama', 'llama3')"
    )
    conn.commit()
    _login(client, "admin1", "adminpass")
    agent1 = _make_agent(conn, "워커1")
    team_id = _make_team_with_agent(conn, agent1, "무매니저팀")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    crew_result = {
        "agents": [{"agent_id": agent1, "role_name": "워커1", "output": "답변"}],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch(
        "hair_platform.crew_runtime.run_crew", return_value=crew_result
    ) as mock_crew:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "@무매니저팀 안녕"}
        )
        assert resp.status_code == 201, resp.text
        mock_crew.assert_called_once()
        assert mock_crew.call_args.kwargs["provider"] == "ollama"
        assert mock_crew.call_args.kwargs["model"] == "llama3"


def test_gc_team_mention_without_manager_or_platform_default_leaves_provider_none(
    client_and_conn,
):
    """회귀 가드 — 플랫폼 공통 기본값이 설정 안 돼 있으면(기존 환경과
    동일) 이 수정 이후에도 provider/model을 여전히 None으로 넘겨
    기존처럼 환경변수/API 키 자동판별에 맡긴다(순수 추가적 수정이라
    기존 동작을 바꾸지 않는다)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent1 = _make_agent(conn, "워커1")
    team_id = _make_team_with_agent(conn, agent1, "무매니저팀")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    crew_result = {
        "agents": [{"agent_id": agent1, "role_name": "워커1", "output": "답변"}],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch(
        "hair_platform.crew_runtime.run_crew", return_value=crew_result
    ) as mock_crew, patch(
        "hair_platform.llm._auto_detect", return_value="anthropic"
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "@무매니저팀 안녕"}
        )
        assert resp.status_code == 201, resp.text
        mock_crew.assert_called_once()
        assert mock_crew.call_args.kwargs["provider"] == "anthropic"


def test_gc_team_mention_routes_hierarchical_when_team_has_manager_role_label(
    client_and_conn,
):
    """사용자 보고(2026-10-15, "@자율 개발 크루... 일부 응답이 실패했습니다:
    Expecting value: line 1 column 1 (char 0)") 재발 방지 — "자율 개발
    크루" 같은 매니저+워커 hierarchical 팀(`team_members.role_label`에
    "매니저"가 들어감, `test_phase47_autonomous_dev_crew.py` 참고)이
    Team 멘션으로 실행될 때도 설계된 대로 `process="hierarchical"` +
    `manager_agent_id`로 라우팅되는지 확인한다 — 이전에는 이 구분 없이
    항상 sequential 기본값으로 넘어가 매니저까지 포함한 전원이 동일한
    작업을 중복 수행하며 서로 자유롭게 위임했다(위임/체이닝 트래픽
    과다가 CrewAI/litellm의 JSON 파싱 실패 확률을 키운 근본 원인)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    manager_id = _make_agent(conn, "매니저")
    worker_id = _make_agent(conn, "워커")
    # 사용자 보고(2026-10-19, "매니저의 저장된 설정을 쓰도록") — 매니저
    # 자신에게 저장된 provider/model이 실제 run_crew() 호출에 그대로
    # 전달되는지 함께 검증한다(이전엔 자동판별로 떨어져 무시됐었다).
    conn.execute(
        "UPDATE agent_pool SET llm_provider = 'ollama', llm_model = 'qwen3-coder:latest' "
        "WHERE id = ?",
        (manager_id,),
    )
    conn.commit()
    cur = conn.execute("INSERT INTO teams (name) VALUES ('자율 개발 크루 테스트')")
    conn.commit()
    team_id = cur.lastrowid
    conn.execute(
        "INSERT INTO team_members (team_id, member_type, member_id, role_label) "
        "VALUES (?, 'agent', ?, '매니저(조율자)')",
        (team_id, manager_id),
    )
    conn.execute(
        "INSERT INTO team_members (team_id, member_type, member_id, role_label) "
        "VALUES (?, 'agent', ?, '워커')",
        (team_id, worker_id),
    )
    conn.commit()

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    crew_result = {
        "agents": [
            {"agent_id": manager_id, "role_name": "매니저", "output": None},
            {"agent_id": worker_id, "role_name": "워커", "output": "워커의 답변"},
        ],
        "token_usage": {},
        "delegation_count": 0,
    }
    with patch(
        "hair_platform.crew_runtime.run_crew", return_value=crew_result
    ) as mock_crew:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@자율 개발 크루 테스트 테트리스 게임을 작성해줘"},
        )
        assert resp.status_code == 201, resp.text
        mock_crew.assert_called_once()
        _, kwargs = mock_crew.call_args
        assert kwargs["process"] == "hierarchical"
        assert kwargs["manager_agent_id"] == manager_id
        assert kwargs["provider"] == "ollama"
        assert kwargs["model"] == "qwen3-coder:latest"


def test_gc_team_mention_persists_gate_scores_and_delegation_count_and_warns_against_copying_old_output(
    client_and_conn,
):
    """사용자 요청(2026-10-18, "@자율 개발 크루" 결과물 품질 분석 후속) —
    실측(대화 7의 "위 spec을 준수해 게임을 개발해줘" 실행)으로 확인한
    두 문제의 회귀 테스트:
    1) Gate A-G가 fail해도 이 경로는 측정만 하고 버려졌다 — 메시지에
       gate_scores/delegation_count가 저장되고 API로 그대로 내려오는지.
    2) 매니저가 과거 거대한 코드 산출물에 "앵커링"돼 새 지시를 무시하고
       그대로 베끼는 문제 — `run_crew()`에 넘기는 task_description에
       "그대로 복사하지 말라"는 명시적 경고가 포함되는지."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    manager_id = _make_agent(conn, "매니저")
    worker_id = _make_agent(conn, "워커")
    team_id = _make_team_with_agent(conn, manager_id, "Gate테스트팀")
    conn.execute(
        "UPDATE team_members SET role_label = '매니저' WHERE team_id = ? AND member_id = ?",
        (team_id, manager_id),
    )
    conn.execute(
        "INSERT INTO team_members (team_id, member_type, member_id, role_label) "
        "VALUES (?, 'agent', ?, '워커')",
        (team_id, worker_id),
    )
    conn.commit()

    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "Gate 테스트방"}).json()[
        "id"
    ]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    bad_gate_scores = {
        "A": {"score": 0.8, "passed": True},
        "C": {"score": 0.4, "passed": False},
        "B": {"not_measured": True},
    }
    crew_result = {
        "agents": [
            {"agent_id": manager_id, "role_name": "매니저", "output": "통합 결과물"}
        ],
        "token_usage": {},
        "gate_scores": bad_gate_scores,
        "delegations": [
            {
                "from_agent_role": "매니저",
                "to_agent_role": "워커",
                "tool": "Delegate work to coworker",
            }
        ],
    }
    with patch(
        "hair_platform.crew_runtime.run_crew", return_value=crew_result
    ) as mock_crew:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@Gate테스트팀 새 spec을 준수해 다시 작성해줘"},
        )
        assert resp.status_code == 201, resp.text
        task_descriptions = mock_crew.call_args[0][2]
        assert "그대로 복사하거나 재사용하지 마세요" in task_descriptions[0]
        assert "구현하지 않은 기능을 구현했다고 설명하지 마세요" in task_descriptions[0]
        # 사용자 보고(2026-10-19, "(제목 없음) 대화 분석") 재발 방지 —
        # "복사 금지"만으로는 "위에 이미 있다"며 빈손으로 응답하는 걸
        # 못 막았다. "이번 응답에 직접 완성된 산출물을 포함하라"는
        # 명시적 요구가 들어가는지 확인한다.
        assert "이번 응답 자체에 실제로" in task_descriptions[0]

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    agent_msg = next(m for m in messages if m["author_type"] == "agent")
    assert agent_msg["gate_scores"] == bad_gate_scores
    assert agent_msg["delegation_count"] == 1


def test_strip_large_code_fences_replaces_long_blocks_only():
    """사용자 보고(2026-10-19, "(제목 없음) 대화 분석") — 실측 재현:
    기획서 작성자가 §5에 265줄짜리 완성된 게임 코드를 포함한 기획서를
    쓰면, `_build_transcript()`가 그 코드를 글자 수 제한 없이 그대로
    다음 실행(자율 개발 크루)에 넘겼고, 매니저는 그 코드를 복사도
    설명도 안 한 채 "위 코드는 이미 완성돼 있다"는 한 줄만 쓰고
    끝냈다(실제 산출물 0건). 긴 코드 블록(15줄 초과)만 생략 표시로
    바꾸고, 맥락상 유용할 짧은 예시(15줄 이하)는 그대로 둔다."""
    long_code = "\n".join(f"line{i}" for i in range(20))
    content = f"설명 문단입니다.\n\n```html\n{long_code}\n```\n\n끝."
    result = conversations._strip_large_code_fences(content)
    assert "line0" not in result
    assert "line19" not in result
    assert "[코드 20줄 생략" in result
    assert "```html" in result  # 펜스 마커/언어 태그는 유지
    assert "설명 문단입니다." in result
    assert "끝." in result

    short_code = "\n".join(f"line{i}" for i in range(5))
    short_content = f"```js\n{short_code}\n```"
    assert (
        conversations._strip_large_code_fences(short_content) == short_content
    )  # 15줄 이하는 그대로


def test_strip_large_code_fences_handles_unclosed_fence_from_truncated_response():
    """사용자 보고(2026-11-13, "제안서작성 스킬 요청이 직전
    메시지의 프레젠테이션 스타일을 그대로 베낌") — 실측 확인: 그
    직전 메시지는 응답이 중간에 끊겨 닫는 펜스(```)가 없었다. 기존
    정규식(`_CODE_FENCE_RE`)은 여는 펜스+닫는 펜스가 둘 다 있어야
    매칭돼, 닫히지 않은 긴 HTML 전체가 한 글자도 안 접힌 채 다음
    요청의 프롬프트에 그대로 들어가 "앵커링"을 재발시켰다. 닫는
    펜스가 없어도 같은 기준(15줄 초과)으로 접어야 한다."""
    long_unclosed = "\n".join(f"line{i}" for i in range(20))
    content = f"설명 문단입니다.\n\n```html\n{long_unclosed}"  # 닫는 펜스 없음
    result = conversations._strip_large_code_fences(content)
    assert "line0" not in result
    assert "line19" not in result
    assert "[코드 20줄 생략" in result
    assert "닫는 표시가 없음" in result
    assert "```html" in result
    assert "설명 문단입니다." in result

    # 짧으면(15줄 이하) 닫는 펜스가 없어도 그대로 둔다.
    short_unclosed = "```js\n" + "\n".join(f"line{i}" for i in range(5))
    assert (
        conversations._strip_large_code_fences(short_unclosed) == short_unclosed
    )


def test_agent_mention_and_default_ai_include_anti_anchoring_note(client_and_conn):
    """사용자 보고(2026-11-13) 후속 — team_mention에만 있던
    `_ANTI_ANCHORING_NOTE`가 단일 Agent 멘션·"기본 AI" 경로에는
    빠져 있었다. 같은 `_build_transcript()` 공유 위험이면 같은
    방어를 적용해야 한다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn, "제안서작성자")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    agent_row = conn.execute(
        "SELECT role_name FROM agent_pool WHERE id = ?", (agent_id,)
    ).fetchone()
    with patch(
        "hair_platform.llm.call_llm", return_value="결과"
    ) as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": f"@{agent_row['role_name']} 작성해줘"},
        )
        assert resp.status_code == 201, resp.text
        prompt_sent = mock_call.call_args[0][3]
        assert "그대로 복사하거나 재사용하지 마세요" in prompt_sent

    conv_id2 = client.post("/api/conversations", json={"title": "방2"}).json()["id"]
    with patch("hair_platform.llm.call_llm", return_value="결과") as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id2}/messages",
            json={"content": "질문있어요"},
        )
        assert resp.status_code == 201, resp.text
        prompt_sent = mock_call.call_args[0][3]
        assert "그대로 복사하거나 재사용하지 마세요" in prompt_sent


def test_business_plan_writing_guide_forbids_full_source_code():
    """사용자 보고(2026-10-19, "(제목 없음) 대화 분석") — "기획서 작성자"
    (스킬: business-plan-writing-guide)가 사업계획서 역할을 벗어나
    265줄짜리 완성된 게임 코드를 §5에 통째로 넣은 사례가 실측됐다.
    이 스킬 설명(Agent 시스템 프롬프트에 그대로 들어감, `llm.
    system_prompt_for_role()` 참고)에 "전체 소스 코드를 작성하지
    않는다"는 경계가 명시됐는지 확인한다."""
    conn = db.get_connection(":memory:")
    db.init_schema(conn)
    desc = conn.execute(
        "SELECT description FROM skill_pool WHERE name = '기획서작성'"
    ).fetchone()["description"]
    assert "전체 소스 코드를 작성하지 않는다" in desc
    assert "구현은 개발 역할의 몫" in desc


def test_build_transcript_omits_large_past_code_blocks(client_and_conn):
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "코드방"}).json()["id"]
    client.patch(f"/api/conversations/{conv_id}/ai-auto-reply", json={"enabled": False})
    long_code = "\n".join(f"console.log({i})" for i in range(30))
    conn.execute(
        "INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) "
        "VALUES (?, 'agent', 0, ?)",
        (conv_id, f"# 기획서\n\n## 산출물\n\n```js\n{long_code}\n```"),
    )
    conn.commit()

    transcript = conversations._build_transcript(conn, conv_id)
    assert "console.log(0)" not in transcript
    assert "[코드 30줄 생략" in transcript
    assert "# 기획서" in transcript  # 코드 밖 본문은 그대로 유지


def test_gc_team_mention_translates_json_decode_error_for_user(client_and_conn):
    """사용자 보고(2026-10-15) 재발 방지 — CrewAI/litellm 내부에서 새어나온
    raw `json.JSONDecodeError`("Expecting value: line 1 column 1 (char 0)")가
    그대로 화면에 노출되지 않고, 원인 유형과 행동 지침이 담긴 메시지로
    바뀌어야 한다. 원본 문자열은 진단을 위해 `audit_log`에는 그대로
    남아야 한다."""
    import json as _json

    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    team_id = _make_team_with_agent(conn, agent_id, "실패팀")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    broken_json_error = _json.JSONDecodeError("Expecting value", "", 0)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=broken_json_error):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@실패팀 테트리스 게임을 작성해줘"},
        )
        assert resp.status_code == 201, resp.text

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    assert "Expecting value" not in jobs[0]["error"]
    assert "다시 시도" in jobs[0]["error"]


def test_gc_team_mention_timeout_message_cites_team_specific_limit_not_15_minutes(
    client_and_conn,
):
    """사용자 분석 요청(2026-10-28, "팀의 경우 15분 제한으로 진행된...
    실패") 후속 — Team 멘션은 `crew_runtime._crewai_llm()`을 거쳐
    `llm.py`의 900초(15분) 타임아웃을 아예 거치지 않는데도, 예전엔
    "timed out" 문자열만 보고 무조건 "15분"이라는 틀린 고정 문구를
    보여줬다. 이제 Team 멘션은 `crew_runtime.CREWAI_LLM_TIMEOUT_SECONDS`
    (2000초=33분)을 반영한 전용 문구를 받아야 한다."""
    from hair_platform import crew_runtime

    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    team_id = _make_team_with_agent(conn, agent_id, "타임아웃팀")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "team", "participant_id": team_id},
    )

    with patch(
        "hair_platform.crew_runtime.run_crew",
        side_effect=TimeoutError("Request timed out."),
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@타임아웃팀 진행해줘"},
        )
        assert resp.status_code == 201, resp.text

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    expected_minutes = int(crew_runtime.CREWAI_LLM_TIMEOUT_SECONDS // 60)
    assert f"{expected_minutes}분" in jobs[0]["error"]
    assert "15분" not in jobs[0]["error"]
    assert "팀" in jobs[0]["error"]


def test_gc_agent_mention_timeout_message_omits_wrong_specific_minutes(
    client_and_conn,
):
    """같은 수정의 반대쪽 확인 — Agent 멘션(단일 Agent, `llm.py` 경로)은
    실제로 적용되는 시간이 provider/추론 tier에 따라 900/600/1800초로
    제각각이라, 더는 "15분"을 단정해 보여주지 않아야 한다(일반 문구만)."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn)
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방2"}).json()["id"]
    client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )

    with patch(
        "hair_platform.llm.call_llm",
        side_effect=TimeoutError("Request timed out."),
    ):
        agent_row = conn.execute(
            "SELECT role_name FROM agent_pool WHERE id = ?", (agent_id,)
        ).fetchone()
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": f"@{agent_row['role_name']} 진행해줘"},
        )
        assert resp.status_code == 201, resp.text

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    assert "15분" not in jobs[0]["error"]
    assert "다시 시도" in jobs[0]["error"]


def test_gc_default_ai_ollama_timeout_message_cites_30_minutes(client_and_conn):
    """사용자 보고(2026-11-12, "AI 모델의 응답 생성이 시간 제한을 넘겨
    중단됐습니다") 후속 — 실측(27B급 로컬 모델 3종 벤치마크 결과
    생성 속도는 비슷했고, 원인은 대화 자체가 커진 것으로 확인) 끝에
    후속 결정(2026-11-12, "클라우드보다 Ollama가 더 길게... 대화 및
    업무에 같은 기준이 적용되도록")으로 "기본 AI" 전용 분기를 따로
    두지 않고 `llm.py`의 Ollama 전역 기본값 자체를 1800초(30분)로
    올렸다 — 이 경로에서 timeout이 나면 그 분을 메시지에 보여줘야
    한다(정본은 `llm.OLLAMA_LLM_TIMEOUT_SECONDS` 하나뿐)."""
    from hair_platform import llm

    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방3"}).json()["id"]
    client.patch(
        f"/api/conversations/{conv_id}/model",
        json={"provider": "ollama", "model": "bonsai-2:27b"},
    )

    with patch(
        "hair_platform.llm.call_llm", side_effect=TimeoutError("Request timed out.")
    ) as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "기획안 검토해줘"}
        )
        assert resp.status_code == 201, resp.text
        # "기본 AI" 경로는 더 이상 timeout_seconds를 명시적으로 안 넘긴다
        # (provider별 전역 기본값에 맡김) — 호출부가 그 책임을 안 지는지
        # 확인한다.
        assert "timeout_seconds" not in mock_call.call_args.kwargs

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    expected_minutes = int(llm.OLLAMA_LLM_TIMEOUT_SECONDS // 60)
    assert f"{expected_minutes}분" in jobs[0]["error"]


def test_gc_default_ai_cloud_timeout_message_omits_minutes(client_and_conn):
    """위 수정의 반대쪽 확인 — provider가 ollama가 아니면(클라우드 등)
    기존처럼 특정 분 수를 단정하지 않는 일반 문구만 보여줘야 한다
    (클라우드 타임아웃은 이번 신고 사례와 무관해 건드리지 않았다)."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방4"}).json()["id"]
    client.patch(
        f"/api/conversations/{conv_id}/model",
        json={"provider": "anthropic", "model": "claude-sonnet-5"},
    )

    with patch(
        "hair_platform.llm.call_llm", side_effect=TimeoutError("Request timed out.")
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "질문"}
        )
        assert resp.status_code == 201, resp.text

    jobs = client.get(f"/api/conversations/{conv_id}/jobs").json()
    assert jobs[0]["status"] == "failed"
    assert "분" not in jobs[0]["error"]
    assert "다시 시도" in jobs[0]["error"]


# ---------- skill 사용 ----------


def test_gc_skill_param_grounds_response_regardless_of_auto_reply(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    conn.execute(
        "INSERT INTO skill_pool (name, description) VALUES ('RAG', '지식베이스 검색')"
    )
    conn.commit()
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    client.patch(f"/api/conversations/{conv_id}/ai-auto-reply", json={"enabled": False})

    with patch("hair_platform.llm.call_llm", return_value="RAG 기반 답변") as mock_call:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "질문있어요", "skill": "RAG"},
        )
        assert resp.status_code == 201, resp.text
        assert resp.json()["triggered_jobs"][0]["trigger_type"] == "skill"
        mock_call.assert_called_once()
        system_prompt = mock_call.call_args[0][2]
        assert "RAG" in system_prompt

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[1]["used_skill"] == "RAG"


def test_gc_unknown_skill_rejected(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    resp = client.post(
        f"/api/conversations/{conv_id}/messages",
        json={"content": "질문", "skill": "존재안함"},
    )
    assert resp.status_code == 404, resp.text


def test_gc_native_skill_actually_searches_in_default_ai_reply(client_and_conn):
    """사용자 보고(2026-10-22, "일반웹검색 스킬 점검해줘") 재발 방지 —
    대화창 기본 AI 응답은 과거 skill_pool.description 텍스트만 주입하고
    실제 조회는 전혀 하지 않아, "검색하겠습니다"라고 의도만 서술하는
    것처럼 보였다. "실시간웹검색"(kind='native', Tavily, 기본 시드)을
    고르면 실제로 `websearch.tavily_context_for_prompt()`가 호출되고 그
    결과가 system prompt에 들어가야 한다.

    원래는 "외부검색"(Wikipedia)으로 이 동작을 검증했으나, 사용자 요청
    (2026-10-26, "도구/skill에서 동작하지 않는 검색은 삭제해줘")로 그
    스킬 자체가 시드에서 빠져(지속적인 Wikimedia IP 차단) "실시간웹검색"
    (Tavily)로 바꿨다 — 검증하는 메커니즘(정적 주입이 실제로 호출되는지)
    은 동일하다."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    with (
        patch(
            "hair_platform.websearch.tavily_context_for_prompt",
            return_value="실시간 웹 검색 결과(Tavily):\n- 원격근무: 원격근무 설명 (https://x)",
        ) as search_mock,
        patch(
            "hair_platform.llm.call_llm", return_value="원격근무 설명을 참고한 답변"
        ) as mock_call,
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "원격근무 정책이 뭐야?", "skill": "실시간웹검색"},
        )
        assert resp.status_code == 201, resp.text
        search_mock.assert_called_once()
        system_prompt = mock_call.call_args[0][2]
        assert "원격근무 설명" in system_prompt

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[-1]["content"] == "원격근무 설명을 참고한 답변"


def test_gc_native_skill_search_result_overrides_no_tool_loop_guard(client_and_conn):
    """사용자 보고(2026-11-17, "실시간웹검색 스킬로 대화를 했지만 '이번
    응답은 실제 실시간 웹 검색 도구 호출이 가능하지 않은 환경에서'와
    같은 메시지가 반복 출력") — 원인: `skill_grounded_system_prompt()`
    가 넣는 `NO_TOOL_LOOP_GUARD`("도구를 실제로 호출할 수 없습니다")가
    실제 검색 결과 바로 앞에 무조건 붙어, 같은 프롬프트 안에서 "도구를
    못 쓴다"와 "여기 실제 검색 결과가 있다"가 모순돼 모델이 그 모순을
    디스클레이머로 답변에 그대로 베꼈다. 검색이 실제로 성공했을 때는
    그 모순을 정정하는 지시가 검색 결과 바로 앞에 같이 들어가야 한다."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    with (
        patch(
            "hair_platform.websearch.tavily_context_for_prompt",
            return_value="실시간 웹 검색 결과(Tavily):\n- 원격근무: 원격근무 설명 (https://x)",
        ),
        patch("hair_platform.llm.call_llm", return_value="답변") as mock_call,
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "원격근무 정책이 뭐야?", "skill": "실시간웹검색"},
        )
        assert resp.status_code == 201, resp.text
        system_prompt = mock_call.call_args[0][2]

    # 2026-11-21(`skill_prompting.tool_guidance`) — 모순을 정정 문구로 덮지 않고
    # 처음부터 만들지 않는다: 검색이 실제로 수행됐으면 "도구를 호출할 수 없다"
    # 가드 대신 "시스템이 미리 조회한 결과를 근거로 쓴다"는 안내가 들어간다.
    assert "그 도구를 실제로 호출할 수 없습니다" not in system_prompt
    guidance_idx = system_prompt.index("[조회 결과 사용]")
    override_idx = system_prompt.index("이 검색은 시스템이 이미 대신 수행해")
    result_idx = system_prompt.index("원격근무 설명")
    assert guidance_idx < override_idx < result_idx
    assert "실시간 검색이 불가능한 환경" in system_prompt  # 금지 문구로 명시


def test_gc_mcp_remote_skill_warns_instead_of_faking_search(client_and_conn):
    """ "일반웹검색"(kind='mcp_remote', Parallel Search)은 CrewAI Agent
    루프가 있는 경로에서만 실제 호출이 가능하다 — 대화창 기본 AI는
    실시간 조회를 할 수 없으므로, 아무 검색도 안 됐다는 걸 사용자에게
    명시적으로 알려야 한다(모델이 "검색하겠습니다"라고 의도만 서술한
    채 끝나는 것처럼 보이던 버그 대신)."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    # 2026-11-24(P1-7): 대화 작업도 MCP 도구에 실제로 접속한다(`tool_calling.mcp_session`) — 접속에
    # 실패하면(여기서는 일부러 실패시킴) 그 도구를 실행하지 않았다는 경고가 붙는다.
    with patch("hair_platform.llm.call_llm", return_value="검색하겠습니다"), patch(
        "hair_platform.pool_registry.connect_mcp_tools", side_effect=ConnectionError("no server")
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "최신 동향 찾아줘", "skill": "일반웹검색"},
        )
        assert resp.status_code == 201, resp.text

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert "연결하지 못해" in messages[-1]["content"]
    assert "검색하겠습니다" in messages[-1]["content"]


def test_gc_default_ai_custom_python_skill_calls_real_tool_no_warning(
    client_and_conn,
):
    """사용자 요청(2026-11-18, "...Skill, tool 사용 제약을 없애고...
    엔터프라이즈 환경 적용이 가능한 수준의 확실한 개선 방안을 도출해줘"
    개선축 A) 구현 이후 — "데이터분석"에 연결된 "수치 데이터
    분석기"(custom_python)는 이제 "기본 AI" 경로에서도 provider
    네이티브 함수 호출로 실제 호출된다(`tool_calling.
    resolve_callable_tools()` → `llm.call_llm_with_tools()`). 더 이상
    "구조적 제약" 경고가 붙지 않아야 하고(`pool_registry.
    unsupported_realtime_skill_names()`가 custom_python을 더는
    "불가능"으로 안 봄), 호출부가 `call_llm()`이 아니라 `call_llm_
    with_tools()`를 도구 목록과 함께 써야 한다."""
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    with patch(
        "hair_platform.llm.call_llm_with_tools", return_value="계산했습니다: 평균 20"
    ) as mock_call, patch("hair_platform.llm.call_llm") as mock_call_no_tools:
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "이 숫자들의 증감률 계산해줘", "skill": "데이터분석"},
        )
        assert resp.status_code == 201, resp.text

    mock_call.assert_called_once()
    mock_call_no_tools.assert_not_called()
    tools_arg = mock_call.call_args[0][4]
    assert len(tools_arg) == 1
    analyzer_id = _conn.execute(
        "SELECT id FROM tool_pool WHERE name = '수치 데이터 분석기'"
    ).fetchone()[0]
    assert tools_arg[0].name == f"custom_tool_{analyzer_id}"  # 도구 id는 시드 순서에 따라 바뀐다

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    content = messages[-1]["content"]
    assert "구조적 제약" not in content
    assert "계산했습니다: 평균 20" in content


# ---------- 참가자 초대(조직 전체 검색) ----------


def test_gc_mentionable_search_is_organization_wide(client_and_conn):
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    _make_agent(conn, "검색용 Agent")
    conn.execute("INSERT INTO teams (name) VALUES ('검색용 팀')")
    conn.commit()

    _login(client, "member1", "memberpass")
    resp = client.get("/api/conversations/mentionable", params={"q": "검색용"})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["agents"]) == 1
    assert len(body["teams"]) == 1


def test_gc_any_participant_can_invite_more(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    outsider_id = _create_outsider(client)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "human", "participant_id": outsider_id},
    )
    assert resp.status_code == 201, resp.text

    _login(client, "outsider1", "outsiderpass")
    resp = client.get(f"/api/conversations/{conv_id}")
    assert resp.status_code == 200, resp.text


def test_gc_non_participant_cannot_invite(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]
    _create_outsider(client, "outsider1")
    another_id = _create_outsider(client, "outsider2")

    _login(client, "outsider1", "outsiderpass")
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "human", "participant_id": another_id},
    )
    assert resp.status_code == 403, resp.text


# ---------- Task 종속 대화 ----------


def test_gc_linked_conversation_uses_task_skills_for_default_ai(client_and_conn):
    client, conn = client_and_conn
    task_id = _make_task_with_member1_participant(client, conn, "데이터 분석")
    _login(client, "member1", "memberpass")
    resp = client.post(
        "/api/conversations", json={"title": "", "linked_task_id": task_id}
    )
    assert resp.status_code == 201, resp.text
    conv_id = resp.json()["id"]

    with patch(
        "hair_platform.llm.call_llm", return_value="분석 결과입니다"
    ) as mock_call:
        client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "시작해줘"}
        )
        system_prompt = mock_call.call_args[0][2]
        assert "데이터 분석" in system_prompt


# ---------- 대화 맥락(멀티턴) ----------


def test_gc_default_ai_sees_recent_conversation_history(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "방"}).json()["id"]

    with patch("hair_platform.llm.call_llm", return_value="첫 응답"):
        client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "첫 질문"}
        )

    with patch("hair_platform.llm.call_llm", return_value="두번째 응답") as mock_call:
        client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "두번째 질문"}
        )
        prompt = mock_call.call_args[0][3]
        assert "첫 질문" in prompt
        assert "첫 응답" in prompt
        assert "두번째 질문" in prompt


# ---------- Gate 품질확인 — 기본 AI/단일 Agent 멘션 (2026-11-19) ----------


def test_gc_default_ai_response_is_gate_scored(client_and_conn):
    """조사로 확인된 공백 수정 — "기본 AI" 응답은 지금까지 Gate A-G
    측정이 전혀 없었다(Team 멘션 Crew 경로만 있었음). `llm.call_llm()`
    을 모킹해도 `agent_evaluation.run_and_score()`는 순수 로컬 휴리스틱
    이라 실제 네트워크 호출 없이 그대로 측정된다."""
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "Gate 측정방"}).json()[
        "id"
    ]

    with patch(
        "hair_platform.llm.call_llm",
        return_value="충분히 길고 구조화된 답변입니다. 요청하신 내용을 검토했습니다.",
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages", json={"content": "질문입니다"}
        )
        assert resp.status_code == 201, resp.text

    message = conn.execute(
        "SELECT * FROM conversation_messages WHERE conversation_id = ? "
        "AND author_type = 'agent' ORDER BY id DESC LIMIT 1",
        (conv_id,),
    ).fetchone()
    assert message["gate_scores"] is not None
    gate_scores = json.loads(message["gate_scores"])
    assert gate_scores


def test_gc_agent_mention_response_is_gate_scored(client_and_conn):
    """단일 Agent 멘션도 같은 공백이 있었다(`execute_agent()`를
    `run_and_score()`로 감싸지 않음) — Task 기반 실행 경로
    (`deliverables.execute_agent_for_task()`)는 이미 측정하고 있었던
    것과 대비된다."""
    client, conn = client_and_conn
    _login(client, "admin1", "adminpass")
    agent_id = _make_agent(conn, "Gate측정 Agent")
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "Gate 측정 멘션방"}).json()[
        "id"
    ]
    resp = client.post(
        f"/api/conversations/{conv_id}/participants",
        json={"participant_type": "agent", "participant_id": agent_id},
    )
    assert resp.status_code == 201, resp.text

    with patch(
        "hair_platform.agent_runtime.execute_agent",
        return_value="충분히 길고 구조화된 답변입니다. 요청하신 내용을 검토했습니다.",
    ):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages",
            json={"content": "@Gate측정 Agent 이거 봐줘"},
        )
        assert resp.status_code == 201, resp.text

    message = conn.execute(
        "SELECT * FROM conversation_messages WHERE conversation_id = ? "
        "AND author_type = 'agent' ORDER BY id DESC LIMIT 1",
        (conv_id,),
    ).fetchone()
    assert message["gate_scores"] is not None
    gate_scores = json.loads(message["gate_scores"])
    assert gate_scores


# ---------- 2026-11-19, 사용자 보고 "ollama 실행되지 않고 있는데...
# 실행 중이 표시됨" — 서버 재시작으로도 안 풀리는 conversation_jobs
# 먹통 상태 ----------


def test_reap_orphaned_conversation_jobs_marks_stuck_running_jobs_as_failed(
    client_and_conn,
):
    """`deliverable_execution.reap_orphaned_execution_jobs()`/`pipeline_runtime.
    reap_orphaned_pipeline_runs()`와 같은 갭 — 서버가 실행 도중 죽으면
    (강제 재시작 등) `run_default_ai_job()` 등의 예외 핸들러 자체가
    프로세스와 함께 죽어 `conversation_jobs.status='running'`이 영원히
    남는다. 직접 호출로 정리되는지 확인."""
    client, conn = client_and_conn
    _login(client, "member1", "memberpass")
    conv_id = client.post("/api/conversations", json={"title": "먹통방"}).json()["id"]

    # 프로세스가 죽어 'running'으로 멈춘 상황을 흉내낸다.
    conn.execute(
        "INSERT INTO conversation_jobs (conversation_id, trigger_type, status) "
        "VALUES (?, 'skill', 'running')",
        (conv_id,),
    )
    conn.commit()

    reaped = conversations.reap_orphaned_conversation_jobs(conn)
    assert reaped == 1
    row = conn.execute(
        "SELECT status, error FROM conversation_jobs WHERE conversation_id = ?",
        (conv_id,),
    ).fetchone()
    assert row["status"] == "failed"
    assert row["error"]


def test_reap_orphaned_conversation_jobs_runs_on_app_startup():
    """`create_app()` 기동 경로에도 실제로 연결돼 있는지 별도 DB
    파일로 확인."""
    import tempfile

    from hair_platform import db as db_mod
    from hair_platform.app import create_app

    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        setup_conn = db_mod.get_connection(tmp.name)
        db_mod.init_schema(setup_conn)
        setup_conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES ('u', 'h', 'admin')"
        )
        setup_conn.execute(
            "INSERT INTO conversations (title, created_by) VALUES ('방', 1)"
        )
        setup_conn.execute(
            "INSERT INTO conversation_jobs (conversation_id, trigger_type, status) "
            "VALUES (1, 'auto_reply', 'running')"
        )
        setup_conn.commit()
        setup_conn.close()

        app = create_app(tmp.name)
        conn = app.state.db
        row = conn.execute(
            "SELECT status FROM conversation_jobs WHERE id = 1"
        ).fetchone()
        assert row["status"] == "failed"
