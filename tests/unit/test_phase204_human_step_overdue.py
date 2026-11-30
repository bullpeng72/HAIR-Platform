"""사람 작업 기한 지남·넘김·다시 맡기기·단계 설정 바꾸기(2026-11-29, 진행 점검 다음 개선 1)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import human_steps, inbox, integrations
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _crew(conn, agent_ids, task_descriptions, actor_id, *a, **k):
    return {"final_output": "AI 결과", "agents": [{"agent_id": x, "role_name": "r", "output": "AI 결과"} for x in agent_ids],
            "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}


def _open_step(client, conn, owner=None):
    """member1이 맡은 사람 작업 단계에서 멈춘 실행 — (실행 id, 사람 작업 id, 단계 id, 파이프라인 id)."""
    admin, member, manager = _uid(conn, "admin1"), _uid(conn, "member1"), _uid(conn, "manager1")
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (manager, member))
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('기한분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "기한 확인 프로세스")
    if owner:
        conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (owner, tid))
    pr.add_stage(conn, admin, tid, "조사", "single", [("기한분석가", "")])
    hs = pr.add_stage(conn, admin, tid, "현장 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="현장을 확인하세요", human_assignee_user_id=member, human_due_hours=4)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '현장 확인')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '확인')", (b,)).lastrowid
    conn.commit()
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        assert client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid}).status_code == 202
    run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0]
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    return run_id, step, hs, tid


def _past_due(conn, step, hours):
    conn.execute("UPDATE human_step_tasks SET due_at = datetime('now', ?) WHERE id = ?", (f"-{hours} hours", step))
    conn.commit()


def test_overdue_marks_once_then_escalates_to_manager(client_and_conn):
    client, conn = client_and_conn
    _run, step, _hs, _tid = _open_step(client, conn)
    member, manager = _uid(conn, "member1"), _uid(conn, "manager1")
    assert human_steps.check_overdue(conn) == {"reminded": 0, "escalated": 0}  # 기한 전
    _past_due(conn, step, 2)
    assert human_steps.check_overdue(conn) == {"reminded": 1, "escalated": 0}  # 기한 지남 — 넘기기는 24시간 뒤
    assert human_steps.check_overdue(conn) == {"reminded": 0, "escalated": 0}  # 한 번만
    keys = [k for k, kind, _ in integrations.collect_events(conn) if kind == "human_step_overdue"]
    assert keys == [f"human_step:{step}:overdue:{member}"]
    _past_due(conn, step, 30)
    assert human_steps.check_overdue(conn) == {"reminded": 0, "escalated": 1}
    t = human_steps.task_view(conn, step)
    assert t["escalated_to"] == manager and t["assignee_user_id"] == member  # 맡은 사람은 그대로
    mine = [i["type"] for i in inbox.get_inbox(conn, member, "member") if i["type"].startswith("human_step")]
    boss = [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "human_step_escalated"]
    assert mine == ["human_step"] and len(boss) == 1 and boss[0]["assignee_name"] == "member1"
    admin_items = [i for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "human_step_escalated"]
    assert admin_items == []  # 넘겨받은 사람이 정해져 있으면 그 사람에게만
    assert any(k.startswith(f"human_step:{step}:escalated:{manager}") for k, kind, _ in integrations.collect_events(conn))
    actions = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE action LIKE 'human_step_%' ORDER BY id")]
    assert "human_step_overdue" in actions and "human_step_escalated" in actions
    # 넘겨받은 manager가 대신 완료하면 실행이 이어진다
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew):
        client.post("/login", json={"username": "manager1", "password": "managerpass"})
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "대신 확인함"}).status_code == 200
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (_run,)).fetchone()[0] == "completed"


def test_escalation_falls_back_to_owner_then_anyone_and_can_be_turned_off(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    _run, step, _hs, tid = _open_step(client, conn, owner=admin)
    member = _uid(conn, "member1")
    conn.execute("UPDATE users SET manager_id = NULL WHERE id = ?", (member,))
    conn.commit()
    _past_due(conn, step, 30)
    human_steps.check_overdue(conn)
    assert human_steps.task_view(conn, step)["escalated_to"] == admin  # 상사가 없으면 프로세스 책임자
    conn.execute("UPDATE human_step_tasks SET escalated_at = NULL, escalated_to = NULL WHERE id = ?", (step,))
    conn.execute("UPDATE pipeline_templates SET owner_id = NULL WHERE id = ?", (tid,))
    conn.commit()
    human_steps.check_overdue(conn)
    assert human_steps.task_view(conn, step)["escalated_to"] is None
    anyone = [i for i in inbox.get_inbox(conn, _uid(conn, "manager1"), "manager") if i["type"] == "human_step_escalated"]
    assert len(anyone) == 1  # 아무도 없으면 admin·manager 누구나
    # 끄기
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.put("/api/human-step-escalation", json={"hours": None}).status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.put("/api/human-step-escalation", json={"hours": 999}).status_code == 400
    assert client.put("/api/human-step-escalation", json={"hours": None}).status_code == 200
    assert human_steps.escalation_hours(conn) is None
    assert client.get("/api/approval-delegations").json()["human_step_escalation_hours"] is None
    conn.execute("UPDATE human_step_tasks SET escalated_at = NULL WHERE id = ?", (step,))
    conn.commit()
    assert human_steps.check_overdue(conn)["escalated"] == 0
    assert client.put("/api/human-step-escalation", json={"hours": 8}).status_code == 200
    assert human_steps.escalation_hours(conn) == 8


def test_reassign_moves_task_and_resets_due(client_and_conn):
    client, conn = client_and_conn
    _run, step, _hs, _tid = _open_step(client, conn)
    member, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    _past_due(conn, step, 30)
    human_steps.check_overdue(conn)
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.post(f"/api/human-steps/{step}/reassign", json={"user_id": admin}).status_code == 403
    client.post("/login", json={"username": "member1", "password": "memberpass"})  # 맡은 사람 본인도 넘길 수 있다
    assert client.post(f"/api/human-steps/{step}/reassign", json={"user_id": _uid(conn, "viewer1")}).status_code == 400
    assert client.post(f"/api/human-steps/{step}/reassign", json={"user_id": member}).status_code == 400
    r = client.post(f"/api/human-steps/{step}/reassign", json={"user_id": admin})
    assert r.status_code == 200, r.text
    t = human_steps.task_view(conn, step)
    assert t["assignee_user_id"] == admin and t["reminded_at"] is None and t["escalated_at"] is None
    assert conn.execute("SELECT ? > datetime('now', '+3 hours')", (t["due_at"],)).fetchone()[0] == 1  # 단계 기한 4시간으로 새로
    assert [i["type"] for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "human_step"] == ["human_step"]
    assert not [i for i in inbox.get_inbox(conn, member, "member") if i["type"].startswith("human_step")]
    assert "human_step_reassigned" in {r[0] for r in conn.execute("SELECT action FROM audit_log")}
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew):
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "확인 완료"}).status_code == 200
    assert client.post(f"/api/human-steps/{step}/reassign", json={"user_id": member}).status_code == 409  # 끝난 작업


def test_human_stage_settings_can_be_changed_and_cleared(client_and_conn):
    client, conn = client_and_conn
    _run, _step, hs, tid = _open_step(client, conn)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    url = f"/api/pipeline-templates/{tid}/stages/{hs}"
    assert client.patch(url, json={"human_assignee_user_id": None, "human_assignee_role": "현장 담당", "human_due_hours": 12}).status_code == 200
    row = conn.execute("SELECT human_assignee_user_id, human_assignee_role, human_due_hours FROM pipeline_stages WHERE id = ?", (hs,)).fetchone()
    assert tuple(row) == (None, "현장 담당", 12)
    assert client.patch(url, json={"human_assignee_role": None, "human_due_hours": None}).status_code == 200
    row = conn.execute("SELECT human_assignee_role, human_due_hours FROM pipeline_stages WHERE id = ?", (hs,)).fetchone()
    assert tuple(row) == (None, None)
    assert client.patch(url, json={"human_due_hours": 999}).status_code == 400
