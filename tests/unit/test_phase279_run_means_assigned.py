"""실행 = 맡김(2026-12-10, 사용자 보고) — 파이프라인을 실행하면 담당 배정이 함께 확정돼 "내 업무"에 보인다. 이미 실행한 할 일은
배정을 승인해도 다시 돌지 않는다. 작업 목록·결재는 업무 제목과 번호로 알아볼 수 있다."""

from __future__ import annotations

import pytest

from hair_platform import approvals, assignments, deliverables, work_titles
from hair_platform import pipeline_runtime as pr

pytestmark = pytest.mark.usefixtures("ai_approval_required")


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, name):
    token = client.post("/login", json={"username": name + "1", "password": name + "pass"}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _task(conn, user, text="벽돌깨기 게임 개발\n둘째 줄"):
    tpl = pr.create_pipeline_template(conn, user, "개발 파이프라인")
    conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                 "min_gate_pass_ratio, max_retry) VALUES (?, 1, '요구분석', 'single', '', '[]', 0, 1)", (tpl,))
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (user, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '개발 파이프라인')", (brief,)).lastrowid
    conn.commit()
    return tpl, brief, task


def _pipeline_assignments(conn, task):
    return [tuple(r) for r in conn.execute("SELECT status, requested_by FROM assignments WHERE task_id = ? AND "
                                           "resource_type = 'pipeline'", (task,))]


def test_running_a_pipeline_puts_the_task_in_my_work_once(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl, brief, task = _task(conn, admin)
    assert deliverables.list_my_work(conn, admin) == []
    run = pr.start_pipeline_run(conn, admin, tpl, task)
    mine = deliverables.list_my_work(conn, admin)
    assert [(w["task_id"], w["brief_id"], w["brief_title"]) for w in mine] == [(task, brief, "벽돌깨기 게임 개발")]
    conn.execute("UPDATE pipeline_runs SET status = 'failed' WHERE id = ?", (run,))
    pr.start_pipeline_run(conn, admin, tpl, task)
    assert _pipeline_assignments(conn, task) == [("confirmed", admin)]  # 다시 실행해도 배정은 하나


def test_a_waiting_assignment_request_is_confirmed_and_its_approval_closed(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl, _brief, task = _task(conn, admin)
    req = assignments.create_assignment_request(conn, task, "pipeline", tpl, admin)
    conn.commit()
    assert req["status"] == "requested"
    pr.start_pipeline_run(conn, admin, tpl, task)
    assert _pipeline_assignments(conn, task) == [("confirmed", admin)]
    left = conn.execute("SELECT COUNT(*) FROM approvals WHERE subject_type = 'assignment' AND subject_id = ? AND status IN "
                        "('pending', 'waiting')", (req["assignment_id"],)).fetchone()[0]
    assert left == 0


def test_approving_a_second_assignment_does_not_run_a_finished_pipeline_again(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl, _brief, task = _task(conn, admin)
    run = pr.start_pipeline_run(conn, admin, tpl, task)
    conn.execute("UPDATE pipeline_runs SET status = 'completed' WHERE id = ?", (run,))
    conn.execute("UPDATE assignments SET status = 'cancelled' WHERE task_id = ?", (task,))
    req = assignments.create_assignment_request(conn, task, "pipeline", tpl, _uid(conn, "member1"))
    conn.commit()
    _login(client, "admin")
    r = client.post(f"/api/approvals/{req['approval_id']}/decide", json={"approve": True})
    assert r.status_code == 200, r.text
    assert conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0] == 1
    conn.execute("UPDATE pipeline_runs SET status = 'failed'")
    assert pr.already_run(conn, tpl, task) is False  # 실패한 실행은 다시 맡길 수 있다


def test_work_list_says_which_work_it_is(client_and_conn):
    client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl, brief, task = _task(conn, admin)
    run = pr.start_pipeline_run(conn, admin, tpl, task)
    conn.execute("INSERT INTO background_jobs (kind, args, status, requested_by) VALUES "
                 "('conversation.resume_graph_from_approval', ?, 'running', ?)", (f"[{run}]", admin))
    conn.commit()
    _login(client, "admin")
    job = next(j for j in client.get("/api/work").json()["jobs"] if j["pipeline_run_id"] == run)
    assert (job["title"], job["brief_id"], job["task_id"]) == ("벽돌깨기 게임 개발", brief, task)
    assert (job["pipeline_name"], job["stage_name"], job["stage_total"]) == ("개발 파이프라인", "요구분석", 1)
    assert "대화" not in job["label"]
    conn.execute("UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?", (run,))
    conn.commit()
    waiting = client.get("/api/work").json()["waiting_approval"]
    assert [(w["pipeline_run_id"], w["title"]) for w in waiting] == [(run, "벽돌깨기 게임 개발")]


def test_other_peoples_conversation_titles_stay_private(client_and_conn):
    client, conn = client_and_conn
    member, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    conv = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('연봉 협상 상담', ?)", (member,)).lastrowid
    msg = conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content) VALUES "
                       "(?, 'human', ?, 'x')", (conv, member)).lastrowid
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(conversation_jobs)")}
    values = {"conversation_id": conv, "status": "running", "requested_by": member, "trigger_message_id": msg,
              "message_id": msg, "agent_id": 1, "actor_id": member, "trigger_type": "auto_reply"}
    use = {k: v for k, v in values.items() if k in cols}
    for name, c in cols.items():  # 필수 칸은 채운다
        if c[3] and c[4] is None and name not in use and not c[5]:
            use[name] = 1 if "INT" in c[2].upper() else "x"
    job = conn.execute(f"INSERT INTO conversation_jobs ({','.join(use)}) VALUES ({','.join('?' * len(use))})",  # noqa: S608
                       tuple(use.values())).lastrowid
    conn.execute("INSERT INTO background_jobs (kind, args, status, requested_by) VALUES ('conversation.default_ai', ?, 'running', ?)",
                 (f"[{job}]", member))
    conn.commit()
    _login(client, "admin")
    assert "연봉" not in client.get("/api/work").text
    _login(client, "member")
    assert "연봉" in client.get("/api/work").text
    assert admin != member


def test_approval_says_what_is_being_approved(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl, _brief, task = _task(conn, admin)
    run = pr.start_pipeline_run(conn, admin, tpl, task)
    stage = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (tpl,)).fetchone()[0]
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) "
                      "VALUES (?, ?, 1, 'passed', '계획')", (run, stage)).lastrowid
    a = conn.execute("SELECT id FROM assignments WHERE task_id = ?", (task,)).fetchone()[0]
    d = approvals.describe_subject(conn, "pipeline_run_stage", rs)
    assert (d["subject_label"], d["brief_title"]) == ("1단계 결과 승인 — 요구분석", "벽돌깨기 게임 개발")
    assert approvals.describe_subject(conn, "assignment", a)["subject_label"] == "담당 배정 승인(파이프라인)"


def test_short_title():
    assert work_titles.short("\n\n# 제목  입니다\n본문") == "제목 입니다"
    assert work_titles.short("가" * 80).endswith("…") and len(work_titles.short("가" * 80)) == 60
    assert work_titles.short(None) == ""
