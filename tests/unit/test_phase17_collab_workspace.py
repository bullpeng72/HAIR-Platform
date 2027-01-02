"""Phase 17 — 협업 워크스페이스: 결과물 엔티티 + 내 업무 진입 흐름 + Skill/Tool
역할 재정의(사용자 요청, 2026-09-28, "HAIR의 핵심은 사람과 AI Agent가
협업하여 일하는 구조야..." → "팀이 승인되고... 내 업무 메뉴에서 확인되고...
사람-에이전트협업 프로세스로 펼쳐지고" → "사람이 하는 업무의 경우...
simple_llm 호출... skill을 사용할 수 있도록").

Phase 1에 더해, Phase 2
(산출물 승인 게이트, 사용자 요청 2026-09-28 "다음 단계 진행해줘"),
Phase 3(Agent 평가 인라인 연결, 사용자 요청 2026-09-28
"Phase 3 진행해줘"), Phase 4(execute-agent 비동기화, 사용자
요청 2026-09-28 "Phase 4 진행해줘"), Phase 1-4 리뷰(사용자
요청 2026-09-28 "Phase1~4까지... 분석하고 개선해줘")도 이
파일에 담는다(마지막 리뷰 항목 하나는 `test_phase15_data_deletion.py`에
있다 — 그 파일의 `delete_task()`를 고치는 내용이라 그쪽에 뒀다).

**실측으로 발견한 진짜 크로스-Phase 버그(리뷰 중)**: `assignments.
resolve_assignment_decision()`은 원래 `resource_type` 구분 없이 같은
task의 confirmed 배정을 전부 supersede했다 — Phase 1 이전엔 "task 하나엔
활성 배정 하나"만 있던 시절이라 문제가 없었지만, 협업 워크스페이스가
"사람 당사자 + Agent 요청자가 같은 task에 함께 confirmed"를 전제로
하면서 먼저 확정된 쪽이 나중 확정에 조용히 superseded되는 버그가 됐다.
아래 테스트로 재현·수정 확인.

**Phase 4 테스트 관례**: `TestClient`는 FastAPI `BackgroundTasks`를 응답
반환 *전에* 동기로 실행한다는 것을 별도 probe 스크립트로 실측 확인했다
— 그래서 `client.post(".../execute-agent")`가
돌아온 시점에 이미 job이 끝나 있고, 곧바로 `GET .../agent-execution-jobs`
로 최종 상태를 조회할 수 있다. 실제 배포 환경(uvicorn)에서는 HTTP
응답이 먼저 나가고 그 뒤에 백그라운드 작업이 실행되므로, 이 테스트들이
확인하는 건 "로직이 맞다"이지 "실제로 응답이 빨리 온다"가 아니다 —
후자는 라이브 서버 실측으로 별도 확인했다.

**실측으로 발견한 진짜 선행 버그**: `human_pool.user_id`(
`review_for_member()`가 이미 참조하던 컬럼)를 채울 API가 이 작업 전까지
전혀 없었다 — `HumanPoolUpdate`에 `user_id` 필드를 추가해서 메웠다. 이게
없으면 이 파일의 어떤 "사람 당사자(assignee)" 테스트도 통과할 수 없다
(연결할 방법 자체가 없으므로).
"""

from __future__ import annotations

import pytest

from unittest.mock import MagicMock, patch

from hair_platform import vectorstore

pytestmark = pytest.mark.usefixtures("ai_approval_required")


def _login(client, username, password):
    resp = client.post("/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp


def _make_brief_and_task(client, task_name="백엔드 개발자", skills=None):
    _login(client, "manager1", "managerpass")
    resp = client.post("/api/briefs", json={"raw_text": task_name})
    brief_id = resp.json()["id"]
    resp = client.post(
        f"/api/briefs/{brief_id}/tasks",
        json={"tasks": [{"role_name": task_name, "required_skills": skills or []}]},
    )
    task_id = resp.json()["tasks"][0]["id"]
    return brief_id, task_id


def _confirm_assignment(
    client, task_id, resource_type, resource_id, requester, replaces_assignment_id=None
):
    """요청자를 명시적으로 지정해 로그인한다 — self-approval 방지 때문에
    반드시 admin1이 아닌 계정으로 요청해야 admin1이 승인할 수 있다.

    `replaces_assignment_id`(2026-10-06, 다자간 팀 협업 기획 Phase 1+2) —
    "다중 confirmed 허용"으로 바뀐 뒤 명시적 교체 의도를 표현하는 선택적
    값. 안 주면 기존 confirmed 배정들과 그냥 공존한다(더 이상 자동
    supersede 안 됨)."""
    _login(client, requester[0], requester[1])
    payload = {"resource_type": resource_type, "resource_id": resource_id}
    if replaces_assignment_id is not None:
        payload["replaces_assignment_id"] = replaces_assignment_id
    resp = client.post(f"/api/tasks/{task_id}/assignments", json=payload)
    assert resp.status_code == 201, resp.text
    approval_id = resp.json()["approval_id"]
    assignment_id = resp.json()["assignment_id"]
    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["assignment"]["status"] == "confirmed"
    return assignment_id


def _member1_id(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'member1'").fetchone()[
        "id"
    ]


def _link_human_to_member1(client, conn, human_id):
    """member1을 human_pool 레코드에 연결한다 — 관리자 전용 신규 필드."""
    _login(client, "admin1", "adminpass")
    member1_id = _member1_id(conn)
    resp = client.patch(f"/api/human-pool/{human_id}", json={"user_id": member1_id})
    assert resp.status_code == 200, resp.text
    return member1_id


def _setup_human_assignee_task(client, conn, task_name="백엔드 개발자", skills=None):
    """member1이 사람 당사자로 confirmed 배정된 task를 만든다."""
    brief_id, task_id = _make_brief_and_task(client, task_name, skills)
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "member1의 사람", "role": task_name, "skill_tags": skills or []},
    )
    human_id = resp.json()["id"]
    _link_human_to_member1(client, conn, human_id)
    # member1 본인이 요청하면 self-approval에 걸리므로 manager1이 요청한다.
    _confirm_assignment(
        client, task_id, "human", human_id, requester=("manager1", "managerpass")
    )
    return brief_id, task_id, human_id


def _setup_agent_requester_task(client, task_name="QA 엔지니어", skills=None):
    """manager1이 Agent 배정을 요청해 requester가 되는 task를 만든다."""
    brief_id, task_id = _make_brief_and_task(client, task_name, skills)
    _login(client, "admin1", "adminpass")
    cur = conn_from_client(client).execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        (task_name,),
    )
    conn_from_client(client).commit()
    agent_id = cur.lastrowid
    _confirm_assignment(
        client, task_id, "agent", agent_id, requester=("manager1", "managerpass")
    )
    return brief_id, task_id, agent_id


def conn_from_client(client):
    return client.app.state.db


def test_gc127_my_work_returns_confirmed_human_assignee_task(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    assert resp.status_code == 200, resp.text
    rows = [r for r in resp.json() if r["task_id"] == task_id]
    assert len(rows) == 1
    assert rows[0]["my_relationship"] == "assignee"
    assert rows[0]["resource_type"] == "human"
    assert rows[0]["deliverable_count"] == 0


def test_gc128_my_work_returns_confirmed_agent_requester_task(client_and_conn):
    client, _conn = client_and_conn
    _brief_id, task_id, agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    assert resp.status_code == 200, resp.text
    rows = [r for r in resp.json() if r["task_id"] == task_id]
    assert len(rows) == 1
    assert rows[0]["my_relationship"] == "requester"
    assert rows[0]["resource_type"] == "agent"
    assert rows[0]["resource_id"] == agent_id


def test_gc129_my_work_excludes_non_confirmed_assignments(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id = _make_brief_and_task(client, "디자이너")
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "미확정 후보", "role": "디자이너", "skill_tags": []},
    )
    human_id = resp.json()["id"]
    member1_id = _link_human_to_member1(client, conn, human_id)
    assert member1_id  # 연결 자체는 됨

    # 요청만 하고 승인하지 않는다 — status='requested'로 남는다.
    _login(client, "manager1", "managerpass")
    resp = client.post(
        f"/api/tasks/{task_id}/assignments",
        json={"resource_type": "human", "resource_id": human_id},
    )
    assert resp.status_code == 201

    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    assert resp.status_code == 200
    assert not [r for r in resp.json() if r["task_id"] == task_id]


