"""사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 분석 Phase B) — 두 실행 엔진 모두, 실제 API로."""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from hair_platform import human_steps, inbox, process_metrics
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _setup(conn, assignee_user=None, assignee_role=None):
    admin = _uid(conn, "admin1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('사람단계분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "거래처 확인 후 보고")
    pr.add_stage(conn, admin, tid, "자료 조사", "single", [("사람단계분석가", "")])
    hs = pr.add_stage(conn, admin, tid, "거래처 전화 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="거래처에 전화해 납기를 확인하고 결과를 적으세요",
                    human_assignee_user_id=assignee_user, human_assignee_role=assignee_role, human_due_hours=24)
    pr.add_stage(conn, admin, tid, "보고서 작성", "single", [("사람단계분석가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '거래처 납기 확인 보고')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '보고')", (b,)).lastrowid
    conn.commit()
    return tid, hs, task


def _crew(prompts):
    def run(conn, agent_ids, task_descriptions, actor_id, *a, **k):
        prompts.append("\n".join(task_descriptions))
        out = f"AI 결과 {len(prompts)}"  # 단일 Agent 단계는 Agent의 결과가 단계 산출물이 된다
        return {"final_output": out, "agents": [{"agent_id": x, "role_name": "r", "output": out} for x in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}
    return run


def _history(conn, run_id):
    return [(r["name"], r["attempt"], r["status"]) for r in conn.execute(
        "SELECT ps.name, prs.attempt, prs.status FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? ORDER BY ps.seq_order, prs.attempt", (run_id,))]


def _run(client, conn, use_graph):
    member = _uid(conn, "member1")
    tid, hs, task = _setup(conn, assignee_user=member)
    prompts: list[str] = []
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        assert client.post(f"/api/tasks/{task}/execute-pipeline",
                           json={"pipeline_template_id": tid, "use_graph_engine": use_graph}).status_code == 202
        run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)).fetchone()[0]
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
        assert _history(conn, run_id) == [("자료 조사", 1, "passed")]
        items = [i for i in inbox.get_inbox(conn, member, "member") if i["type"] == "human_step"]
        assert len(items) == 1 and items[0]["stage_name"] == "거래처 전화 확인" and "AI 결과 1" in items[0]["input_preview"]
        assert items[0]["due_at"] and items[0]["overdue"] is False
        step = items[0]["human_step_id"]
        client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "x"}).status_code == 403
        client.post("/login", json={"username": "member1", "password": "memberpass"})
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "  "}).status_code == 400
        r = client.post(f"/api/human-steps/{step}/complete", json={"output": "거래처 확인: 납기 12월 5일로 확정"})
        assert r.status_code == 200, r.text
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "다시"}).status_code == 409
    engine = conn.execute("SELECT engine, status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    author = conn.execute("SELECT d.author_type, d.author_id, d.content FROM pipeline_run_stages prs JOIN deliverables d ON d.id = prs.deliverable_id "
                          "JOIN pipeline_stages ps ON ps.id = prs.stage_id WHERE prs.pipeline_run_id = ? AND ps.mode = 'human'",
                          (run_id,)).fetchone()
    return tuple(engine), _history(conn, run_id), prompts, tuple(author), member


@pytest.mark.parametrize("use_graph", [False, True])
def test_human_stage_pauses_then_continues_with_persons_result(client_and_conn, use_graph):
    client, conn = client_and_conn
    (engine, status), history, prompts, author, member = _run(client, conn, use_graph)
    assert engine == ("graph" if use_graph else "legacy") and status == "completed"
    assert history == [("자료 조사", 1, "passed"), ("거래처 전화 확인", 1, "passed"), ("보고서 작성", 1, "passed")]
    assert len(prompts) == 2 and "납기 12월 5일로 확정" in prompts[1]  # 다음 AI 단계가 사람의 결과를 받는다
    assert author == ("human", member, "거래처 확인: 납기 12월 5일로 확정")


def test_both_engines_record_the_same_history(client_and_conn):
    client, conn = client_and_conn
    legacy = _run(client, conn, False)
    graph = _run(client, conn, True)
    assert legacy[1] == graph[1] and legacy[3][0] == graph[3][0] == "human"


