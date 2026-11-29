"""회사 전체 AI 활용 현황(2026-11-29, AI Native 프로세스 혁신 분석 Phase C) — 부서·채택·일하는 방식·가치·권한."""

from __future__ import annotations

from hair_platform import ai_adoption, resource_scenarios


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _person(conn, user_id, name, dept):
    conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id, department) VALUES (?, '직원', '[]', ?, ?)",
                 (name, user_id, dept))


def _brief(conn, user_id, text):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (user_id, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '담당')", (b,)).lastrowid
    return task


def _seed(conn):
    admin, manager, member = _uid(conn, "admin1"), _uid(conn, "manager1"), _uid(conn, "member1")
    idle = conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('fin1', 'x', 'member')").lastrowid
    _person(conn, member, "영업 A", "영업")
    _person(conn, manager, "영업 B", "영업")
    _person(conn, admin, "기획 A", "기획")
    _person(conn, idle, "재무 A", "재무")
    tpl = conn.execute("INSERT INTO pipeline_templates (name, baseline_minutes) VALUES ('견적서 작성', 120)").lastrowid
    t1 = _brief(conn, member, "견적서 써 줘")  # 파이프라인
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) "
                 "VALUES (?, ?, ?, 'completed', datetime('now'))", (tpl, t1, member))
    t2 = _brief(conn, admin, "시장 조사")  # Agent 직접
    conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, 'agent', 1, '조사 결과')", (t2,))
    _brief(conn, manager, "회의록 정리")  # AI 없이
    c = conn.execute("INSERT INTO conversations (created_by, title) VALUES (?, '질문')", (manager,)).lastrowid
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 1, '답')", (c,))
    conn.execute("INSERT OR IGNORE INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) VALUES ('openai', 'adopt-m', 2, 8)")
    conn.execute("UPDATE model_registry SET price_input_per_1m = 2, price_output_per_1m = 8 WHERE provider = 'openai' AND name = 'adopt-m'")
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, user_id) VALUES ('openai', 'adopt-m', 1000000, 500000, ?)",
                 (member,))
    conn.commit()
    return admin, manager, member, idle


def test_report_by_department(client_and_conn):
    _, conn = client_and_conn
    _seed(conn)
    r = ai_adoption.report(conn, 30)
    by = {d["department"]: d for d in r["departments"]}
    sales, plan, fin = by["영업"], by["기획"], by["재무"]
    assert (sales["people"], sales["active_people"], sales["adoption_rate"]) == (2, 2, 1.0)
    assert (sales["requests"], sales["pipeline"], sales["agent"], sales["manual"], sales["chats"]) == (2, 1, 0, 1, 1)
    assert sales["ai_share"] == 0.5 and sales["pipeline_share"] == 0.5
    assert sales["runs_completed"] == 1 and sales["baseline_hours"] == 2.0
    assert sales["cost"] == 6.0  # 1M × $2 + 0.5M × $8
    assert (plan["requests"], plan["agent"]) == (1, 1)
    assert fin["not_started"] is True and fin["active_people"] == 0
    t = r["total"]
    assert "재무" in t["not_started"] and t["requests"] == 3 and t["ai_share"] == round(2 / 3, 3)
    assert t["departments"] >= 3 and t["baseline_hours"] == 2.0
    assert len(r["trend"]) == ai_adoption.TREND_WEEKS and r["trend"][-1]["active_people"] >= 3
    # 사람 인력에 연결되지 않은 계정은 "부서 미지정"으로(지어내지 않는다)
    assert by.get(ai_adoption.UNASSIGNED, {"people": 0})["people"] == t["unassigned_people"]
    conn.execute("INSERT INTO users (username, password_hash, role) VALUES ('nodept1', 'x', 'member')")
    conn.commit()
    after = ai_adoption.report(conn, 30)
    assert after["total"]["unassigned_people"] == t["unassigned_people"] + 1


def test_viewer_accounts_are_not_counted_as_people(client_and_conn):
    _, conn = client_and_conn
    r = ai_adoption.report(conn, 30)
    viewer = _uid(conn, "viewer1")
    total_people = conn.execute("SELECT COUNT(*) FROM users WHERE is_active = 1 AND role != 'viewer'").fetchone()[0]
    assert r["total"]["people"] == total_people and viewer


def test_api_permissions_and_period(client_and_conn):
    client, conn = client_and_conn
    _seed(conn)
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get("/api/reports/ai-adoption").status_code == 403
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    r = client.get("/api/reports/ai-adoption?days=90")
    assert r.status_code == 200 and r.json()["period_days"] == 90
    assert client.get("/api/reports/ai-adoption?days=5").status_code == 400


def test_department_set_through_staff_api_and_hr_import(client_and_conn):
    client, conn = client_and_conn
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    member = _uid(conn, "member1")
    r = client.post("/api/human-pool", json={"name": "부서 테스트", "role": "직원", "user_id": member, "department": " 물류 "})
    assert r.status_code in (200, 201), r.text
    hid = conn.execute("SELECT id FROM human_pool WHERE user_id = ?", (member,)).fetchone()[0]
    assert conn.execute("SELECT department FROM human_pool WHERE id = ?", (hid,)).fetchone()[0] == "물류"
    assert client.patch(f"/api/human-pool/{hid}", json={"department": "구매"}).status_code == 200
    assert next(p for p in client.get("/api/human-pool").json() if p["id"] == hid)["department"] == "구매"
    assert client.patch(f"/api/human-pool/{hid}", json={"department": ""}).status_code == 200
    assert conn.execute("SELECT department FROM human_pool WHERE id = ?", (hid,)).fetchone()[0] is None
    admin = _uid(conn, "admin1")
    out = resource_scenarios.import_people(conn, admin, "employee_id,name,role,department\n20261129,가져온 사람,직원,품질\n", True)
    assert out["created"] == 1
    assert conn.execute("SELECT department FROM human_pool WHERE employee_id = '20261129'").fetchone()[0] == "품질"
