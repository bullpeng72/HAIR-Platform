"""에이전트 품질 추이·바꾼 뒤 나빠진 변경 알림(2026-12-01, AI Native Phase M — 3번)."""

from __future__ import annotations

from hair_platform import agent_changes, inbox


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _setup_worse(conn):
    """변경 전 승인 3건, 변경 뒤 반려 3건 — '나빠짐'."""
    admin = _uid(conn, "admin1")
    agent = conn.execute("SELECT id FROM agent_pool ORDER BY id LIMIT 1").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '품질 추이')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서')", (b,)).lastrowid
    for status, days in (("approved", 10), ("approved", 9), ("approved", 8), ("rejected", 3), ("rejected", 2), ("rejected", 1)):
        conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status, created_at) "
                     "VALUES (?, 'agent', ?, '본문', ?, datetime('now', ?))", (task, agent, status, f"-{days} days"))
    conn.execute("UPDATE agent_pool SET llm_model = 'new-model' WHERE id = ?", (agent,))  # 실제로 바뀐 상태(되돌리기가 확인한다)
    change = agent_changes.record(conn, admin, agent, "model", {"llm_model": "old-model"}, {"llm_model": "new-model"})
    conn.execute("UPDATE agent_changes SET created_at = datetime('now', '-5 days') WHERE id = ?", (change,))
    conn.commit()
    agent_changes._worse_cache.clear()
    return admin, agent, change


def test_worse_change_reaches_admin_inbox_not_member(client_and_conn):
    _, conn = client_and_conn
    admin, agent, change = _setup_worse(conn)
    worse = agent_changes.worse_changes(conn)
    assert [w["change_id"] for w in worse] == [change]
    assert "승인률 100% → 0%" in worse[0]["note"]
    admin_items = [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "agent_change_worse"]
    assert admin_items and admin_items[0]["section"] == "act"
    member = _uid(conn, "member1")
    assert not [i for i in inbox.get_inbox(conn, member, "member") if i["type"] == "agent_change_worse"]
    manager = _uid(conn, "manager1")  # 바꾼 사람이 아닌 manager에게는 가지 않는다
    assert not [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "agent_change_worse"]


def test_revert_removes_the_alert(client_and_conn):
    client, conn = client_and_conn
    admin, agent, change = _setup_worse(conn)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.post(f"/api/agent-changes/{change}/revert").status_code == 200
    assert not [w for w in agent_changes.worse_changes(conn) if w["change_id"] == change]  # 되돌리면 캐시도 비워 바로 빠진다


def test_weekly_trend_and_permissions(client_and_conn):
    client, conn = client_and_conn
    admin, agent, _ = _setup_worse(conn)
    trend = agent_changes.weekly_trend(conn, agent)
    assert len(trend) == 8
    assert trend[-1]["results"] == 3 and trend[-1]["approval_rate"] == 0.0  # 이번 주 — 반려 3건
    assert trend[-2]["results"] == 3 and trend[-2]["approval_rate"] == 1.0  # 지난주 — 승인 3건
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/agent-pool/{agent}/trend").status_code == 403
    client.post("/logout")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.get(f"/api/agent-pool/{agent}/trend")
    assert r.status_code == 200 and len(r.json()) == 8
    assert client.get("/api/agent-pool/999999/trend").status_code == 404
