"""프로세스 책임자·검토 주기와 자동화 후보(2026-11-29, AI Native 프로세스 혁신 분석 Phase A)."""

from __future__ import annotations

import json

from hair_platform import automation_candidates, inbox, process_owners
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _brief(conn, user, text, days_ago=1):
    return conn.execute("INSERT INTO briefs (submitted_by, raw_text, created_at) VALUES (?, ?, datetime('now', ?))",
                        (user, text, f"-{days_ago} days")).lastrowid


def _chat(conn, user, text):
    c = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('x', ?)", (user,)).lastrowid
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'human', ?, ?)",
                 (c, user, text))
    conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES (?, 'agent', 1, '답변')", (c,))
    return c


# ------------------------------------------------------------------ 자동화 후보
def test_repeated_requests_become_one_candidate_with_private_chat_text(client_and_conn):
    _, conn = client_and_conn
    member, manager, admin = _uid(conn, "member1"), _uid(conn, "manager1"), _uid(conn, "admin1")
    b1 = _brief(conn, member, "이번 주 거래처 미수금 현황을 엑셀로 정리해 주세요", 10)
    _brief(conn, manager, "거래처 미수금 현황 엑셀로 정리 부탁드립니다", 5)
    _brief(conn, member, "지난달 거래처 미수금 현황을 엑셀 표로 정리해 주세요", 2)
    _chat(conn, admin, "거래처 미수금 현황 엑셀로 좀 정리해줘 — 비밀 메모")
    _brief(conn, member, "신입 사원 교육 일정표를 만들어 주세요", 3)  # 다른 일 — 1건
    conn.commit()
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b1,)).lastrowid
    h = conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES ('회계 담당', '회계', '[]', ?)", (member,)).lastrowid
    conn.execute("INSERT INTO task_time_entries (task_id, human_id, hours, work_date, created_by) VALUES (?, ?, 1.5, date('now'), ?)",
                 (t, h, member))
    conn.commit()
    rows = automation_candidates.candidates(conn)
    assert len(rows) == 1
    c = rows[0]
    assert (c["count"], c["briefs"], c["conversations"], c["people"]) == (4, 3, 1, 3)
    assert "미수금" in c["label"] and "거래처" in c["keywords"]
    assert c["hours_logged"] == 1.5
    assert all("비밀 메모" not in e for e in c["examples"]) and len(c["examples"]) == 3  # 대화 글은 보이지 않는다
    desc = automation_candidates.draft_description(c)
    assert "4건, 3명" in desc and "미수금" in desc and "비밀 메모" not in desc


def test_pipeline_work_one_person_and_dismissed_requests_are_excluded(client_and_conn):
    _, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    ids = [_brief(conn, member, f"주간 영업 실적 보고서를 작성해 주세요 {i}") for i in range(4)]  # 한 사람 4건 — 5건 미만
    conn.commit()
    assert automation_candidates.candidates(conn) == []
    ids.append(_brief(conn, member, "주간 영업 실적 보고서 작성해 주세요"))
    conn.commit()
    rows = automation_candidates.candidates(conn)
    assert len(rows) == 1 and rows[0]["count"] == 5
    # 이미 파이프라인으로 실행된 요청은 빼고 센다
    tid = pr.create_pipeline_template(conn, admin, "영업 보고")
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (ids[0],)).lastrowid
    conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'completed')", (tid, task, admin))
    conn.commit()
    assert automation_candidates.candidates(conn) == []  # 남은 4건(한 사람)
    _brief(conn, _uid(conn, "manager1"), "주간 영업 실적 보고서를 작성 부탁드립니다")
    conn.commit()
    rows = automation_candidates.candidates(conn)
    assert len(rows) == 1
    assert automation_candidates.dismiss(conn, admin, rows[0]["items"]) == 5
    assert automation_candidates.candidates(conn) == []