def test_gc130_post_and_list_deliverable_as_human(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "초안 작성했습니다"}
    )
    assert resp.status_code == 201, resp.text

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    assert resp.status_code == 200
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["author_type"] == "human"
    assert rows[0]["status"] == "draft"
    assert rows[0]["content"] == "초안 작성했습니다"


def test_gc131_non_participant_member_forbidden(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "admin1", "adminpass")
    create_user_resp = client.post(
        "/api/users",
        json={"username": "outsider1", "password": "outsiderpass", "role": "member"},
    )
    assert create_user_resp.status_code == 201, create_user_resp.text

    _login(client, "outsider1", "outsiderpass")
    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    assert resp.status_code == 403
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "무단 작성"}
    )
    assert resp.status_code == 403


def test_gc132_admin_manager_can_view_but_not_write_deliverable(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "admin1", "adminpass")
    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    assert resp.status_code == 200  # 감독 목적 조회는 허용

    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "관리자 대리 작성"}
    )
    assert resp.status_code == 403  # 대리 작성은 금지


def test_gc133_assist_injects_matching_skill_pool_description(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(
        client, conn, skills=["조직배정관계조회"]
    )

    _login(client, "member1", "memberpass")
    with patch("hair_platform.llm.call_llm", return_value="LLM 초안") as mock_call:
        resp = client.post(f"/api/tasks/{task_id}/assist", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["draft"] == "LLM 초안"
    system_arg = mock_call.call_args.args[2]
    # 스킬 설명이 그대로 주입되는지 — 2026-11-20 개명("관계조회" →
    # "조직배정관계조회")과 함께 설명도 실제 기능(조직도·배정 현황 조회)
    # 기준으로 바뀌었다.
    assert "조직도" in system_arg and "배정 현황" in system_arg


def test_gc134_member_cannot_choose_provider_manager_can(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(f"/api/tasks/{task_id}/assist", json={"provider": "openai"})
    assert resp.status_code == 400

    # 매니저는 참가자가 아니라도 provider 지정 시도 자체는 400이 아니어야
    # 하지만(감독 관점), 참가자 판정에는 걸리지 않으므로 403이 정상이다.
    _login(client, "manager1", "managerpass")
    with patch("hair_platform.llm.call_llm", return_value="매니저 초안"):
        resp = client.post(f"/api/tasks/{task_id}/assist", json={"provider": "openai"})
    assert resp.status_code == 403  # manager1은 이 task의 참가자가 아님(400 아님)


def test_gc135_execute_agent_includes_latest_human_deliverable(client_and_conn):
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "요구사항 메모"}
    )
    # manager1은 requester지 assignee가 아니라 사람 작성 deliverable은 못 올린다
    # (참가자 관계는 있지만 human 작성만 허용 — requester도 참가자이므로
    # 실제로는 허용된다).
    assert resp.status_code == 201, resp.text

    with patch(
        "hair_platform.llm.call_llm", return_value="Agent가 만든 산출물"
    ) as mock_call:
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    # Phase 4 — 비동기화돼 202/job_id를 즉시 반환한다. TestClient는
    # BackgroundTasks를 응답 반환 전에 동기로 실행하므로(실측 확인) 이
    # 시점엔 이미 생성까지 끝나 있다.
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "running"

    prompt_arg = mock_call.call_args.args[3]
    assert "요구사항 메모" in prompt_arg

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    agent_rows = [r for r in resp.json() if r["author_type"] == "agent"]
    assert len(agent_rows) == 1
    assert agent_rows[0]["content"] == "Agent가 만든 산출물"
    assert agent_rows[0]["status"] == "pending_review"


def test_gc136_execute_agent_without_confirmed_agent_assignment_conflicts(
    client_and_conn,
):
    """확정된 Agent 배정이 없으면 409("확정 Agent 배정 없음"). 이 일을 맡은 사람(assignee)도 단일 Agent를 실행할 수
    있게 된 뒤(2026-12-06)로는 member1도 권한 검사를 지나 같은 409를 받는다(예전엔 403이 먼저 났다)."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 409

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 409


def test_gc137_deliverable_comments_use_parent_task_participant_check(
    client_and_conn,
):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(f"/api/tasks/{task_id}/deliverables", json={"content": "초안"})
    deliverable_id = resp.json()["id"]

    resp = client.post(
        f"/api/deliverables/{deliverable_id}/comments",
        json={"content": "여기 참고하세요"},
    )
    assert resp.status_code == 201, resp.text

    resp = client.get(f"/api/deliverables/{deliverable_id}/comments")
    assert resp.status_code == 200
    assert len(resp.json()) == 1
    assert resp.json()[0]["content"] == "여기 참고하세요"

    _login(client, "admin1", "adminpass")
    create_user_resp = client.post(
        "/api/users",
        json={"username": "outsider2", "password": "outsiderpass", "role": "member"},
    )
    assert create_user_resp.status_code == 201
    _login(client, "outsider2", "outsiderpass")
    resp = client.post(
        f"/api/deliverables/{deliverable_id}/comments", json={"content": "몰래"}
    )
    assert resp.status_code == 403

    # 실측 버그(2027-01-02, 직접 테스트) — admin은 같은 결과물을 읽기·결재·삭제까지
    # 할 수 있는데(GET /comments는 이미 admin/manager 예외가 있었다) 댓글 POST만 참가자가
    # 아니면 403이었다. 이 업무에 배정/초대되지 않은 admin도 댓글을 달 수 있어야 한다
    # (manager는 여전히 참가자 전용 — `test_gc235_...`가 의도적으로 지키는 대로).
    _login(client, "admin1", "adminpass")
    resp = client.post(
        f"/api/deliverables/{deliverable_id}/comments",
        json={"content": "admin 확인차 남김"},
    )
    assert resp.status_code == 201, resp.text


# ---------- Phase 2 — 산출물 승인 게이트(사용자 요청, 2026-09-28, "다음 단계 진행해줘") ----------


def _execute_agent_and_get_deliverable(
    client, task_id, requester=("manager1", "managerpass")
):
    """Phase 4 — execute-agent는 202+job_id만 즉시 돌려준다. TestClient는
    BackgroundTasks를 응답 반환 전에 동기로 실행하므로(실측 확인) 이
    시점엔 이미 job이 끝나 있다 — job을 조회해 deliverable_id를 얻는다."""
    _login(client, *requester)
    with patch("hair_platform.llm.call_llm", return_value="Agent 산출물"):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    assert resp.status_code == 200
    job = next(j for j in resp.json() if j["id"] == job_id)
    assert job["status"] == "succeeded", job
    deliverable_id = job["deliverable_id"]
    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    assert resp.status_code == 200
    row = next(d for d in resp.json() if d["id"] == deliverable_id)
    return deliverable_id, row


def test_gc138_execute_agent_creates_approval_chain_for_deliverable(client_and_conn):
    """Agent 산출물이 생기면 자동으로 결재 체인이 만들어지고, 그 결재 id가
    결과물 목록의 approval_id로 노출돼야 워크스페이스에서 바로 처리할 수
    있다."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)
    assert row["status"] == "pending_review"
    assert row["approval_id"] is not None

    resp = client.get("/api/approvals", params={"scope": "mine"})
    assert resp.status_code == 200
    matches = [a for a in resp.json() if a["id"] == row["approval_id"]]
    assert len(matches) == 1
    assert matches[0]["subject_type"] == "deliverable"


def test_gc139_self_approval_blocked_then_admin_approves(client_and_conn):
    """manager1이 execute-agent를 트리거했으므로(requested_by=manager1)
    본인은 그 산출물을 승인할 수 없다(self-approval 방지 재사용) — 다른 승인자(admin1)
    는 승인할 수 있고, 승인되면 deliverable.status='approved'로 바뀌며
    approval_id는 다시 null이 된다."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)
    deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)
    approval_id = row["approval_id"]

    _login(client, "manager1", "managerpass")
    resp = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert resp.status_code == 403

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["deliverable"] == {
        "deliverable_id": deliverable_id,
        "status": "approved",
    }

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["id"] == deliverable_id)
    assert row["status"] == "approved"
    assert row["approval_id"] is None


def test_gc186_stale_pending_read_still_blocked_at_commit(client_and_conn, monkeypatch):
    """실측 버그(2027-01-02, 실제 동시 요청으로 재현 — 30회 중 29회, 별도 프로세스로 뜬 서버에 진짜
    동시 HTTP 요청을 쏴서 확인함 — in-process `TestClient`는 요청을 내부적으로 직렬화해 같은 방식으로는
    재현되지 않는다) — `decide_approval()`의 `_check_approval_pending()`(SELECT)이 쓰기 잠금
    (`db.transaction()`의 `BEGIN IMMEDIATE`) **밖**에 있어서, 같은 승인에 거의 동시에 들어온 두
    요청이 둘 다 status='pending'을 보고 통과한 뒤 각자 UPDATE해 버렸다(승인·반려 둘 다 처리된 것처럼
    감사 기록이 남음). 그 "두 요청 다 pending을 봤다"는 상황을, 두 번째 요청에서 `_check_approval_
    pending()`이 통과하도록 monkeypatch로 그대로 재현한다 — 고치기 전엔 그 뒤 UPDATE가 그대로 먹혀
    200이 났고, `WHERE status='pending'` 가드를 넣은 지금은 커밋 단계에서 409로 막혀야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)
    deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)
    approval_id = row["approval_id"]

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert resp.status_code == 200, resp.text

    # 두 번째 요청 입장에서 "내가 읽었을 때는 아직 pending이었다"는 그 순간을 재현한다.
    monkeypatch.setattr(
        "hair_platform.routes_approvals._check_approval_pending", lambda approval: None
    )
    resp2 = client.post(
        f"/api/approvals/{approval_id}/decide",
        json={"approve": False, "reason": "다시 해 주세요"},
    )
    assert resp2.status_code == 409, resp2.text
    assert resp2.json()["detail"] == "이미 처리된 승인입니다"

    # 먼저 커밋된 승인만 반영되고, 막힌 두 번째 요청은 아무것도 바꾸지 않았어야 한다.
    final = conn.execute("SELECT status FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone()
    assert final["status"] == "approved"
    audit_rows = conn.execute(
        "SELECT action FROM audit_log WHERE subject_type = 'approval' AND subject_id = ? "
        "AND action LIKE 'approval_%'",
        (approval_id,),
    ).fetchall()
    assert [r["action"] for r in audit_rows] == ["approval_approved"]


def test_gc140_reject_sets_deliverable_status_rejected(client_and_conn):
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)
    deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)

    _login(client, "admin1", "adminpass")
    resp = client.post(
        f"/api/approvals/{row['approval_id']}/decide", json={"approve": False, "reason": "다시 해 주세요"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["deliverable"]["status"] == "rejected"

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["id"] == deliverable_id)
    assert row["status"] == "rejected"
    assert row["approval_id"] is None


def test_gc141_deliverable_approval_appears_in_admin_inbox(client_and_conn):
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)
    _deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/approvals", params={"scope": "inbox"})
    assert resp.status_code == 200
    matches = [a for a in resp.json() if a["id"] == row["approval_id"]]
    assert len(matches) == 1
    assert matches[0]["subject_type"] == "deliverable"


