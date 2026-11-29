"""기본 실행 엔진을 LangGraph로(2026-11-29) — 두 엔진 전체 비교(`test_phase195`)에서 차이를 없앤 뒤 바꿨다.
실행 화면에서 "기존 실행엔진으로 실행"(use_graph_engine=false)을 고르거나 `HAIR_PIPELINE_ENGINE=legacy`로 되돌릴 수 있고,
LangGraph가 설치되지 않은 서버에서는 조용히 기존 엔진으로 돈다."""

from __future__ import annotations

from unittest.mock import patch

from hair_platform import env_setup
from hair_platform import pipeline_runtime as pr


def _setup(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('기본엔진분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "기본 엔진")
    pr.add_stage(conn, admin, tid, "작성", "single", [("기본엔진분석가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    conn.commit()
    return tid, task


def _crew(conn, agent_ids, task_descriptions, actor_id, *a, **k):
    return {"final_output": "결과", "agents": [{"agent_id": x, "role_name": "r", "output": "o"} for x in agent_ids],
            "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}


def _engine_of_new_run(client, conn, body_extra):
    tid, task = _setup(conn)
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew):
        r = client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, **body_extra})
    assert r.status_code == 202, r.text
    return conn.execute("SELECT engine, status FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()


def test_default_is_langgraph_and_checkbox_opts_out(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    monkeypatch.delenv("HAIR_PIPELINE_ENGINE", raising=False)
    assert tuple(_engine_of_new_run(client, conn, {})) == ("graph", "completed")
    assert tuple(_engine_of_new_run(client, conn, {"use_graph_engine": False})) == ("legacy", "completed")


def test_env_rollback_and_missing_install_fall_back_to_legacy(client_and_conn, monkeypatch):
    client, conn = client_and_conn
    monkeypatch.setenv("HAIR_PIPELINE_ENGINE", "legacy")
    assert _engine_of_new_run(client, conn, {})["engine"] == "legacy"
    assert _engine_of_new_run(client, conn, {"use_graph_engine": True})["engine"] == "graph"  # 한 번만 LangGraph로
    monkeypatch.delenv("HAIR_PIPELINE_ENGINE")
    with patch("hair_platform.graph_engine_available", return_value=False):
        assert _engine_of_new_run(client, conn, {})["engine"] == "legacy"  # 설치 안 됨 — 조용히 기존 엔진


def test_choose_graph_engine_rules(client_and_conn, monkeypatch):
    _, conn = client_and_conn
    tid, _ = _setup(conn)
    monkeypatch.delenv("HAIR_PIPELINE_ENGINE", raising=False)
    assert pr.default_engine() == "graph" and pr.choose_graph_engine(conn, tid, None) is True
    assert pr.choose_graph_engine(conn, tid, False) is False
    monkeypatch.setenv("HAIR_PIPELINE_ENGINE", "nonsense")
    assert pr.default_engine() == "graph"  # 모르는 값이면 기본값
    with patch("hair_platform.execution_graph.validate_template_supported", side_effect=ValueError("unsupported")):
        assert pr.choose_graph_engine(conn, tid, None) is False  # 지원하지 않는 템플릿 — 기존 엔진


def test_env_var_is_registered_and_validated():
    assert "HAIR_PIPELINE_ENGINE" in [v.key for v in env_setup.ENV_VARS]
    warned = [m for _lvl, m in env_setup.cross_check({"HAIR_PIPELINE_ENGINE": "langgraph"})]
    assert any("HAIR_PIPELINE_ENGINE" in m for m in warned)
    assert not any("HAIR_PIPELINE_ENGINE" in m for _l, m in env_setup.cross_check({"HAIR_PIPELINE_ENGINE": "legacy"}))


def test_scheduled_trigger_and_inbound_runs_use_default_engine(client_and_conn, monkeypatch):
    """정기 실행·이벤트 트리거·외부 입력 트리거가 새로 만든 실행 — 예전엔 기본 엔진을 바꾼 뒤에도 늘 기존 엔진으로 돌았다."""
    _, conn = client_and_conn
    tid, task = _setup(conn)
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    kinds = []
    monkeypatch.setattr("hair_platform.job_queue.enqueue", lambda conn_, kind, *a, **k: kinds.append(kind) or 1)
    monkeypatch.delenv("HAIR_PIPELINE_ENGINE", raising=False)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    assert pr.enqueue_new_run(conn, run_id, admin) == "graph"
    monkeypatch.setenv("HAIR_PIPELINE_ENGINE", "legacy")
    assert pr.enqueue_new_run(conn, run_id, admin) == "legacy"
    assert kinds == ["pipeline.graph", "pipeline.stage"]
    from pathlib import Path

    src = Path(__file__).resolve().parents[2] / "src/hair_platform"
    for name in ("automation.py", "triggers.py", "inbound.py"):
        assert 'enqueue(conn, "pipeline.stage"' not in (src / name).read_text(), name  # 기존 엔진 고정이 남지 않게
