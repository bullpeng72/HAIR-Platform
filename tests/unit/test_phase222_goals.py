"""업무를 목표에 잇기(2026-12-01, AI Native Phase N — 6번)."""

from __future__ import annotations

from hair_platform import data_admin, goals
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name, pw):
    client.post("/logout")
    assert client.post("/login", json={"username": name, "password": pw}).status_code == 200


def test_create_archive_and_name_clash(client_and_conn):
    _, conn = client_and_conn
    admin = _uid(conn, "admin1")
    g = goals.create_goal(conn, admin, "  고객 응대 단축 ", target_note="30% 단축")
    assert g["name"] == "고객 응대 단축" and g["is_active"] == 1
    try:
        goals.create_goal(conn, admin, "고객 응대 단축")
        raise AssertionError("dup")
    except ValueError as exc:
        assert str(exc) == "goal_name_taken"
    goals.update_goal(conn, admin, g["id"], is_active=False)
    assert [x["id"] for x in goals.list_goals(conn)] == []  # 보관하면 고르는 목록에서 빠진다
    assert goals.list_goals(conn, include_inactive=True)[0]["is_active"] == 0
    assert goals.create_goal(conn, admin, "고객 응대 단축")["id"] != g["id"]  # 보관한 이름은 다시 쓸 수 있다


def test_brief_goal_permissions(client_and_conn):
    client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    g = goals.create_goal(conn, admin, "매출 성장")
    mine = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '내 요청')", (member,)).lastrowid
    other = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '남의 요청')", (admin,)).lastrowid
    conn.commit()
    _login(client, "member1", "memberpass")
    assert client.get("/api/goals").json()[0]["name"] == "매출 성장"  # 고르려면 누구나 목록을 본다
    assert client.put(f"/api/briefs/{mine}/goal", json={"goal_id": g["id"]}).status_code == 200
    assert client.put(f"/api/briefs/{other}/goal", json={"goal_id": g["id"]}).status_code == 403  # 남이 낸 요청
    assert client.post("/api/goals", json={"name": "x"}).status_code == 403
    assert client.get("/api/goals/report").status_code == 403
    _login(client, "viewer1", "viewerpass")
    assert client.put(f"/api/briefs/{mine}/goal", json={"goal_id": None}).status_code == 403
    _login(client, "manager1", "managerpass")
    assert client.put(f"/api/briefs/{other}/goal", json={"goal_id": g["id"]}).status_code == 200
    assert client.put(f"/api/briefs/{other}/goal", json={"goal_id": 99999}).status_code == 404
    assert conn.execute("SELECT goal_id FROM briefs WHERE id = ?", (mine,)).fetchone()[0] == g["id"]


def test_report_sums_linked_work_and_reset_clears(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    g = goals.create_goal(conn, admin, "보고 자동화")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '주간 보고')", (admin,)).lastrowid
    conn.execute("INSERT INTO tasks (brief_id, role_name, status) VALUES (?, '보고서 작성', 'done')", (b,))
    conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '검토')", (b,))
    conn.commit()
    goals.set_brief_goal(conn, admin, b, g["id"])
    tid = pr.create_pipeline_template(conn, admin, "주간 보고 절차")
    from hair_platform import value_hypothesis

    value_hypothesis.save(conn, admin, tid, {"value_source": "검토 시간 단축", "metric": "건당 처리 시간", "baseline": "3시간", "target": "1시간", "deadline": "2027-03-31", "stop_rule": "기한까지 2시간 못 내리면 중단", "rollback": "자동 승인 끄기"})  # 목표에 잇기 전에 가치 가설 카드(VAL-01·03)
    goals.set_template_goal(conn, admin, tid, g["id"])
    row = next(x for x in goals.report(conn)["goals"] if x["id"] == g["id"])
    assert (row["briefs"], row["tasks_done"], row["tasks_open"], row["pipelines"]) == (1, 1, 1, 1)
    assert row["ai_cost"] == 0.0 and row["hours_saved"] is None  # 아직 끝난 실행·사용량이 없다
    _login(client, "manager1", "managerpass")
    r = client.get("/api/goals/report")
    assert r.status_code == 200 and r.json()["goals"][0]["name"] == "보고 자동화"
    assert client.put(f"/api/pipeline-templates/{tid}/goal", json={"goal_id": None}).status_code == 200
    data_admin.reset_to_factory_state(conn)
    assert conn.execute("SELECT COUNT(*) FROM goals").fetchone()[0] == 0


def test_report_rejects_invalid_days_with_400_not_500(client_and_conn):
    """실측 버그(2027-01-02, 직접 테스트) — PERIOD_CHOICES(7·30·90·0) 밖의 days는 `/api/process-metrics`처럼
    400으로 잡아야 한다. 고치기 전엔 `process_metrics._normalize_days()`의 ValueError가 안 잡혀 500이었다."""
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    r = client.get("/api/goals/report", params={"days": -5})
    assert r.status_code == 400
    assert "period_days_invalid" in r.json()["detail"]