def test_gc142_human_draft_deliverable_never_has_approval_id(client_and_conn):
    """사람이 작성한 deliverable은 생성 직후(아직 'draft')엔 승인 게이트
    대상이 아니다 — approval_id가 null이어야 한다. `submit_deliverable()`로
    명시적으로 제출해야만 결재 체인이 붙는다(아래 테스트들)."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    assert resp.status_code == 201

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["author_type"] == "human")
    assert row["status"] == "draft"
    assert row["approval_id"] is None


# ---------- Phase 2 후속 — 사람 deliverable 제출/승인(라이브 시나리오 실행에서
# 발견한 갭 보완) ----------


def test_gc172_submit_human_deliverable_creates_approval_chain(client_and_conn):
    """member1이 본인 draft를 제출하면 Agent 경로와 같은 결재 체인이 붙고,
    admin 결재함(scope=inbox)에도 뜬다."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]

    resp = client.post(f"/api/deliverables/{deliverable_id}/submit")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"deliverable_id": deliverable_id, "status": "pending_review"}

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["id"] == deliverable_id)
    assert row["status"] == "pending_review"
    assert row["approval_id"] is not None

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/approvals", params={"scope": "inbox"})
    assert resp.status_code == 200
    matches = [a for a in resp.json() if a["id"] == row["approval_id"]]
    assert len(matches) == 1
    assert matches[0]["subject_type"] == "deliverable"


def test_gc173_admin_approves_submitted_human_deliverable(client_and_conn):
    """제출된 사람 deliverable도 Agent 산출물과 똑같은 승인 경로로
    'approved'가 되고 approval_id가 다시 null이 된다(같은 결재 로직
    재사용을 실측 확인)."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]
    client.post(f"/api/deliverables/{deliverable_id}/submit")

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    approval_id = next(d for d in resp.json() if d["id"] == deliverable_id)[
        "approval_id"
    ]

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["deliverable"] == {
        "deliverable_id": deliverable_id,
        "status": "approved",
    }

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["id"] == deliverable_id)
    assert row["status"] == "approved"
    assert row["approval_id"] is None


def test_gc174_only_author_can_submit_own_human_deliverable(client_and_conn):
    """대리 제출 금지 — `create_deliverable()`의 본인만 원칙을 제출에도
    그대로 적용한다. 관리자도 남 대신 제출 못 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]

    _login(client, "admin1", "adminpass")
    resp = client.post(f"/api/deliverables/{deliverable_id}/submit")
    assert resp.status_code == 403


def test_gc175_agent_deliverable_cannot_be_submitted(client_and_conn):
    """Agent 산출물은 생성 즉시 자동으로 결재 체인이 붙으므로,
    `submit_deliverable()`의 대상이 아니다(400)."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)
    deliverable_id, _row = _execute_agent_and_get_deliverable(client, task_id)

    _login(client, "manager1", "managerpass")
    resp = client.post(f"/api/deliverables/{deliverable_id}/submit")
    assert resp.status_code == 400


def test_gc176_cannot_resubmit_already_submitted_deliverable(client_and_conn):
    """제출→승인 체인을 우회해 같은 deliverable을 두 번 제출할 수 없다
    (같은 원칙 — 이미 처리된 것의 재처리 금지)."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]
    resp = client.post(f"/api/deliverables/{deliverable_id}/submit")
    assert resp.status_code == 200

    resp = client.post(f"/api/deliverables/{deliverable_id}/submit")
    assert resp.status_code == 409


# ---------- 업무 결과물 확인 개선 — 사용자 요청(2026-09-29, "각 업무의
# 결과물을 어떻게 확인하는지... 분석하고 부족한 기능을 개선해줘") ----------


def test_gc177_my_work_reports_no_status_before_any_deliverable(client_and_conn):
    """결과물이 하나도 없는 task는 latest_status=None,
    has_final_result=False여야 한다(아직 시작 전과 "다 됐는데 확인
    안 함"을 구분할 수 있어야 함)."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["latest_status"] is None
    assert row["has_final_result"] is False


def test_gc178_my_work_reflects_approved_final_result(client_and_conn):
    """제출→승인까지 마치면 "내 업무" 목록만 보고도(워크스페이스를 열지
    않고도) 최종 결과물이 나왔다는 걸 알 수 있어야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]
    client.post(f"/api/deliverables/{deliverable_id}/submit")

    tasks_resp = client.get(f"/api/tasks/{task_id}/deliverables")
    approval_id = next(d for d in tasks_resp.json() if d["id"] == deliverable_id)[
        "approval_id"
    ]

    _login(client, "admin1", "adminpass")
    client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})

    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["latest_status"] == "approved"
    assert row["has_final_result"] is True


