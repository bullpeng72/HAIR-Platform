"""AI 고지 스탬프 + 사람 전환 경로(2.6, 2026-12-16, 백서 Ch04 "시장 함정")."""

from __future__ import annotations

from hair_platform import audit, deliverables, inbound


def _task(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '고객 문의')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '고객 응대')", (brief,)).lastrowid
    conn.commit()
    return task, admin


def _mark_inbound_source(conn, task_id, admin, source):
    """이 할 일이 어느 외부 입력 트리거로 시작됐는지 흉내(실제 `fire()`를 돌리지 않고 최소 행만)."""
    tpl = conn.execute("SELECT id FROM pipeline_templates LIMIT 1").fetchone()[0]
    run_id = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id) VALUES (?, ?, ?)",
                          (tpl, task_id, admin)).lastrowid
    trigger_id = conn.execute(
        "INSERT INTO inbound_triggers (name, source, created_by, role_name, action_template_id, config, brief_text) "
        "VALUES ('문의함', ?, ?, '고객 응대', ?, '{}', '문의')", (source, admin, tpl)).lastrowid
    conn.execute("INSERT INTO inbound_events (trigger_id, event_key, status, run_id) VALUES (?, 'k1', 'started', ?)",
                (trigger_id, run_id))
    conn.commit()
    return trigger_id


def test_mentions_human_handoff_matches_known_phrases():
    assert inbound._mentions_human_handoff("사람과 통화하고 싶어요")
    assert inbound._mentions_human_handoff("상담원 연결해주세요")
    assert not inbound._mentions_human_handoff("환불 가능한가요?")


def test_source_for_task_resolves_the_trigger_that_started_it(client_and_conn):
    _client, conn = client_and_conn
    task, admin = _task(conn)
    assert inbound.source_for_task(conn, task) is None  # 트리거로 시작된 일이 아니면
    _mark_inbound_source(conn, task, admin, "mail")
    assert inbound.source_for_task(conn, task) == "mail"


def test_handoff_items_scoped_to_the_trigger_creator(client_and_conn):
    _client, conn = client_and_conn
    task, admin = _task(conn)
    other = conn.execute("SELECT id FROM users WHERE username = 'manager1'").fetchone()[0]
    audit.record(conn, admin, "inbound_human_handoff_detected", "tasks", task, after={"trigger_name": "문의함"})
    conn.commit()

    mine = inbound.handoff_items(conn, admin)
    others = inbound.handoff_items(conn, other)

    assert mine and mine[0]["task_id"] == task and mine[0]["trigger_name"] == "문의함"
    assert others == []


def test_approved_agent_deliverable_from_mail_trigger_gets_ai_disclosure(client_and_conn):
    _client, conn = client_and_conn
    task, admin = _task(conn)
    _mark_inbound_source(conn, task, admin, "mail")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('고객 응대', '[]', 'active')").lastrowid
    did = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '답변', 'approved')",
        (task, agent)).lastrowid
    conn.commit()

    out = deliverables.get_deliverable(conn, did)

    assert out["ai_disclosure"] == inbound.AI_DISCLOSURE_NOTE


def test_webhook_sourced_or_unapproved_deliverable_gets_no_disclosure(client_and_conn):
    _client, conn = client_and_conn
    task, admin = _task(conn)
    _mark_inbound_source(conn, task, admin, "webhook")
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('고객 응대', '[]', 'active')").lastrowid
    approved_webhook = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '답변', 'approved')",
        (task, agent)).lastrowid
    pending_mail_task, admin2 = _task(conn)
    _mark_inbound_source(conn, pending_mail_task, admin2, "mail")
    pending = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '답변', 'pending_review')",
        (pending_mail_task, agent)).lastrowid
    conn.commit()

    assert deliverables.get_deliverable(conn, approved_webhook)["ai_disclosure"] is None
    assert deliverables.get_deliverable(conn, pending)["ai_disclosure"] is None
