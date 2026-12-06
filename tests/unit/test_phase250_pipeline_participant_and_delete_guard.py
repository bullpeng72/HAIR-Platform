"""파이프라인 업무의 참가자·감독 권한과, 실행 중인 파이프라인 삭제 막기(2026-12-06 — 사용자 보고 hair 실행 로그).

1. 자기 파이프라인 업무에 메모(`PATCH /api/tasks/{id}/notes`)·대화 연결(`POST /api/conversations`)이 403이었다 — 파이프라인
   배정을 요청한 사람을 참가자로 보지 않았고, 이 두 기능만 admin·manager 감독 허용이 없었다.
2. 배정을 취소하면 할 일을 지울 수 있었는데, 파이프라인이 아직 돌고 있어도 기록을 지웠다 — 이제 실행 중이면 막는다.
"""

from __future__ import annotations

from hair_platform import deliverables
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _pipeline_task(conn, requester: int, run_status: str | None = None):
    tid = pr.create_pipeline_template(conn, _uid(conn, "admin1"), "보고")
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '게임 개발')", (requester,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '개발 파이프라인')", (bid,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'pipeline', ?, ?, 'confirmed')", (task, tid, requester))
    if run_status:
        conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                     "VALUES (?, ?, ?, ?, 1)", (tid, task, requester, run_status))
    conn.commit()
    return bid, task


def test_pipeline_requester_is_a_participant(client_and_conn):
    _client, conn = client_and_conn
    member = _uid(conn, "member1")
    _bid, task = _pipeline_task(conn, member)
    assert deliverables.task_participant_relationship(conn, task, member) == "pipeline_requester"
    assert deliverables.task_participant_relationship(conn, task, _uid(conn, "manager1")) is None


def test_requester_member_can_write_notes_and_link_a_conversation(client_and_conn):
    client, conn = client_and_conn
    _bid, task = _pipeline_task(conn, _uid(conn, "member1"))
    _login(client, "member1", "memberpass")
    assert client.patch(f"/api/tasks/{task}/notes", json={"notes": "3단계 다시 보기"}).status_code == 200
    assert client.post("/api/conversations", json={"title": "논의", "linked_task_id": task}).status_code == 201


def test_admin_and_manager_supervise_notes_and_conversations(client_and_conn):
    client, conn = client_and_conn
    _bid, task = _pipeline_task(conn, _uid(conn, "member1"))
    for user, pw in (("admin1", "adminpass"), ("manager1", "managerpass")):
        _login(client, user, pw)
        assert client.patch(f"/api/tasks/{task}/notes", json={"notes": user}).status_code == 200
        assert client.post("/api/conversations", json={"title": user, "linked_task_id": task}).status_code == 201


def test_unrelated_member_and_viewer_still_blocked(client_and_conn):
    from hair_platform.auth import Role, create_user

    client, conn = client_and_conn
    create_user(conn, "member2", "member2pass", Role.MEMBER)
    _bid, task = _pipeline_task(conn, _uid(conn, "member1"))
    for user, pw in (("member2", "member2pass"), ("viewer1", "viewerpass")):
        _login(client, user, pw)
        assert client.patch(f"/api/tasks/{task}/notes", json={"notes": "x"}).status_code == 403
        assert client.post("/api/conversations", json={"title": "x", "linked_task_id": task}).status_code == 403


def test_running_pipeline_blocks_delete_even_after_assignment_is_cancelled(client_and_conn):
    client, conn = client_and_conn
    bid, task = _pipeline_task(conn, _uid(conn, "admin1"), run_status="running")
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE task_id = ?", (task,))
    conn.commit()
    _login(client, "admin1", "adminpass")
    r = client.delete(f"/api/briefs/{bid}/tasks/{task}")
    assert r.status_code == 409 and "실행 중인 파이프라인" in r.json()["detail"]
    r = client.delete(f"/api/briefs/{bid}")
    assert r.status_code == 409 and "실행 중단 요청" in r.json()["detail"]
    assert conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0] == 1


def test_finished_or_waiting_pipeline_can_be_deleted(client_and_conn):
    client, conn = client_and_conn
    bid, task = _pipeline_task(conn, _uid(conn, "admin1"), run_status="paused_for_approval")
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE task_id = ?", (task,))
    conn.commit()
    _login(client, "admin1", "adminpass")
    assert client.delete(f"/api/briefs/{bid}").status_code in (200, 204)
    assert conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0] == 0
