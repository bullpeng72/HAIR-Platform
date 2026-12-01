"""끝난 결과를 지식 후보로·내가 AI로 얻은 것(2026-12-01, AI Native Phase P)."""

from __future__ import annotations

from hair_platform import inbox, knowledge_candidates, my_ai_value
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name, pw):
    client.post("/logout")
    assert client.post("/login", json={"username": name, "password": pw}).status_code == 200


def _template(conn, owner):
    admin = _uid(conn, "admin1")
    role = conn.execute("SELECT role_name FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, "주간 보고 절차")
    sid = pr.add_stage(conn, admin, tid, "보고서 쓰기", "single", [(role, "")])
    conn.execute("UPDATE pipeline_templates SET owner_id = ?, baseline_minutes = 90 WHERE id = ?", (owner, tid))
    conn.commit()
    return tid, sid


def _run(conn, tid, sid, submitter, finished="datetime('now')"):
    agent = conn.execute("SELECT id FROM agent_pool WHERE status = 'active' LIMIT 1").fetchone()[0]
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '주간 보고')", (submitter,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고서')", (b,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq, finished_at) "
                       f"VALUES (?, ?, ?, 'completed', 1, {finished})", (tid, task, submitter)).lastrowid  # noqa: S608 — 고정 식
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                     "VALUES (?, 'agent', ?, '## 이번 주 실적\n매출 3% 증가', 'approved')", (task, agent)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, deliverable_id) VALUES (?, ?, 1, 'passed', ?)",
                 (run, sid, d))
    conn.commit()
    return run


def test_finished_results_become_candidates_for_the_owner(client_and_conn):
    client, conn = client_and_conn
    manager, member = _uid(conn, "manager1"), _uid(conn, "member1")
    tid, sid = _template(conn, manager)
    before = _run(conn, tid, sid, member, "datetime('now', '-1 day')")
    assert knowledge_candidates.sweep(conn) == 0  # 꺼져 있으면 후보가 없다
    _login(client, "member1", "memberpass")
    assert client.put(f"/api/pipeline-templates/{tid}/results-to-knowledge", json={"on": True}).status_code == 403
    _login(client, "manager1", "managerpass")
    assert client.put(f"/api/pipeline-templates/{tid}/results-to-knowledge", json={"on": True}).status_code == 200
    after = _run(conn, tid, sid, member, "datetime('now', '+1 second')")
    cards = [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "knowledge_candidates"]
    assert cards and [c["run_id"] for c in cards[0]["candidates"]] == [after]  # 켜기 전에 끝난 실행(before)은 빠진다
    assert before not in [c["run_id"] for c in cards[0]["candidates"]]
    assert not [i for i in inbox.get_inbox(conn, _uid(conn, "admin1"), "admin") if i["type"] == "knowledge_candidates"]  # 책임자에게만
    cid = cards[0]["candidates"][0]["id"]
    r = client.post(f"/api/knowledge-candidates/{cid}/send")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "pending"  # manager가 보내면 admin 결재
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE subject_type = 'knowledge_submission' AND subject_id = ?",
                        (r.json()["id"],)).fetchone()[0] == 1
    assert client.post(f"/api/knowledge-candidates/{cid}/send").status_code == 409
    assert not [i for i in inbox.get_inbox(conn, manager, "manager") if i["type"] == "knowledge_candidates"]
    detail = client.get(f"/api/process-metrics/templates/{tid}").json()
    assert detail["results_to_knowledge"] is True and detail["knowledge_candidates_pending"] == 0


def test_dismiss_and_permissions(client_and_conn):
    client, conn = client_and_conn
    manager = _uid(conn, "manager1")
    tid, sid = _template(conn, manager)
    knowledge_candidates.set_option(conn, manager, tid, True)
    _run(conn, tid, sid, _uid(conn, "member1"), "datetime('now', '+1 second')")
    knowledge_candidates.sweep(conn)
    cid = conn.execute("SELECT id FROM knowledge_candidates WHERE template_id = ?", (tid,)).fetchone()[0]
    _login(client, "member1", "memberpass")
    assert client.post(f"/api/knowledge-candidates/{cid}/dismiss").status_code == 403
    _login(client, "manager1", "managerpass")
    assert client.post(f"/api/knowledge-candidates/{cid}/dismiss").status_code == 200
    assert client.post(f"/api/knowledge-candidates/{cid}/dismiss").status_code == 409
    assert client.post("/api/knowledge-candidates/99999/send").status_code == 404


def test_owner_gone_falls_back_to_admin(client_and_conn):
    _, conn = client_and_conn
    manager, admin = _uid(conn, "manager1"), _uid(conn, "admin1")
    tid, sid = _template(conn, manager)
    knowledge_candidates.set_option(conn, manager, tid, True)
    _run(conn, tid, sid, _uid(conn, "member1"), "datetime('now', '+1 second')")
    conn.execute("UPDATE users SET is_active = 0 WHERE id = ?", (manager,))
    conn.commit()
    assert [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "knowledge_candidates"]


def test_my_ai_value_counts_only_my_work(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    tid, sid = _template(conn, _uid(conn, "manager1"))
    _run(conn, tid, sid, member)
    _run(conn, tid, sid, member)
    conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '직접 한 일')", (member,))
    _run(conn, tid, sid, _uid(conn, "manager1"))  # 남의 실행은 세지 않는다
    conn.commit()
    v = my_ai_value.summary(conn, member, 30)
    assert (v["requests"], v["ai_requests"], v["runs_completed"], v["hours_saved"]) == (3, 2, 2, 3.0)
    _login(client, "member1", "memberpass")
    assert client.get("/api/me/ai-value?days=7").json()["period_days"] == 7
    assert client.get("/api/me/ai-value?days=5").json()["period_days"] == 30  # 고를 수 있는 기간만
