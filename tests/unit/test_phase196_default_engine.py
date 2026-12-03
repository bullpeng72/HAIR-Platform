"""실행 엔진은 LangGraph 하나(2026-12-01, 기존 실행 엔진 제거). 예전엔 "기존 실행엔진으로 실행"(use_graph_engine=false)·
`HAIR_PIPELINE_ENGINE=legacy`·LangGraph 미설치일 때 기존 엔진으로 돌았다 — 이제 LangGraph는 기본 의존성이고, 예전 엔진으로
시작해 결재를 기다리던 실행도 결정하면 그 단계부터 LangGraph로 이어 간다."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from hair_platform import env_setup, execution_graph
from hair_platform import pipeline_runtime as pr


def _setup(conn, stages=1):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('기본엔진분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "기본 엔진")
    for i in range(stages):
        pr.add_stage(conn, admin, tid, f"작성{i + 1}", "single", [("기본엔진분석가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    conn.commit()
    return admin, tid, task


def _crew(conn, agent_ids, task_descriptions, actor_id, *a, **k):
    return {"final_output": "결과", "agents": [{"agent_id": x, "role_name": "r", "output": "o"} for x in agent_ids],
            "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}


def test_new_runs_always_use_langgraph_even_if_old_client_asks_for_legacy(client_and_conn):
    client, conn = client_and_conn
    _, tid, task = _setup(conn)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.team_runtime.run", side_effect=_crew):
        r = client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": False})
    assert r.status_code == 202, r.text
    row = conn.execute("SELECT engine, status FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()
    assert tuple(row) == ("graph", "completed")


def test_engine_setting_is_gone():
    assert "HAIR_PIPELINE_ENGINE" not in [v.key for v in env_setup.ENV_VARS]
    assert not any("HAIR_PIPELINE_ENGINE" in m for _l, m in env_setup.cross_check({"HAIR_PIPELINE_ENGINE": "legacy"}))
    assert not hasattr(pr, "choose_graph_engine") and not hasattr(pr, "default_engine")


def test_scheduled_trigger_and_inbound_runs_use_langgraph(client_and_conn, monkeypatch):
    _, conn = client_and_conn
    admin, tid, task = _setup(conn)
    kinds = []
    monkeypatch.setattr("hair_platform.job_queue.enqueue", lambda conn_, kind, *a, **k: kinds.append(kind) or 1)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    assert pr.enqueue_new_run(conn, run_id, admin) == "graph"
    assert kinds == ["pipeline.graph"]
    src = Path(__file__).resolve().parents[2] / "src/hair_platform"
    for name in ("automation.py", "triggers.py", "inbound.py"):
        assert 'enqueue(conn, "pipeline.stage"' not in (src / name).read_text(), name


def test_old_engine_run_waiting_for_approval_continues_on_langgraph(client_and_conn):
    """업그레이드 전 예전 엔진으로 시작해 1단계 결재를 기다리던 실행 — 승인하면 2단계부터 LangGraph로 끝까지."""
    _, conn = client_and_conn
    admin, tid, task = _setup(conn, stages=2)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    stage1 = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = 1", (tid,)).fetchone()[0]
    conn.execute("UPDATE pipeline_runs SET engine = 'legacy', status = 'paused_for_approval' WHERE id = ?", (run_id,))
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) "
                      "VALUES (?, ?, 1, 'passed', '1단계 결과')", (run_id, stage1)).lastrowid
    conn.commit()
    pr.resolve_stage_decision(conn, admin, rs, True, "좋습니다")
    with patch("hair_platform.team_runtime.run", side_effect=_crew):
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    row = conn.execute("SELECT engine, status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert tuple(row) == ("graph", "completed")
    history = conn.execute("SELECT s.seq_order, rs.status FROM pipeline_run_stages rs JOIN pipeline_stages s ON s.id = rs.stage_id "
                           "WHERE rs.pipeline_run_id = ? ORDER BY rs.id", (run_id,)).fetchall()
    assert [tuple(h) for h in history] == [(1, "approved"), (2, "passed")]


def test_rejected_old_engine_run_retries_with_the_reason(client_and_conn):
    _, conn = client_and_conn
    admin, tid, task = _setup(conn)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    stage1 = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,)).fetchone()[0]
    conn.execute("UPDATE pipeline_runs SET engine = 'legacy', status = 'paused_for_approval' WHERE id = ?", (run_id,))
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) "
                      "VALUES (?, ?, 1, 'passed', '초안')", (run_id, stage1)).lastrowid
    conn.commit()
    pr.resolve_stage_decision(conn, admin, rs, False, "표를 넣어 주세요")
    seen = []

    def crew(conn_, agent_ids, task_descriptions, actor_id, *a, **k):
        seen.append(" ".join(task_descriptions))
        return _crew(conn_, agent_ids, task_descriptions, actor_id)

    with patch("hair_platform.team_runtime.run", side_effect=crew):
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    assert seen and "표를 넣어 주세요" in seen[0]  # 사람 반려 사유가 다음 시도 지시에
    attempts = [r[0] for r in conn.execute("SELECT attempt FROM pipeline_run_stages WHERE pipeline_run_id = ? ORDER BY id", (run_id,))]
    assert attempts == [1, 2]
