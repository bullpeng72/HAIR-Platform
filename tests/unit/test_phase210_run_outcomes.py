"""결과가 쓸 만했나·잰 시간으로 본 가치(2026-11-30, AI Native 재분석 Phase C)."""

from __future__ import annotations

from hair_platform import pipeline_runtime as pr
from hair_platform import process_metrics, run_outcomes


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _template(conn, name="견적 프로세스"):
    admin = _uid(conn, "admin1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('결과평가가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, name)
    sid = pr.add_stage(conn, admin, tid, "작성", "single", [("결과평가가", "")])
    conn.commit()
    return tid, sid


def _human(conn):
    r = conn.execute("SELECT id FROM human_pool WHERE name = '시간 기록자'").fetchone()
    if r:
        return r[0]
    hid = conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('시간 기록자', '직원', '[]')").lastrowid
    conn.commit()
    return hid


def _run(conn, tid, requester, text="거래처 견적서를 작성해 주세요 금액 포함", status="completed", hours=None):
    admin = _uid(conn, "admin1")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (requester, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    rid = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) VALUES (?, ?, ?, ?, datetime('now'))",
                       (tid, task, admin, status)).lastrowid
    if hours:
        conn.execute("INSERT INTO task_time_entries (task_id, human_id, hours, work_date, created_by) VALUES (?, ?, ?, date('now'), ?)",
                     (task, _human(conn), hours, admin))
    conn.commit()
    return rid