def test_assignee_by_role_picks_least_loaded_person_with_account(client_and_conn):
    _, conn = client_and_conn
    m1, m2 = _uid(conn, "member1"), _uid(conn, "manager1")
    for name, uid in (("영업 A", m1), ("영업 B", m2)):
        conn.execute("INSERT INTO human_pool (name, role, skill_tags, user_id) VALUES (?, '영업 담당', '[]', ?)", (name, uid))
    conn.execute("INSERT INTO human_pool (name, role, skill_tags) VALUES ('계정 없음', '영업 담당', '[]')")
    conn.commit()
    tid, hs, task = _setup(conn, assignee_role="영업 담당")
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (hs,)).fetchone()
    run = {"id": 0, "actor_id": _uid(conn, "admin1")}
    first = human_steps.resolve_assignee(conn, stage, run)
    conn.execute("INSERT INTO human_step_tasks (pipeline_run_id, stage_id, attempt, assignee_user_id) VALUES (999, ?, 1, ?)", (hs, first))
    conn.commit()
    second = human_steps.resolve_assignee(conn, stage, run)
    assert {first, second} == {m1, m2}  # 맡은 일이 적은 사람에게
    plain = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = 1", (tid,)).fetchone()
    assert human_steps.resolve_assignee(conn, plain, run) == run["actor_id"]  # 지정이 없으면 실행을 시작한 사람


def test_stage_settings_validation(client_and_conn):
    _, conn = client_and_conn
    _tid, hs, _task = _setup(conn)
    admin = _uid(conn, "admin1")
    with pytest.raises(ValueError, match="invalid_human_assignee"):
        pr.update_stage(conn, admin, hs, human_assignee_user_id=_uid(conn, "viewer1"))
    with pytest.raises(ValueError, match="invalid_human_due_hours"):
        pr.update_stage(conn, admin, hs, human_due_hours=999)
    with pytest.raises(ValueError, match="stage_needs_at_least_one_agent"):
        pr.add_stage(conn, admin, _tid, "AI 단계", "single", [])


def test_process_metrics_count_human_work_separately(client_and_conn):
    client, conn = client_and_conn
    _run(client, conn, False)
    conn.execute("UPDATE human_step_tasks SET created_at = datetime('now', '-2 hours')")
    conn.execute("UPDATE pipeline_run_stages SET started_at = datetime('now', '-2 hours') WHERE stage_id IN "
                 "(SELECT id FROM pipeline_stages WHERE mode = 'human')")
    conn.commit()
    tid = conn.execute("SELECT id FROM pipeline_templates WHERE name = '거래처 확인 후 보고'").fetchone()[0]
    s = process_metrics.template_detail(conn, tid, 30)["summary"]
    assert s["human_work_mean_seconds"] >= 7000  # 약 2시간 — AI 작업에 들어가지 않는다
    assert (s["ai_mean_seconds"] or 0) < 600
    assert s["automation_rate"] is not None and s["automation_rate"] < 1  # 사람 작업 단계는 자동 처리가 아니다


def test_old_database_mode_check_is_migrated(tmp_path):
    import sqlite3

    from hair_platform import db_migrations

    conn = sqlite3.connect(tmp_path / "old.db")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE pipeline_stages (id INTEGER PRIMARY KEY, name TEXT, mode TEXT NOT NULL DEFAULT 'single' "
                 + db_migrations._NEW_STAGE_MODE_CHECK + ")")
    conn.execute("INSERT INTO pipeline_stages (name, mode) VALUES ('a', 'plan_merge')")
    conn.commit()
    db_migrations._migrate_pipeline_stage_human_mode(conn)
    conn.execute("INSERT INTO pipeline_stages (name, mode) VALUES ('b', 'human')")  # 예전 CHECK였으면 실패
    assert [tuple(r) for r in conn.execute("SELECT name, mode FROM pipeline_stages ORDER BY id")] == [("a", "plan_merge"), ("b", "human")]
    assert json.dumps(1)