def test_gc179_rejected_deliverable_is_not_reported_as_final_result(client_and_conn):
    """반려된 결과물은 "최종 결과물"로 잡히면 안 된다 — 아직 다시
    작업해야 하는 상태다."""
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    deliverable_id = resp.json()["id"]
    client.post(f"/api/deliverables/{deliverable_id}/submit")

    tasks_resp = client.get(f"/api/tasks/{task_id}/deliverables")
    approval_id = next(d for d in tasks_resp.json() if d["id"] == deliverable_id)[
        "approval_id"
    ]

    _login(client, "admin1", "adminpass")
    client.post(f"/api/approvals/{approval_id}/decide", json={"approve": False, "reason": "다시 해 주세요"})

    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["latest_status"] == "rejected"
    assert row["has_final_result"] is False


def test_gc180_brief_task_list_exposes_completion_summary(client_and_conn):
    """브리프의 할 일 목록에서도(워크스페이스를 열지 않고도) 결과물
    진행 상태·최종 결과물 여부를 확인할 수 있어야 한다."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    resp = client.get(f"/api/briefs/{_brief_id}/tasks")
    assert resp.status_code == 200, resp.text
    row = next(t for t in resp.json() if t["id"] == task_id)
    assert row["deliverable_count"] == 0
    assert row["latest_status"] is None
    assert row["has_final_result"] is False

    _execute_agent_and_get_deliverable(client, task_id)
    resp = client.get(f"/api/briefs/{_brief_id}/tasks")
    row = next(t for t in resp.json() if t["id"] == task_id)
    assert row["deliverable_count"] == 1
    assert row["latest_status"] == "pending_review"
    assert row["has_final_result"] is False


# ---------- active_job(진행 중 표시) — 사용자 요청(2026-11-12, "업무를
# 요청하고, 협업공간에서 진행과정과 결과물 확인이 어려워(숨겨져 있는
# 느낌)") ----------


def test_gc181_my_work_shows_active_job_running_for_agent_execution_job(
    client_and_conn,
):
    """결과물이 아직 없어도(latest_status=None) agent_execution_jobs에
    running 행이 있으면 "아직 없음"이 아니라 "실행 중"으로 구분돼야
    한다 — 요청만 하고 방치된 것과 지금 돌고 있는 것을 구분하는 핵심
    신호."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    conn.execute(
        "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
        "VALUES (?, 1, 'running')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["latest_status"] is None
    assert row["active_job"] == "running"


def test_gc182_my_work_shows_active_job_running_for_crew_run(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    conn.execute(
        "INSERT INTO crew_runs (task_id, kind, requested_by, agent_ids, process) "
        "VALUES (?, 'adhoc', 1, '[]', 'sequential')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["active_job"] == "running"


def test_gc183_my_work_shows_active_job_paused_for_approval_for_pipeline_run(
    client_and_conn,
):
    """파이프라인이 사람 승인을 기다리는 중(paused_for_approval)이면
    "실행 중"과는 구분되는 "승인 대기 중"으로 보여야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    conn.execute(
        "INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) "
        "VALUES (1, ?, 1, 'paused_for_approval')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["active_job"] == "paused_for_approval"


def test_gc184_my_work_active_job_is_none_once_job_finished(client_and_conn):
    """끝난 job(succeeded/completed)은 "실행 중"으로 잘못 뜨면 안 된다
    — 회귀 가드."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    conn.execute(
        "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
        "VALUES (?, 1, 'succeeded')",
        (task_id,),
    )
    conn.execute(
        "INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) "
        "VALUES (1, ?, 1, 'completed')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    row = next(r for r in resp.json() if r["task_id"] == task_id)
    assert row["active_job"] is None


def test_gc185_brief_task_list_also_exposes_active_job(client_and_conn):
    """업무 요청 탭의 할 일 목록(`GET /api/briefs/{id}/tasks`)도 같은
    `task_completion_summary()`를 쓰므로 "내 업무"와 똑같이 active_job이
    보여야 한다 — 요청을 제출한 그 화면에서 바로 진행 상황을 볼 수
    있어야 한다는 게 이번 개선의 핵심."""
    client, conn = client_and_conn
    brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    conn.execute(
        "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
        "VALUES (?, 1, 'running')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get(f"/api/briefs/{brief_id}/tasks")
    row = next(t for t in resp.json() if t["id"] == task_id)
    assert row["active_job"] == "running"


# ---------- Phase 3 — Agent 평가 인라인 연결(사용자 요청, 2026-09-28, "Phase 3 진행해줘") ----------


def test_gc143_execute_agent_records_gate_scores_on_deliverable(client_and_conn):
    """Agent 산출물이 생기면 그 자리에서 Gate A-G가 측정돼 `evaluation`으로
    함께 노출돼야 한다 — 사람이 쓴 deliverable은 애초에 평가 대상이 아니라
    항상 evaluation=None이다."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _deliverable_id, row = _execute_agent_and_get_deliverable(client, task_id)
    assert row["evaluation"] is not None
    gate_scores = row["evaluation"]["gate_scores"]
    assert set(gate_scores.keys()) == {"A", "B", "C", "D", "E", "F", "G"}
    for gate in gate_scores.values():
        assert set(gate.keys()) >= {"score", "status", "passed"}
    assert row["evaluation"]["tcr"] is not None


def test_gc144_human_deliverable_has_no_evaluation(client_and_conn):
    client, conn = client_and_conn
    _brief_id, task_id, _human_id = _setup_human_assignee_task(client, conn)

    _login(client, "member1", "memberpass")
    resp = client.post(
        f"/api/tasks/{task_id}/deliverables", json={"content": "사람이 쓴 초안"}
    )
    assert resp.status_code == 201

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["author_type"] == "human")
    assert row["evaluation"] is None


def test_gc145_aggregate_agent_score_averages_across_evaluations(client_and_conn):
    """`agent_pool.performance_score`(관리자 수동)와 별도로, 자동 측정치는
    그 Agent가 만든 모든 deliverable의 평가를 평균 낸다 — 평가 이력이
    없으면 None(수동 값만 있다는 뜻)."""
    from hair_platform import agent_evaluation

    client, conn = client_and_conn
    _brief_id, task_id, agent_id = _setup_agent_requester_task(client)

    assert agent_evaluation.aggregate_agent_score(conn, agent_id) is None

    _execute_agent_and_get_deliverable(client, task_id)
    _execute_agent_and_get_deliverable(client, task_id)

    agg = agent_evaluation.aggregate_agent_score(conn, agent_id)
    assert agg is not None
    assert agg["sample_count"] == 2
    assert set(agg["gate_averages"].keys()) == {"A", "B", "C", "D", "E", "F", "G"}


# ---------- Phase 4 — execute-agent 비동기화(사용자 요청, 2026-09-28, "Phase 4 진행해줘") ----------


def test_gc146_execute_agent_returns_202_then_job_succeeds(client_and_conn):
    """202로 즉시 응답하고, job을 폴링하면 완료 후 deliverable_id가 채워진
    'succeeded' 상태를 볼 수 있어야 한다."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    with patch("hair_platform.llm.call_llm", return_value="비동기 산출물"):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    assert resp.json()["status"] == "running"

    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    assert resp.status_code == 200
    job = next(j for j in resp.json() if j["id"] == job_id)
    assert job["status"] == "succeeded"
    assert job["error"] is None
    assert job["deliverable_id"] is not None

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    row = next(d for d in resp.json() if d["id"] == job["deliverable_id"])
    assert row["content"] == "비동기 산출물"
    assert row["status"] == "pending_review"


def test_gc147_failed_execution_records_error_and_leaves_no_deliverable(
    client_and_conn,
):
    """LLM 호출이 실패하면 job이 'failed'+에러 메시지로 남아야 하고,
    deliverable도 결재 체인도 생기지 않아야 한다(성공 시 부분 상태가
    남지 않는다는 기존 불변식이 비동기 경로에서도 지켜져야 함)."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    with patch("hair_platform.llm.call_llm", side_effect=RuntimeError("모의 API 장애")):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    job = next(j for j in resp.json() if j["id"] == job_id)
    assert job["status"] == "failed"
    assert "모의 API 장애" in job["error"]
    assert job["deliverable_id"] is None

    resp = client.get(f"/api/tasks/{task_id}/deliverables")
    assert [d for d in resp.json() if d["author_type"] == "agent"] == []
    assert (
        conn.execute(
            "SELECT COUNT(*) AS c FROM approvals WHERE subject_type = 'deliverable'"
        ).fetchone()["c"]
        == 0
    )


def test_gc148_execution_jobs_endpoint_respects_participant_rbac(client_and_conn):
    """결과물 타임라인 조회와 같은 권한 규칙 — 참가자/매니저/관리자만
    job 목록을 볼 수 있고, 무관한 사용자는 403."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/users",
        json={"username": "outsider3", "password": "outsiderpass", "role": "member"},
    )
    assert resp.status_code == 201
    _login(client, "outsider3", "outsiderpass")
    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    assert resp.status_code == 403

    _login(client, "manager1", "managerpass")
    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    assert resp.status_code == 200
    assert resp.json() == []


# ---------- Phase 1-4 리뷰(사용자 요청, 2026-09-28, "Phase1~4까지... 분석하고 개선해줘") ----------


def test_gc149_human_assignee_and_agent_requester_coexist_confirmed(client_and_conn):
    """실측으로 발견한 크로스-Phase 버그 — 사람 당사자를 먼저 confirmed한
    뒤 같은 task에 Agent 배정도 confirmed하면(협업 워크스페이스의 핵심
    시나리오), 예전 "재배치" 로직이 resource_type을 구분하지 않아
    먼저 확정된 사람 배정이 조용히 superseded 됐었다 — 이제는 서로 다른
    resource_type끼리는 supersede하지 않아야 한다."""
    client, conn = client_and_conn
    brief_id, task_id = _make_brief_and_task(client, "겸용 업무")
    assert brief_id

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "겸용 사람", "role": "겸용 업무", "skill_tags": []},
    )
    human_id = resp.json()["id"]
    _link_human_to_member1(client, conn, human_id)
    _confirm_assignment(
        client, task_id, "human", human_id, requester=("manager1", "managerpass")
    )

    cur = conn_from_client(client).execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        ("겸용 업무",),
    )
    conn_from_client(client).commit()
    agent_id = cur.lastrowid
    _confirm_assignment(
        client, task_id, "agent", agent_id, requester=("manager1", "managerpass")
    )

    rows = conn.execute(
        "SELECT resource_type, status FROM assignments WHERE task_id = ?", (task_id,)
    ).fetchall()
    statuses = {r["resource_type"]: r["status"] for r in rows}
    assert statuses == {"human": "confirmed", "agent": "confirmed"}

    # task_participant_relationship()도 둘 다 정상적으로 인식해야 한다.
    _login(client, "member1", "memberpass")
    resp = client.get("/api/my-work")
    rel = next(r for r in resp.json() if r["task_id"] == task_id)
    assert rel["my_relationship"] == "assignee"

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/my-work")
    rel = next(r for r in resp.json() if r["task_id"] == task_id)
    assert rel["my_relationship"] == "requester"


