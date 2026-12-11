"""개발 신입 관점 Phase D(2026-11-28) — 내 할 일의 파이프라인이 끝나거나(최근 24시간) 사람 결재에서 멈추면(누구 차례인지) 인박스에."""

from __future__ import annotations

from hair_platform import approvals, inbox


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _task_with_run(conn, member, h, status, finished_ago="-1 hours"):
    tid = conn.execute("SELECT id FROM pipeline_templates WHERE name = '소프트웨어 개발 파이프라인'").fetchone()[0]
    sid = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order LIMIT 1", (tid,)).fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (member,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, ?)", (b, f"일 {status}")).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) VALUES (?, 'human', ?, ?, 'confirmed')",
                 (t, h, member))
    r = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, finished_at) "
                     "VALUES (?, ?, ?, ?, 1, datetime('now', ?))", (tid, t, member, status, finished_ago)).lastrowid
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status) VALUES (?, ?, 'passed')", (r, sid)).lastrowid
    return t, rs


def test_pipeline_completed_and_waiting_show_in_inbox(client_and_conn):
    _, conn = client_and_conn
    member, manager = _uid(conn, "member1"), _uid(conn, "manager1")
    conn.execute("UPDATE users SET manager_id = ? WHERE id = ?", (manager, member))
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('개발자', '백엔드 개발자', '[]', ?)", (member,)).lastrowid
    done, _ = _task_with_run(conn, member, h, "completed")
    old, _ = _task_with_run(conn, member, h, "completed", "-3 days")
    wait, rs = _task_with_run(conn, member, h, "paused_for_approval")
    approvals.create_approval_chain(conn, member, "pipeline_run_stage", rs)
    conn.commit()
    conn.execute("UPDATE briefs SET submitted_by = ?", (manager,))  # 요청한 사람에게는 "결과 확인"으로 간다(test_phase297)
    conn.commit()
    items = inbox.get_inbox(conn, member, "member")
    done_items = [i for i in items if i["type"] == "pipeline_completed"]
    assert [i["task_id"] for i in done_items] == [done] and done_items[0]["template_name"] == "소프트웨어 개발 파이프라인"
    assert old not in [i["task_id"] for i in done_items]  # 오래된 완료는 빠진다
    waiting = [i for i in items if i["type"] == "pipeline_waiting"]
    assert [(i["task_id"], i["approver"]) for i in waiting] == [(wait, "manager1")]