def test_candidate_api_permissions(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    for i in range(3):
        _brief(conn, member if i < 2 else _uid(conn, "manager1"), f"고객 문의 메일에 답장 초안을 써 주세요 {'가나다'[i]}")
    conn.commit()
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get("/api/process-metrics/automation-candidates").status_code == 403
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    rows = client.get("/api/process-metrics/automation-candidates").json()
    assert len(rows) == 1 and "draft_description" in rows[0]
    assert client.post("/api/process-metrics/automation-candidates/dismiss", json={"items": []}).status_code == 400
    assert client.post("/api/process-metrics/automation-candidates/dismiss", json={"items": rows[0]["items"]}).json() == {"dismissed": 3}


# ------------------------------------------------------------------ 책임자·검토
def _template_with_runs(conn, n_completed=3, failed=2):
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "미수금 정리")
    sid = pr.add_stage(conn, admin, tid, "정리", "single", [("x", "")])
    for i in range(n_completed + failed):
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
        t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
        status = "completed" if i < n_completed else "failed"
        r = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) "
                         "VALUES (?, ?, ?, ?, datetime('now', '-2 hours'), datetime('now', '-1 hours'))", (tid, t, admin, status)).lastrowid
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, gate_scores) VALUES (?, ?, 1, ?, ?)",
                     (r, sid, "passed" if status == "completed" else "failed_retrying", json.dumps({})))
    conn.commit()
    return tid


def test_owner_gets_signals_and_review_reminder_in_inbox(client_and_conn):
    _, conn = client_and_conn
    tid = _template_with_runs(conn)
    member = _uid(conn, "manager1")  # 책임자는 admin·manager(프로세스 화면을 볼 수 있어야 한다)
    assert process_owners.inbox_items(conn, member) == []
    process_owners.set_owner(conn, _uid(conn, "admin1"), tid, member)
    items = [i for i in inbox.get_inbox(conn, member, "manager") if i["type"] == "process_attention"]
    assert len(items) == 1
    item = items[0]
    assert item["template_name"] == "미수금 정리" and item["review_due"] is True and item["runs_since_review"] == 5
    assert any("실패로 끝났습니다" in s for s in item["signals"])  # 5건 중 2건 실패 = 40%
    process_owners.mark_reviewed(conn, member, tid, "실패 원인 확인")
    after = process_owners.inbox_items(conn, member)
    assert after and after[0]["review_due"] is False  # 검토했지만 신호는 그대로 남는다
    assert process_owners.review_state(conn, tid)["reviewed_by_name"] == "manager1"


def test_owner_api_rules(client_and_conn):
    client, conn = client_and_conn
    tid = _template_with_runs(conn, n_completed=1, failed=0)
    member, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.put(f"/api/process-metrics/templates/{tid}/owner", json={"owner_id": member}).status_code == 400  # member는 안 됨
    assert client.put("/api/process-metrics/templates/999999/owner", json={"owner_id": admin}).status_code == 404
    assert client.put(f"/api/process-metrics/templates/{tid}/owner", json={"owner_id": admin}).status_code == 200
    assert client.get(f"/api/process-metrics/templates/{tid}/owner").json()["owner_name"] == "admin1"
    assert client.post(f"/api/process-metrics/templates/{tid}/reviewed").status_code == 403  # manager는 책임자가 아니다
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.post(f"/api/process-metrics/templates/{tid}/reviewed", json={"note": "확인"}).status_code == 200
    assert client.put(f"/api/process-metrics/templates/{tid}/owner", json={"owner_id": None}).json()["owner_id"] is None


def test_briefs_now_record_when_they_arrived(client_and_conn):
    """업무 요청에는 들어온 시각이 없었다 — 이제 넣을 때 트리거로 채운다(요청을 만드는 모든 곳에 적용)."""
    _, conn = client_and_conn
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (_uid(conn, "member1"),)).lastrowid
    conn.commit()
    created = conn.execute("SELECT created_at FROM briefs WHERE id = ?", (b,)).fetchone()[0]
    assert created and conn.execute("SELECT ? >= datetime('now', '-1 minute')", (created,)).fetchone()[0] == 1


def test_overview_lists_owner_and_review_due(client_and_conn):
    client, conn = client_and_conn
    tid = _template_with_runs(conn)
    process_owners.set_owner(conn, _uid(conn, "admin1"), tid, _uid(conn, "manager1"))
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    row = next(t for t in client.get("/api/process-metrics").json()["templates"] if t["template_id"] == tid)
    assert row["owner_name"] == "manager1" and row["review_due"] is True