def test_gc150_explicit_replace_within_same_resource_type_still_supersedes(
    client_and_conn,
):
    """**정정(2026-10-06, 다자간 팀 협업 기획 Phase 1+2)**: 같은
    resource_type을 다시 confirmed해도 더 이상 자동으로는 supersede
    안 된다("다중 confirmed 허용" 사용자 결정) — 명시적으로
    `replaces_assignment_id`를 줘야만 교체된다. 원래 이 테스트는 "자동으로
    여전히 supersede되는지"였지만, 이제는 "명시하면 여전히 supersede
    가능한지"로 의미가 바뀌었다."""
    client, conn = client_and_conn
    brief_id, task_id = _make_brief_and_task(client, "재배치 업무")
    assert brief_id

    _login(client, "admin1", "adminpass")
    resp_a = client.post(
        "/api/human-pool",
        json={"name": "후보A", "role": "재배치 업무", "skill_tags": []},
    )
    human_a = resp_a.json()["id"]
    assignment_a = _confirm_assignment(
        client, task_id, "human", human_a, requester=("manager1", "managerpass")
    )

    resp_b = client.post(
        "/api/human-pool",
        json={"name": "후보B", "role": "재배치 업무", "skill_tags": []},
    )
    human_b = resp_b.json()["id"]
    _confirm_assignment(
        client,
        task_id,
        "human",
        human_b,
        requester=("manager1", "managerpass"),
        replaces_assignment_id=assignment_a,
    )

    rows = {
        r["resource_id"]: r["status"]
        for r in conn.execute(
            "SELECT resource_id, status FROM assignments WHERE task_id = ? "
            "AND resource_type = 'human'",
            (task_id,),
        ).fetchall()
    }
    assert rows[human_a] == "superseded"
    assert rows[human_b] == "confirmed"


def test_gc151_orphaned_running_jobs_are_reaped_on_startup(client_and_conn):
    """실측으로 발견한 갭 — 서버 프로세스가 실행 도중 죽으면 `running`
    job이 영원히 남아 해당 task의 실행 버튼이 복구 불가능하게 막힌다.
    `create_app()`이 기동 시점에 `reap_orphaned_execution_jobs()`로
    이걸 정리해야 한다."""
    from hair_platform import deliverable_execution
    from hair_platform.app import create_app

    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    # 프로세스가 죽어 'running'으로 멈춘 상황을 흉내낸다.
    conn.execute(
        "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
        "VALUES (?, 1, 'running')",
        (task_id,),
    )
    conn.commit()

    # 직접 호출로도 확인.
    reaped = deliverable_execution.reap_orphaned_execution_jobs(conn)
    assert reaped == 1
    row = conn.execute(
        "SELECT status, error FROM agent_execution_jobs WHERE task_id = ?", (task_id,)
    ).fetchone()
    assert row["status"] == "failed"
    assert row["error"]

    # create_app() 기동 경로에도 실제로 연결돼 있는지 별도 DB 파일로 확인.
    import tempfile

    with tempfile.NamedTemporaryFile(suffix=".db") as tmp:
        from hair_platform import db as db_mod

        setup_conn = db_mod.get_connection(tmp.name)
        db_mod.init_schema(setup_conn)
        setup_conn.execute(
            "INSERT INTO users (username, password_hash, role) VALUES ('u', 'h', 'admin')"
        )
        setup_conn.execute(
            "INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (1, 't', '[]')"
        )
        setup_conn.execute(
            "INSERT INTO tasks (brief_id, role_name, required_skills) "
            "VALUES (1, 't', '[]')"
        )
        setup_conn.execute(
            "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
            "VALUES (1, 1, 'running')"
        )
        setup_conn.commit()
        setup_conn.close()

        app = create_app(tmp.name)
        row = app.state.db.execute("SELECT status FROM agent_execution_jobs").fetchone()
        assert row["status"] == "failed"


def test_gc152_agent_pool_endpoint_exposes_auto_evaluation(client_and_conn):
    """실측으로 발견한 갭 — Phase 3가 만든 `aggregate_agent_score()`가
    `GET /api/agent-pool` 응답의 `auto_evaluation`으로 실제 노출되는지
    확인한다(이전까지는 어떤 API에도 연결돼 있지 않아 테스트 말고는
    아무도 못 보는 죽은 코드였다)."""
    client, _conn = client_and_conn
    _brief_id, task_id, agent_id = _setup_agent_requester_task(client)

    _login(client, "admin1", "adminpass")
    resp = client.get("/api/agent-pool")
    assert resp.status_code == 200
    row = next(a for a in resp.json() if a["id"] == agent_id)
    assert row["auto_evaluation"] is None  # 아직 평가 이력 없음

    _execute_agent_and_get_deliverable(client, task_id)

    resp = client.get("/api/agent-pool")
    row = next(a for a in resp.json() if a["id"] == agent_id)
    assert row["auto_evaluation"]["sample_count"] == 1
    assert set(row["auto_evaluation"]["gate_averages"].keys()) == {
        "A",
        "B",
        "C",
        "D",
        "E",
        "F",
        "G",
    }