def _plain_brief(conn, user, text, hours):
    """파이프라인 없이 처리된 업무 요청 + 기록된 작업 시간."""
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (user, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    conn.execute("INSERT INTO task_time_entries (task_id, human_id, hours, work_date, created_by) VALUES (?, ?, ?, date('now'), ?)",
                 (task, _human(conn), hours, user))
    conn.commit()


def test_requester_rates_completed_run_and_metrics_count_it(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    tid, sid = _template(conn)
    r1, r2, r3 = _run(conn, tid, member), _run(conn, tid, member), _run(conn, tid, member)
    running = _run(conn, tid, member, status="running")
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.post(f"/api/pipeline-runs/{r1}/feedback", json={"verdict": "as_is"}).status_code == 403  # 맡긴 사람만
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.post(f"/api/pipeline-runs/{running}/feedback", json={"verdict": "as_is"}).status_code == 400  # 끝난 실행만
    assert client.post(f"/api/pipeline-runs/{r1}/feedback", json={"verdict": "great"}).status_code == 400
    assert client.post(f"/api/pipeline-runs/{r1}/feedback", json={"verdict": "as_is"}).status_code == 200
    assert client.post(f"/api/pipeline-runs/{r2}/feedback", json={"verdict": "edited", "reason": "금액 합계가 틀렸다"}).status_code == 200
    assert client.post(f"/api/pipeline-runs/{r3}/feedback", json={"verdict": "as_is"}).status_code == 200
    assert client.post(f"/api/pipeline-runs/{r3}/feedback", json={"verdict": "unused", "reason": "거래처가 달랐다"}).status_code == 200  # 바꾼다
    client.post("/login", json={"username": "admin1", "password": "adminpass"})  # 실행을 시작한 사람도 답할 수 있다
    assert client.post(f"/api/pipeline-runs/{r1}/feedback", json={"verdict": "edited"}).status_code == 200
    s = run_outcomes.summarize(conn, [r1, r2, r3])
    assert (s["rated"], s["as_is"], s["edited"], s["unused"]) == (3, 0, 2, 1)  # 한 실행에 둘이 답하면 더 나쁜 쪽
    assert s["usable_rate"] == round(2 / 3, 3)
    o = client.get(f"/api/process-metrics/templates/{tid}/outcomes").json()
    assert o["feedback"]["rated"] == 3 and {r["reason"] for r in o["feedback"]["reasons"]} == {"금액 합계가 틀렸다", "거래처가 달랐다"}
    over = next(t for t in client.get("/api/process-metrics").json()["templates"] if t["template_id"] == tid)
    assert over["feedback"]["usable_rate"] == round(2 / 3, 3)
    runs = pr.list_pipeline_runs_for_task(conn, conn.execute("SELECT task_id FROM pipeline_runs WHERE id = ?", (r2,)).fetchone()[0])
    assert member in runs[0]["feedback_rater_ids"] and runs[0]["feedback"][0]["verdict"] == "edited"
    # 이유 하나를 단계의 배운 점 후보로
    r = client.post(f"/api/process-metrics/templates/{tid}/feedback-lesson", json={"run_id": r3, "stage_id": sid})
    assert r.status_code == 200
    lesson = conn.execute("SELECT text, status FROM stage_lessons WHERE id = ?", (r.json()["lesson_id"],)).fetchone()
    assert "거래처가 달랐다" in lesson[0] and lesson[1] == "candidate"
    assert client.post(f"/api/process-metrics/templates/{tid}/feedback-lesson", json={"run_id": r1, "stage_id": sid}).status_code == 404  # 이유 없음


def test_time_reallocation_note_is_optional_and_only_for_the_requester(client_and_conn):
    """아낀 시간 재배치(2.9, 2026-12-15) — 결과 평가와 같은 권한, 강제하지 않는 선택 입력."""
    client, conn = client_and_conn
    tid, _sid = _template(conn)
    member = _uid(conn, "member1")
    r1, running = _run(conn, tid, member), _run(conn, tid, member, status="running")
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.post(f"/api/pipeline-runs/{r1}/time-reallocation", json={"note": "x"}).status_code == 403
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    # run_feedback과 달리 끝나지 않은 실행에도 적을 수 있다(결과가 쓸 만했는지와 무관한 질문이라) — 다만 run_not_found는 그대로 막는다.
    assert client.post("/api/pipeline-runs/999999/time-reallocation", json={"note": "x"}).status_code == 404
    r = client.post(f"/api/pipeline-runs/{running}/time-reallocation", json={"note": "다른 고객 응대에 썼습니다"})
    assert r.status_code == 200 and r.json() == {"run_id": running, "note": "다른 고객 응대에 썼습니다"}
    assert run_outcomes.time_reallocation_for_run(conn, running)[0]["note"] == "다른 고객 응대에 썼습니다"
    # 다시 빈 글로 보내면 지운다(강제하지 않음)
    assert client.post(f"/api/pipeline-runs/{running}/time-reallocation", json={"note": "  "}).json()["note"] is None
    assert run_outcomes.time_reallocation_for_run(conn, running) == []


def test_measured_hours_and_baseline_suggestion(client_and_conn):
    client, conn = client_and_conn
    member, manager = _uid(conn, "member1"), _uid(conn, "manager1")
    tid, _ = _template(conn)
    _run(conn, tid, member, hours=0.5)
    _run(conn, tid, member, hours=1.5)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    o = client.get(f"/api/process-metrics/templates/{tid}/outcomes").json()
    assert o["logged"]["runs_with_entries"] == 2 and o["logged"]["mean_hours"] == 1.0
    assert o["suggestion"]["minutes"] is None and o["suggestion"]["similar"] == 0
    assert client.post(f"/api/process-metrics/templates/{tid}/baseline-suggestion/apply").status_code == 409
    for h in (2.0, 3.0, 4.0):  # 파이프라인 없이 처리된 비슷한 요청
        _plain_brief(conn, manager, "다음 분기 거래처 견적서를 작성해 주세요 금액 포함해서", h)
    _plain_brief(conn, manager, "회의실 예약 현황 정리 부탁", 9.0)  # 다른 일 — 빠진다
    sg = client.get(f"/api/process-metrics/templates/{tid}/outcomes").json()["suggestion"]
    assert sg == {"minutes": 180, "similar": 3, "reason": None}  # 중앙값 3시간
    assert client.post(f"/api/process-metrics/templates/{tid}/baseline-suggestion/apply").status_code == 200
    row = conn.execute("SELECT baseline_minutes, baseline_source FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()
    assert tuple(row) == (180, "measured")
    process_metrics.set_baseline(conn, _uid(conn, "admin1"), tid, 120)
    assert conn.execute("SELECT baseline_source FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()[0] == "manual"
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/process-metrics/templates/{tid}/outcomes").status_code == 403
