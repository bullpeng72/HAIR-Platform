"""진행 점검 뒤 남은 부분(2026-11-30) — 웹훅의 입력 값·인사 자료 메일·개인 메일 재시도·단계를 보는 예상 완료·평가 대기 카드."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from hair_platform import human_steps, inbox, personal_notify, resource_scenarios, run_deadline, run_outcomes, stage_actions, execution_graph
from hair_platform import pipeline_runtime as pr

SMTP = {"host": "smtp.example.com", "port": 587, "ssl": False, "user": "", "password": "", "sender": "hair@example.com"}


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _run_with_human_form(conn):
    """사람 작업(입력 칸)을 끝낸 실행 + 그다음 AI 단계의 단계 기록 — (실행, AI 단계 기록 id)."""
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('웹훅정리가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "계약 등록")
    hs = pr.add_stage(conn, admin, tid, "서명 받기", "human", [])
    pr.update_stage(conn, admin, hs, instructions="서명", human_assignee_user_id=member, human_form="계약 금액 | 숫자 | 필수\n서명일 | 날짜")
    ai = pr.add_stage(conn, admin, tid, "ERP 등록문 작성", "single", [("웹훅정리가", "")])
    stage_actions.set_action(conn, admin, ai, "json_webhook", {"url": "https://erp.example.com/hook"})
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '계약 등록')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '등록')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    human_steps.complete(conn, member, step, "", {"f1": "12,000,000", "f2": "2026-12-01"})
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) VALUES (?, ?, 1, 'passed', "
                      "'ERP 등록문')", (run_id, ai)).lastrowid
    conn.commit()
    return run_id, rs


def test_json_webhook_sends_form_values_as_inputs(client_and_conn):
    _, conn = client_and_conn
    _run, rs = _run_with_human_form(conn)
    pv = stage_actions.preview(conn, rs)
    assert pv is not None and pv["inputs"] == {"서명 받기": {"계약 금액": 12000000, "서명일": "2026-12-01"}}  # 결재자가 미리 본다
    resp = MagicMock(status_code=200, text="ok")
    with patch("httpx.post", return_value=resp) as post:
        out = stage_actions.execute(conn, rs, _uid(conn, "admin1"), run=True)
    assert out is not None and out["status"] == "sent"
    body = post.call_args.kwargs["json"]
    assert body["inputs"] == {"서명 받기": {"계약 금액": 12000000, "서명일": "2026-12-01"}} and body["content"]


def test_hr_import_sets_email_for_linked_accounts_only(client_and_conn):
    _, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id, employee_id) VALUES ('연결됨', '직원', '[]', ?, '20260001')", (member,))
    conn.execute("INSERT INTO human_pool (name, role, skill_tags, employee_id) VALUES ('계정 없음', '직원', '[]', '20260002')")
    conn.commit()
    text = "employee_id,email\n20260001,m1@example.com\n20260002,x@example.com\n20260003,not-an-email\n"
    preview = resource_scenarios.import_people(conn, admin, text, False)
    by = {r["employee_id"]: r for r in preview["rows"]}
    assert by["20260001"]["action"] == "update" and by["20260002"]["action"] == "skip" and "연결된 계정이 없어" in by["20260002"]["detail"]
    assert by["20260003"]["action"] == "error"
    assert conn.execute("SELECT email FROM users WHERE id = ?", (member,)).fetchone()[0] is None  # 미리 보기는 저장하지 않는다
    resource_scenarios.import_people(conn, admin, text, True)
    assert conn.execute("SELECT email FROM users WHERE id = ?", (member,)).fetchone()[0] == "m1@example.com"
    again = resource_scenarios.import_people(conn, admin, text, False)
    assert {r["employee_id"]: r["action"] for r in again["rows"]}["20260001"] == "skip"  # 같은 주소면 바뀐 값 없음


def test_personal_mail_retries_three_times_then_gives_up(client_and_conn):
    client, conn = client_and_conn
    member = _uid(conn, "member1")
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    client.put("/api/me/notifications", json={"email": "m1@example.com", "mode": "instant", "categories": ["human_step"]})
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "재시도 프로세스")
    hs = pr.add_stage(conn, admin, tid, "확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="확인", human_assignee_user_id=member)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '재시도')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '확인')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    calls: list = []
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), \
         patch("hair_platform.integrations.send_email", side_effect=lambda *a: (calls.append(a), (False, "연결 거부"))[1]):
        for _ in range(4):
            personal_notify.run(conn)
    assert len(calls) == 3  # 세 번까지 다시 보내고 그만
    with patch("hair_platform.integrations.smtp_settings", return_value=SMTP), \
         patch("hair_platform.integrations.send_email", side_effect=lambda *a: (calls.append(a), (True, None))[1]):
        personal_notify.run(conn)
    assert len(calls) == 3  # 포기한 일은 다시 보내지 않는다
    assert conn.execute("SELECT fail_count FROM user_notify_prefs WHERE user_id = ?", (member,)).fetchone()[0] == 0


def test_expected_finish_follows_stage_and_human_due(client_and_conn):
    _, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    tid = pr.create_pipeline_template(conn, admin, "단계 예상 프로세스")
    s1 = pr.add_stage(conn, admin, tid, "확인 1", "human", [])
    s2 = pr.add_stage(conn, admin, tid, "확인 2", "human", [])
    for s in (s1, s2):
        pr.update_stage(conn, admin, s, instructions="확인", human_assignee_user_id=member, human_due_hours=48)
    for _ in range(3):  # 보통 2시간
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
        t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'x')", (b,)).lastrowid
        conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, created_at, finished_at) VALUES (?, ?, ?, "
                     "'completed', datetime('now', '-5 hours'), datetime('now', '-3 hours'))", (tid, t, admin))
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'y')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'y')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)  # 1단계 사람 작업 — 기한 48시간
    now = datetime.now(timezone.utc)
    a = run_deadline.assess(conn, run_id, now=now)
    exp = datetime.strptime(a["expected_finish"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    assert exp > now + timedelta(hours=47)  # 사람 작업 기한(48시간) + 남은 1단계 몫 — 보통 2시간만 보고 끝나지 않는다


def test_feedback_pending_card(client_and_conn):
    _, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "평가 대기 프로세스")
    runs = []
    for finished in ("-2 days", "-3 hours", "-10 days"):
        b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'z')", (admin,)).lastrowid
        t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '평가')", (b,)).lastrowid
        runs.append(conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, finished_at) VALUES (?, ?, ?, "
                                 "'completed', datetime('now', ?))", (tid, t, admin, finished)).lastrowid)
    conn.commit()
    items = [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "feedback_pending"]
    assert len(items) == 1 and [r["run_id"] for r in items[0]["runs"]] == [runs[0]]  # 하루~7일 전에 끝난 것만
    run_outcomes.set_feedback(conn, admin, runs[0], "as_is", None)
    assert not [i for i in inbox.get_inbox(conn, admin, "admin") if i["type"] == "feedback_pending"]