def test_gc154_execute_agent_rejects_duplicate_trigger_while_running(client_and_conn):
    """실측으로 발견한 갭(리뷰 2회차) — `start_agent_execution()`은 같은
    task에 이미 'running' job이 있어도 확인 없이 새 job을 또 만들었다.
    Web UI 버튼 비활성화는 클라이언트 쪽 가드일 뿐이라 빠른 연속
    클릭·다른 탭·직접 API 호출로는 우회된다 — 같은 트리거로 실제 LLM
    호출이 두 번 나가는(비용 이중 지출) 걸 서버 쪽에서도 막아야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    # 다른 요청이 이미 실행 중인 상황을 흉내낸다(TestClient는
    # BackgroundTasks를 동기 실행해 정상 경로로는 이 상태를 관찰할 수
    # 없으므로 직접 만든다).
    conn.execute(
        "INSERT INTO agent_execution_jobs (task_id, requested_by, status) "
        "VALUES (?, 1, 'running')",
        (task_id,),
    )
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 409, resp.text
    assert "실행 중" in resp.json()["detail"]

    # 여전히 job이 하나뿐이어야 한다(두 번째가 실제로 안 생겼는지).
    jobs = conn.execute(
        "SELECT COUNT(*) AS c FROM agent_execution_jobs WHERE task_id = ?", (task_id,)
    ).fetchone()
    assert jobs["c"] == 1


def test_gc155_failed_job_shows_friendly_message_for_known_errors(client_and_conn):
    """실측으로 발견한 갭(리뷰 2회차) — Agent가 트리거 시점 이후, 실제
    실행 전에 오프보딩되면 `agent_runtime.execute_agent()`가 내부 코드
    문자열("agent_not_active")을 그대로 던진다. 그게 그대로 Web UI에
    노출되지 않고 사람이 읽을 수 있는 문구로 바뀌어야 한다."""
    from hair_platform import deliverable_execution

    client, conn = client_and_conn
    _brief_id, task_id, agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    manager1_id = conn.execute(
        "SELECT id FROM users WHERE username = 'manager1'"
    ).fetchone()["id"]
    job = deliverable_execution.start_agent_execution(
        conn, task_id, manager1_id, allow_supervisor_override=True
    )

    # 트리거 이후, 실제 실행 전에 오프보딩됐다고 가정.
    conn.execute(
        "UPDATE agent_pool SET status = 'deprecated' WHERE id = ?", (agent_id,)
    )
    conn.commit()

    deliverable_execution.run_agent_execution_job(
        conn,
        job["job_id"],
        task_id,
        job["agent_id"],
        manager1_id,
        job["role_name"],
        job["prompt"],
        None,
        None,
    )

    row = conn.execute(
        "SELECT status, error FROM agent_execution_jobs WHERE id = ?", (job["job_id"],)
    ).fetchone()
    assert row["status"] == "failed"
    assert (
        row["error"] == "에이전트가 더 이상 활성 상태가 아닙니다(오프보딩됐을 수 있습니다)"
    )


def test_gc185_deprecated_agent_cannot_start_new_execution(client_and_conn):
    """실측 버그(2027-01-02, 직접 테스트) — `test_gc155`는 "job을 만든 뒤 실행 전에 오프보딩"만
    다뤘다. 그보다 훨씬 흔한 경우(에이전트를 먼저 긴급정지/퇴역시킨 뒤, 그 배정이 그대로 남아있는
    업무에서 실행을 *새로* 거는 경우)는 `start_agent_execution()`이 `agent_pool.status`를 전혀
    확인하지 않아 그대로 실행됐다 — 팀/즉석 Crew 실행 경로는 이미 `status='active'`만 허용하는데
    단일 Agent 실행 경로만 빠져 있었다(22장·`agent_ownership.py`의 "halted면 모든 실행을 막는다"는
    약속과 실제 동작이 어긋났다)."""
    client, conn = client_and_conn
    _brief_id, task_id, agent_id = _setup_agent_requester_task(client)

    conn.execute("UPDATE agent_pool SET status = 'deprecated' WHERE id = ?", (agent_id,))
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 409, resp.text
    assert "퇴역" in resp.json()["detail"]
    assert conn.execute(
        "SELECT COUNT(*) AS c FROM agent_execution_jobs WHERE task_id = ?", (task_id,)
    ).fetchone()["c"] == 0


def test_gc156_failed_execution_is_recorded_in_audit_log(client_and_conn):
    """실측으로 발견한 갭(리뷰 3회차) — 관례상 `decide_approval()`은
    승인/반려 둘 다 감사로그에 남기는데(`f"approval_{new_status}"`),
    Agent 실행 실패는 성공(`deliverable_created`)과 달리 감사로그가
    전혀 없었다 — HOTL 감독자가 "이 Agent 실행이 왜/언제 실패했는지"를
    감사로그 화면에서 볼 방법이 없었다."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    with patch("hair_platform.llm.call_llm", side_effect=RuntimeError("모의 API 장애")):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    row = conn.execute(
        "SELECT action, subject_type, subject_id FROM audit_log "
        "WHERE action = 'agent_execution_failed' AND subject_id = ?",
        (job_id,),
    ).fetchone()
    assert row is not None
    assert row["subject_type"] == "agent_execution_jobs"


# ---------- AI 에이전트 실행 권한 사전 확인 — 사용자 요청(2026-09-29,
# 스크린샷으로 보고한 "이 업무의 협업 워크스페이스에 접근할 권한이
# 없습니다") ----------


def _setup_human_assignee_and_agent_requester_task(client, conn):
    """member1이 사람 당사자(assignee)이고 manager1이 Agent 배정을
    요청(requester)한 task를 만든다 — 위와 같은 협업 구조지만, 이번엔
    "human assignee가 Agent 실행 버튼을 눌러도 되는가"를 확인하는 데
    쓴다(사람 당사자는 Agent 요청자가 아니므로 실행 권한이 없어야 함)."""
    brief_id, task_id = _make_brief_and_task(client, "겸용 업무 2")
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "겸용 사람 2", "role": "겸용 업무 2", "skill_tags": []},
    )
    human_id = resp.json()["id"]
    _link_human_to_member1(client, conn, human_id)
    _confirm_assignment(
        client, task_id, "human", human_id, requester=("manager1", "managerpass")
    )
    cur = conn_from_client(client).execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', 'active')",
        ("겸용 업무 2",),
    )
    conn_from_client(client).commit()
    agent_id = cur.lastrowid
    _confirm_assignment(
        client, task_id, "agent", agent_id, requester=("manager1", "managerpass")
    )
    return brief_id, task_id, agent_id


def test_gc182_human_assignee_is_execution_eligible(
    client_and_conn,
):
    """이 일을 맡은 사람(assignee)도 단일 Agent를 실행한다(2026-12-06 — 바뀐 규칙: 여러 에이전트·파이프라인은 되는데 가장
    싼 단일 실행만 막혀 있었다). 사전 확인과 실제 실행이 일치해야 한다는 원래 취지는 그대로."""
    from unittest.mock import patch

    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_human_assignee_and_agent_requester_task(
        client, conn
    )

    _login(client, "member1", "memberpass")
    resp = client.get(f"/api/tasks/{task_id}/execution-permission")
    assert resp.status_code == 200, resp.text
    assert {k: resp.json()[k] for k in ("eligible", "reason", "can_write", "view_only")} == {
        "eligible": True, "reason": None, "can_write": True, "view_only": False}

    with patch("hair_platform.job_queue.enqueue", return_value=1):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text


