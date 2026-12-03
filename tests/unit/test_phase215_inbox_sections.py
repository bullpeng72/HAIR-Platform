"""인박스 구역·순서·확인(2026-11-30, 사용성 Phase B) — 할 일이 알림에 묻히지 않고, 알림은 숨길 수 있고, 상태가 바뀌면 다시 뜬다."""

from __future__ import annotations

from hair_platform import inbox, execution_graph
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _setup(conn):
    """admin1에게 사람 작업(할 일)."""
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "구역 확인 프로세스")
    hs = pr.add_stage(conn, admin, tid, "확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="확인", human_assignee_user_id=admin)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '구역')", (admin,)).lastrowid
    run_task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '사람 일')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, run_task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    return admin, run_id


def test_items_carry_section_priority_and_act_comes_first(client_and_conn):
    _, conn = client_and_conn
    admin, _run = _setup(conn)
    items = inbox.get_inbox(conn, admin, "admin")
    assert items and all({"key", "section", "priority", "dismissable"} <= set(i) for i in items)
    sections = [i["section"] for i in items]
    assert sections == sorted(sections, key=inbox.SECTIONS.index)  # 할 일 → 기다리는 중 → 알림
    hs = next(i for i in items if i["type"] == "human_step")
    assert hs["section"] == "act" and hs["dismissable"] is False and items.index(hs) == 0


def test_dismiss_hides_until_state_changes(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "확인 숨김 프로세스")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '숨김')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '숨김 일')", (b,)).lastrowid
    rid = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, created_at, finished_at) "
                       "VALUES (?, ?, ?, 'paused_for_approval', 1, datetime('now', '-2 hours'), NULL)", (tid, task, admin)).lastrowid
    conn.commit()
    item = {"type": "pipeline_waiting", "run_id": rid, "stage_seq": 1}
    from hair_platform import personal_notify

    key = personal_notify.item_key(item)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.post("/api/inbox/dismiss", json={"key": ""}).status_code == 400
    assert client.post("/api/inbox/dismiss", json={"key": "approval_pending:1"}).status_code == 400  # 해야 할 일은 숨기지 않는다
    assert client.post("/api/inbox/dismiss", json={"key": key}).status_code == 200
    hidden = {r[0] for r in conn.execute("SELECT item_key FROM inbox_dismissals WHERE user_id = ?", (admin,))}
    assert key in hidden
    # 상태가 바뀌면(다음 단계에서 멈춤) 키가 바뀌어 다시 뜬다
    assert personal_notify.item_key({**item, "stage_seq": 2}) not in hidden


def test_filter_by_dismissal_in_get_inbox(client_and_conn, monkeypatch):
    _, conn = client_and_conn
    admin = _uid(conn, "admin1")
    fake = [{"type": "pipeline_completed", "run_id": 7, "task_id": 1, "role_name": "a", "template_name": "t"},
            {"type": "approval_pending", "approval_id": 3},
            {"type": "pipeline_waiting", "run_id": 8, "stage_seq": 2, "task_id": 2, "role_name": "b"}]
    monkeypatch.setattr(inbox, "_collect", lambda c, u, r: [dict(x) for x in fake])
    items = inbox.get_inbox(conn, admin, "admin")
    assert [i["type"] for i in items] == ["approval_pending", "pipeline_waiting", "pipeline_completed"]
    assert [i["section"] for i in items] == ["act", "wait", "info"]
    done = next(i for i in items if i["type"] == "pipeline_completed")
    inbox.dismiss(conn, admin, done["key"])
    assert [i["type"] for i in inbox.get_inbox(conn, admin, "admin")] == ["approval_pending", "pipeline_waiting"]
    inbox.dismiss(conn, admin, "approval_pending:3")  # 숨길 수 없는 종류는 키가 있어도 그대로 보인다
    assert "approval_pending" in [i["type"] for i in inbox.get_inbox(conn, admin, "admin")]
