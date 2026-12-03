"""알림에서 바로 열기·업무 현황을 AI에게 묻기(2026-12-01, AI Native Phase L)."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import conversation_jobs, execution_graph
from hair_platform import conversations, integrations, links, personal_notify, work_status
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _human_step_for(conn, owner_name, assignee_name):
    owner, assignee = _uid(conn, owner_name), _uid(conn, assignee_name)
    tid = pr.create_pipeline_template(conn, owner, f"{assignee_name} 확인 프로세스")
    hs = pr.add_stage(conn, owner, tid, "담당자 확인", "human", [])
    pr.update_stage(conn, owner, hs, instructions="확인", human_assignee_user_id=assignee)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '확인 요청')", (owner,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '확인 담당')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, owner, tid, task)
    execution_graph.continue_pipeline_graph_job(conn, run_id, owner)
    return task


# ---------- 1. 바로 열기 링크 ----------

def test_links_only_when_public_url_is_set(monkeypatch):
    monkeypatch.delenv("HAIR_PUBLIC_URL", raising=False)
    assert links.link("approval", 12) is None and links.suffix("task", 3) == ""
    monkeypatch.setenv("HAIR_PUBLIC_URL", "http://hair.local:8000/")
    assert links.link("approval", 12) == "http://hair.local:8000/#approval-12"
    assert links.suffix("task", 3) == "\n바로 열기: http://hair.local:8000/#task-3"
    assert links.link("evil", 1) is None and links.link("task", "1;rm") is None  # 모르는 종류·이상한 번호는 붙이지 않는다
    monkeypatch.setenv("HAIR_PUBLIC_URL", "hair.local:8000")  # http(s)가 아니면 링크 없음
    assert links.link("task", 3) is None
    assert links.for_inbox_item({"type": "approval_pending", "approval_id": 5}) is None


def test_channel_notifications_carry_links(client_and_conn, monkeypatch):
    _, conn = client_and_conn
    admin = _uid(conn, "admin1")
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '결재 알림')", (admin,)).lastrowid
    t = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '결재 받을 일')", (b,)).lastrowid
    a = conn.execute("INSERT INTO approvals (subject_type, subject_id, requested_by, status, step) VALUES ('assignment', ?, ?, 'pending', 1)",
                     (t, admin)).lastrowid
    conn.commit()
    monkeypatch.delenv("HAIR_PUBLIC_URL", raising=False)
    text = next(e[2] for e in integrations.collect_events(conn) if e[0] == f"approval:{a}")
    assert "바로 열기" not in text  # 주소를 안 정하면 예전과 같다
    monkeypatch.setenv("HAIR_PUBLIC_URL", "https://hair.example")
    text = next(e[2] for e in integrations.collect_events(conn) if e[0] == f"approval:{a}")
    assert text.endswith(f"바로 열기: https://hair.example/#approval-{a}")
    line = personal_notify._with_link({"type": "human_step", "task_id": t, "template_name": "x", "stage_name": "y"})
    assert line.endswith(f"https://hair.example/#task-{t}")


# ---------- 2. 업무 현황 ----------

def test_wants_only_work_questions():
    for q in ("내 결재 대기 뭐 있어?", "이번 주 기한 넘는 일 알려줘", "보고서 프로세스 병목은?", "내 할 일 정리해줘"):
        assert work_status.wants(q), q
    for q in ("엑셀 VLOOKUP 어떻게 써?", "회의록 요약해줘", "", None):
        assert not work_status.wants(q), q


def test_context_is_scoped_to_the_asker(client_and_conn):
    _, conn = client_and_conn
    _human_step_for(conn, "admin1", "admin1")  # admin 자신의 사람 작업
    _human_step_for(conn, "admin1", "member1")
    member_ctx = work_status.context_for_question(conn, _uid(conn, "member1"), "내 할 일 뭐 있어?")
    assert member_ctx and "member1님 기준" in member_ctx
    assert "member1 확인 프로세스" in member_ctx and "admin1 확인 프로세스" not in member_ctx  # 남의 일은 없다
    assert "프로세스 성과" not in member_ctx  # 그 화면을 못 보는 역할
    admin_ctx = work_status.context_for_question(conn, _uid(conn, "admin1"), "내 결재 대기랑 병목 알려줘")
    assert "admin1 확인 프로세스" in admin_ctx and "프로세스 성과" in admin_ctx
    assert work_status.context_for_question(conn, _uid(conn, "member1"), "회의록 요약해줘") is None


def test_default_ai_gets_work_context_only_for_work_questions(client_and_conn):
    _, conn = client_and_conn
    member = _uid(conn, "member1")
    _human_step_for(conn, "admin1", "member1")

    def run(question):
        conv_id = conversations.create_conversation(conn, member, "현황")["id"]
        conversations.create_message(conn, conv_id, member, question)
        job_id = conversation_jobs.start_default_ai_job(conn, conv_id, member)
        with patch("hair_platform.llm.call_llm", return_value="답") as plain, \
                patch("hair_platform.llm.call_llm_with_tools", return_value="답") as tools:
            conversation_jobs.run_default_ai_job(conn, job_id, conv_id, member)
        call = plain if plain.call_count else tools
        return call.call_args[0][2]

    assert "[HAIR 업무 현황" in run("지금 내가 처리할 일 뭐 있어?")
    assert "[HAIR 업무 현황" not in run("엑셀 VLOOKUP 어떻게 써?")
