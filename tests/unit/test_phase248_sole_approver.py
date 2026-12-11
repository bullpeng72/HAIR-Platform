"""결정할 다른 결재권자가 없을 때의 자기 결재(2026-12-03 — 사용자 보고 "admin 계정으로 파이프라인 요청, 내가 요청한 건
대기중, 내 승인 대기함에 아무것도 없어 진행 불가").

자기 승인 금지는 그대로 두되, 그 결재를 결정할 수 있는 다른 켜진 admin·manager가 아무도 없으면 요청자가 직접 결정한다.
역할 조합별로 확인한다(권한별 프로세스 점검)."""

from __future__ import annotations

import pytest

from hair_platform import approvals

pytestmark = pytest.mark.usefixtures("ai_approval_required")


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _admin_requests_agent_assignment(client, conn) -> int:
    """admin1이 에이전트 배정을 요청한다(상사 없음 → 승인자 미지정 1단계 결재). 결재 id를 돌려준다."""
    _login(client, "admin1", "adminpass")
    brief = client.post("/api/briefs", json={"raw_text": "결재 교착 점검"}).json()["id"]
    task = client.post(f"/api/briefs/{brief}/tasks",
                       json={"tasks": [{"role_name": "보고서 작성", "required_skills": []}]}).json()["tasks"][0]["id"]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('보고서 작성', '[]', 'active')").lastrowid
    conn.commit()
    r = client.post(f"/api/tasks/{task}/assignments", json={"resource_type": "agent", "resource_id": agent})
    assert r.status_code == 201, r.text
    row = conn.execute("SELECT id FROM approvals WHERE subject_type = 'assignment' AND status = 'pending' "
                       "ORDER BY id DESC LIMIT 1").fetchone()
    return row[0]


def _deactivate(conn, *names):
    for n in names:
        conn.execute("UPDATE users SET is_active = 0 WHERE username = ?", (n,))
    conn.commit()


def _inbox_ids(client):
    return {a["id"]: a for a in client.get("/api/approvals", params={"scope": "inbox"}).json()}


def test_sole_admin_can_decide_own_request_and_it_is_audited(client_and_conn):
    client, conn = client_and_conn
    _deactivate(conn, "manager1")  # 결정할 수 있는 사람이 admin1뿐
    approval_id = _admin_requests_agent_assignment(client, conn)
    inbox = _inbox_ids(client)
    assert approval_id in inbox and inbox[approval_id]["sole_approver"] is True
    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert r.status_code == 200, r.text
    assert conn.execute("SELECT status FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0] == "approved"
    audit = conn.execute("SELECT actor_id FROM audit_log WHERE action = 'approval_self_decided_sole_approver' "
                         "AND subject_id = ?", (approval_id,)).fetchone()
    assert audit is not None and audit[0] == _uid(conn, "admin1")


def test_self_approval_still_blocked_when_a_manager_can_decide(client_and_conn):
    client, conn = client_and_conn
    approval_id = _admin_requests_agent_assignment(client, conn)
    assert approval_id not in _inbox_ids(client)  # 내 요청은 내 대기함에 안 뜬다
    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert r.status_code == 403
    _login(client, "manager1", "managerpass")
    assert approval_id in _inbox_ids(client)  # 매니저가 결정한다
    assert client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True}).status_code == 200


def test_self_approval_still_blocked_when_another_admin_exists(client_and_conn):
    from hair_platform.auth import Role, create_user

    client, conn = client_and_conn
    _deactivate(conn, "manager1")
    create_user(conn, "admin2", "admin2pass", Role.ADMIN)
    approval_id = _admin_requests_agent_assignment(client, conn)
    assert client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True}).status_code == 403


def test_inactive_accounts_do_not_count_as_other_approvers(client_and_conn):
    from hair_platform.auth import Role, create_user

    client, conn = client_and_conn
    create_user(conn, "admin_old", "oldpass", Role.ADMIN)
    _deactivate(conn, "manager1", "admin_old")
    approval_id = _admin_requests_agent_assignment(client, conn)
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert approvals.sole_approver(conn, row) is True


@pytest.mark.parametrize("role_name", ["member1", "viewer1"])
def test_member_and_viewer_never_self_decide(client_and_conn, role_name):
    client, conn = client_and_conn
    _deactivate(conn, "manager1")
    approval_id = _admin_requests_agent_assignment(client, conn)
    conn.execute("UPDATE approvals SET requested_by = ? WHERE id = ?", (_uid(conn, role_name), approval_id))
    conn.commit()
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert approvals.sole_approver(conn, row) is False  # 결정 자격이 없는 요청자는 예외 대상이 아니다


def test_manager_is_not_sole_for_knowledge_submissions(client_and_conn):
    client, conn = client_and_conn
    approval_id = _admin_requests_agent_assignment(client, conn)
    _deactivate(conn, "admin1")
    conn.execute("UPDATE approvals SET requested_by = ?, subject_type = 'knowledge_submission' WHERE id = ?",
                 (_uid(conn, "manager1"), approval_id))
    conn.commit()
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert approvals.sole_approver(conn, row) is False  # 지식 등록은 admin만 결정 — 매니저 본인도 자격 없음