def test_gc183_requester_and_supervisor_are_execution_eligible(client_and_conn):
    """Agent 배정을 요청한 사람(manager1)과 감독자(admin1)는 실제
    참가자 관계와 무관하게 실행 가능해야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_human_assignee_and_agent_requester_task(
        client, conn
    )

    _login(client, "manager1", "managerpass")
    resp = client.get(f"/api/tasks/{task_id}/execution-permission")
    assert {k: resp.json()[k] for k in ("eligible", "reason")} == {"eligible": True, "reason": None}

    _login(client, "admin1", "adminpass")
    resp = client.get(f"/api/tasks/{task_id}/execution-permission")
    assert {k: resp.json()[k] for k in ("eligible", "reason")} == {"eligible": True, "reason": None}


def test_gc184_no_confirmed_agent_assignment_is_not_execution_eligible(
    client_and_conn,
):
    """확정된 Agent 배정 자체가 없으면 요청자/감독자여도 실행할 수 없다
    — 이유가 "not_requester"가 아니라 "no_confirmed_agent"로 구분돼야
    웹 UI가 정확한 안내 문구를 보여줄 수 있다."""
    client, _conn = client_and_conn
    _brief_id, task_id = _make_brief_and_task(client, "미배정 업무")

    _login(client, "manager1", "managerpass")
    resp = client.get(f"/api/tasks/{task_id}/execution-permission")
    assert {k: resp.json()[k] for k in ("eligible", "reason")} == {"eligible": False, "reason": "no_confirmed_agent"}


# ---------- Tool/Skill 그라운딩 근거 노출 — 사용자 요청(2026-09-29,
# "Tool, Skill을 적극 활용하는 시나리오를 기획해 진행해줘", 라이브 실행
# 중 발견한 갭) ----------


def _fake_openai_embeddings(vectors: dict[str, list[float]]):
    """텍스트별 고정 벡터를 돌려주는 가짜 OpenAI 임베딩 클라이언트
    (test_phase12_crewai_vectordb_graphdb.py와 같은 패턴)."""

    # 실측으로 발견 — 등록 안 된 입력(예: 실제 검색 쿼리 프롬프트)에
    # 기본값으로 다른 차원의 벡터를 주면 `_cosine_similarity()`의
    # `zip(a, b, strict=True)`가 차원 불일치로 예외를 던진다. 색인한
    # 벡터와 같은 차원(2)의 0벡터를 기본값으로 써서 "매칭 안 됨"을
    # 안전하게 표현한다(코사인 유사도 0, 크래시 없음).
    def _create(model, input):
        vec = vectors.get(input) or next((v for k, v in vectors.items() if input.startswith(k)), [0.0, 0.0])
        item = MagicMock()
        item.embedding = vec
        resp = MagicMock()
        resp.data = [item]
        return resp

    client = MagicMock()
    client.embeddings.create.side_effect = _create
    return client


def test_gc189_execute_agent_records_and_exposes_retrieved_context(client_and_conn):
    """실측으로 발견한 갭 — VectorDB 그라운딩이 실제로 뭘
    검색해 프롬프트에 넣었는지 실행 후엔 어디서도 확인할 수 없었다.
    `agent_execution_jobs.retrieved_context`에 남기고 job 조회 응답으로
    노출해야 한다."""
    client, conn = client_and_conn
    _brief_id, task_id = _make_brief_and_task(client, "정책 문의 응답", ["내부지식검색"])
    _login(client, "admin1", "adminpass")
    cur = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[\"내부지식검색\"]', 'active')",
        ("정책 문의 응답",),
    )
    conn.commit()
    agent_id = cur.lastrowid
    _confirm_assignment(
        client, task_id, "agent", agent_id, requester=("manager1", "managerpass")
    )

    # 사용자 요청(2026-11-03, "RAG 검색 품질 향상... 우선순위를 정해
    # 진행해줘")으로 `vectorstore.search()`가 관련성 임계값(기본
    # min_score=0.2, 원시 코사인 기준)을 도입했다 — 실제 실행 경로의
    # 검색 쿼리(`deliverable_execution.start_agent_execution()`이 만드는
    # "'{role_name}' 업무를 수행하세요(필요 스킬: ...)." 프롬프트)에도
    # 가짜 임베딩을 등록해둬야 한다. 등록 안 된 입력은 `_fake_openai_
    # embeddings()`가 0벡터로 반환해(아래 helper 주석 참고) 코사인이
    # 0이 되어 새 임계값에 걸러진다 — 이전엔 임계값이 없어 0건이어도
    # 무조건 반환됐지만, 지금은 "실제로 관련 있는 척" 벡터를 줘야
    # 그라운딩이 성립한다.
    fake_client = _fake_openai_embeddings(
        {
            "원격근무는 3개월 수습 기간 중 사용할 수 없다": [1.0, 0.0],
            "'정책 문의 응답' 업무를 수행하세요(필요 스킬: 내부지식검색).": [0.95, 0.05],
        }
    )
    with patch("openai.OpenAI", return_value=fake_client):
        # 지식 시드 — `agent_runtime.index_knowledge()`는 2026-11-20에
        # 삭제됐다(지식베이스 등록 체계 개편). 이 테스트의 관심사는 "실행
        # 경로가 지식을 검색해 근거로 남기는가"라, 저수준 색인으로 바로 심는다.
        vectorstore.index_text(conn, None, "원격근무는 3개월 수습 기간 중 사용할 수 없다")

    _login(client, "manager1", "managerpass")
    with (
        patch("openai.OpenAI", return_value=fake_client),
        patch(
            "hair_platform.llm.call_llm", return_value="수습 기간 중이라 불가합니다."
        ),
    ):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]

    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    job = next(j for j in resp.json() if j["id"] == job_id)
    assert job["status"] == "succeeded", job
    assert job["retrieved_context"] is not None
    assert "원격근무는 3개월 수습 기간 중 사용할 수 없다" in job["retrieved_context"]


def test_gc190_execute_agent_without_matching_skill_leaves_retrieved_context_null(
    client_and_conn,
):
    """vectordb/graphdb 스킬이 없는 일반 Agent는 그라운딩 자체가 없으므로
    `retrieved_context`가 `None`이어야 한다(무의미한 빈 문자열이 아니라
    "애초에 검색 안 함"과 "검색했는데 0건"을 구분)."""
    client, _conn = client_and_conn
    _brief_id, task_id, _agent_id = _setup_agent_requester_task(client)

    _login(client, "manager1", "managerpass")
    with patch("hair_platform.llm.call_llm", return_value="일반 응답"):
        resp = client.post(f"/api/tasks/{task_id}/execute-agent", json={})
    job_id = resp.json()["job_id"]

    resp = client.get(f"/api/tasks/{task_id}/agent-execution-jobs")
    job = next(j for j in resp.json() if j["id"] == job_id)
    assert job["status"] == "succeeded", job
    assert job["retrieved_context"] is None


# ---------- Human Pool 등록 시점 계정 연결(사용자 보고, 2026-10-06) ----------
# "사람 인력으로 등록되어 있지만 사용자 관리에 등록되지 않은 경우 로그인도
# 안 돼 일을 할 수 없다" — Human Pool 등록이 로그인 계정과 완전히 무관해서
# 매칭·배정·승인이 경고 없이 다 통과되던 구조적 갭을
# 메운다. "사용자 관리"로 계정을 먼저 만들고, "사람 인력 등록"에서 그
# 계정을 골라 바로 연결하는 흐름을 지원한다.


def test_gc211_users_names_endpoint_exposes_minimal_fields_to_admin_and_manager(
    client_and_conn,
):
    """`/api/users`(ADMIN 전용)와 달리 `/api/users/names`는 "사람 인력
    등록" 화면과 같은 권한 범위(ADMIN/MANAGER)로 열리고, 연결 용도로
    필요한 최소 필드(id/username/role)만 돌려준다. 비활성 계정은
    연결 대상이 아니므로 제외한다."""
    client, conn = client_and_conn
    conn.execute("UPDATE users SET is_active = 0 WHERE username = 'viewer1'")
    conn.commit()

    _login(client, "manager1", "managerpass")
    resp = client.get("/api/users/names")
    assert resp.status_code == 200, resp.text
    names = {row["username"] for row in resp.json()}
    assert {"admin1", "manager1", "member1"} <= names
    assert "viewer1" not in names  # 비활성화됨
    assert set(resp.json()[0].keys()) == {"id", "username", "role"}

    _login(client, "member1", "memberpass")
    resp = client.get("/api/users/names")
    assert resp.status_code == 403  # Human Pool 등록 권한이 없는 role


def test_gc212_create_human_pool_links_user_id_at_registration(client_and_conn):
    """등록 시점에 바로 `user_id`를 넘기면, 이전처럼 "등록 → 별도로
    계정 연결" 두 단계를 거치지 않고 한 번에 로그인 계정과 연결된
    Human Pool 레코드가 만들어져야 한다."""
    client, conn = client_and_conn
    member1_id = _member1_id(conn)

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "김과장", "role": "백엔드 개발자", "user_id": member1_id},
    )
    assert resp.status_code == 201, resp.text
    human_id = resp.json()["id"]

    resp = client.get("/api/human-pool")
    row = next(r for r in resp.json() if r["id"] == human_id)
    assert row["user_id"] == member1_id


def test_gc213_create_human_pool_rejects_unknown_user_id(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "김과장", "role": "백엔드 개발자", "user_id": 999999},
    )
    assert resp.status_code == 404


def test_gc214_create_and_patch_human_pool_reject_double_linking_same_account(
    client_and_conn,
):
    """같은 계정이 두 Human Pool 레코드에 동시에 연결되면
    `WHERE user_id = ?` 기반 조회(`/api/my-work` 등)가 둘 중 하나만
    조용히 골라, 다른 한쪽은 영원히 안 보이게 된다 — 생성·수정(PATCH)
    양쪽 경로 다 막아야 한다."""
    client, conn = client_and_conn
    member1_id = _member1_id(conn)

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={"name": "김과장", "role": "백엔드 개발자", "user_id": member1_id},
    )
    assert resp.status_code == 201, resp.text
    first_human_id = resp.json()["id"]

    # 생성 시점에 이미 연결된 계정을 또 넘기면 막힌다.
    resp = client.post(
        "/api/human-pool",
        json={"name": "이대리", "role": "백엔드 개발자", "user_id": member1_id},
    )
    assert resp.status_code == 409, resp.text

    # 계정 없이 만든 뒤 PATCH로 이미 연결된 계정을 연결하려 해도 막힌다.
    resp = client.post(
        "/api/human-pool", json={"name": "이대리", "role": "백엔드 개발자"}
    )
    second_human_id = resp.json()["id"]
    resp = client.patch(
        f"/api/human-pool/{second_human_id}", json={"user_id": member1_id}
    )
    assert resp.status_code == 409, resp.text

    # 자기 자신에게 다시 연결(멱등)은 허용된다.
    resp = client.patch(
        f"/api/human-pool/{first_human_id}", json={"user_id": member1_id}
    )
    assert resp.status_code == 200, resp.text


def test_gc215_match_result_flags_unlinked_human_candidate(client_and_conn):
    """매칭/배정 화면 경고(사용자 보고, 2026-10-06, "매칭/배정 화면에도
    계정 미연결 경고 추가해줘") — `ResourceCandidate.user_id`가 매칭
    결과에 실려야 Web UI가 "이 사람은 로그인 계정이 없다"는 경고를
    보여줄 수 있다. admin/manager 전체 후보 조회에서 연결/미연결이
    둘 다 정확히 구분돼야 한다."""
    client, conn = client_and_conn
    member1_id = _member1_id(conn)
    _brief_id, task_id = _make_brief_and_task(client, "백엔드 개발자", ["python"])

    _login(client, "admin1", "adminpass")
    resp = client.post(
        "/api/human-pool",
        json={
            "name": "연결됨",
            "role": "백엔드 개발자",
            "skill_tags": ["python"],
            "user_id": member1_id,
        },
    )
    linked_id = resp.json()["id"]
    resp = client.post(
        "/api/human-pool",
        json={"name": "미연결", "role": "백엔드 개발자", "skill_tags": ["python"]},
    )
    unlinked_id = resp.json()["id"]

    resp = client.post(f"/api/tasks/{task_id}/match")
    assert resp.status_code == 200, resp.text
    by_id = {t["candidate"]["id"]: t["candidate"] for t in resp.json()["top"]}
    assert by_id[linked_id]["user_id"] == member1_id
    assert by_id[unlinked_id]["user_id"] is None


def test_gc216_pool_search_does_not_expose_user_id(client_and_conn):
    """`/api/pool/search`는 viewer까지 전원 조회 가능(RBAC 매트릭스)이라,
    매칭/배정 화면(admin/manager/member)에만 노출하는 `user_id`를 여기선
    섞지 않는다(불필요한 노출 확대 방지)."""
    client, conn = client_and_conn
    member1_id = _member1_id(conn)
    _login(client, "admin1", "adminpass")
    client.post(
        "/api/human-pool",
        json={"name": "연결됨", "role": "백엔드 개발자", "user_id": member1_id},
    )

    _login(client, "viewer1", "viewerpass")
    resp = client.get("/api/pool/search")
    assert resp.status_code == 200, resp.text
    for item in resp.json()["items"]:
        assert "user_id" not in item


# ---------- 할 일별 배정 현황 조회(사용자 요청, 2026-10-06) ----------
# "팀 구성과 협업 프로세스를 하나의 화면으로 합치는 방안" 검토 후 옵션 C
# (업무 요청에 할 일 상세 뷰 신설) 채택 — 그 상세 뷰가 배정 현황을 보여줄
# 수 있어야 한다.


def test_gc217_list_task_assignments_shows_current_and_superseded_status(
    client_and_conn,
):
    """할 일 하나에 걸린 배정을 전부(상태 무관) 최신순으로 돌려준다 —
    재배치로 기존 confirmed가 superseded로 바뀌는 것까지 구분해서
    보여야 "업무 요청" 화면의 할 일 상세가 정확한 현재 상태를 그릴 수
    있다."""
    client, _conn = client_and_conn
    _brief_id, task_id = _make_brief_and_task(client, "백엔드 개발자")

    resp = client.post(
        "/api/human-pool", json={"name": "김과장", "role": "백엔드 개발자"}
    )
    human1_id = resp.json()["id"]
    resp = client.post(
        "/api/human-pool", json={"name": "이대리", "role": "백엔드 개발자"}
    )
    human2_id = resp.json()["id"]

    _login(client, "admin1", "adminpass")
    resp = client.get(f"/api/tasks/{task_id}/assignments")
    assert resp.status_code == 200, resp.text
    assert resp.json() == []  # 아직 배정 요청이 전혀 없다

    assignment1 = _confirm_assignment(
        client, task_id, "human", human1_id, ("manager1", "managerpass")
    )
    resp = client.get(f"/api/tasks/{task_id}/assignments")
    rows = resp.json()
    assert len(rows) == 1
    assert rows[0]["status"] == "confirmed"
    assert rows[0]["resource_name"] == "김과장"

    # 같은 task·같은 resource_type(human)을 `replaces_assignment_id`로
    # 명시적으로 교체하면 기존 건이 superseded로 바뀐다(2026-10-06
    # 정정 — "다중 confirmed 허용"으로 바뀌면서 더 이상 자동으로는
    # 안 된다, assignments.resolve_assignment_decision).
    _confirm_assignment(
        client,
        task_id,
        "human",
        human2_id,
        ("manager1", "managerpass"),
        replaces_assignment_id=assignment1,
    )
    resp = client.get(f"/api/tasks/{task_id}/assignments")
    rows = resp.json()
    assert len(rows) == 2
    by_resource = {r["resource_id"]: r["status"] for r in rows}
    assert by_resource[human1_id] == "superseded"
    assert by_resource[human2_id] == "confirmed"

    # 이 할 일과 관계없는 사람은 볼 수 없다(2026-12-10 — 예전엔 번호만 알면 누구나 봤다).
    _login(client, "viewer1", "viewerpass")
    resp = client.get(f"/api/tasks/{task_id}/assignments")
    assert resp.status_code == 403, resp.text


def test_gc218_list_task_assignments_404_for_unknown_task(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    resp = client.get("/api/tasks/999999/assignments")
    assert resp.status_code == 404
