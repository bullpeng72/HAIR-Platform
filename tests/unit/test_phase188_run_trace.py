"""실행 추적(2026-11-29, AI Agent 관점 Phase B) — 모델 호출 기록에 파이프라인 단계·시도·걸린 시간이 붙고, 진행 카드에는
단계·시도별 합계가, `/api/pipeline-runs/{id}/trace`에는 모델·도구 호출이 시간 순으로 나온다. 두 실행 엔진 모두."""

from __future__ import annotations

import datetime as dt
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from hair_platform import execution_graph, llm_usage, tool_audit
from hair_platform import pipeline_runtime as pr


def _fake_crew(conn, agent_ids, task_descriptions, actor_id, **kwargs):
    # CrewAI(litellm) 경로가 남기는 기록과 같게 — 콜백이 시작·끝 시각을 넘긴다.
    start = dt.datetime.now()
    llm_usage._litellm_success({"model": "ollama_chat/qwen3", "litellm_params": {"custom_llm_provider": "ollama_chat"}},
                               {"usage": {"prompt_tokens": 1200, "completion_tokens": 300}}, start,
                               start + dt.timedelta(milliseconds=1500))
    tool_audit.record("웹검색", "웹검색", {"q": "x"}, "결과", 40, ok=True)
    return {"final_output": "결과", "agents": [{"agent_id": a, "role_name": "r", "output": "o"} for a in agent_ids],
            "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}


def _setup(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('추적분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "실행 추적")
    s1 = pr.add_stage(conn, admin, tid, "조사", "single", [("추적분석가", "")])
    s2 = pr.add_stage(conn, admin, tid, "정리", "single", [("추적분석가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    conn.commit()
    return admin, tid, (s1, s2), task


@pytest.mark.parametrize("engine", ["legacy", "graph"])
def test_model_calls_carry_stage_attempt_and_duration(client_and_conn, engine):
    _, conn = client_and_conn
    admin, tid, (s1, s2), task = _setup(conn)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_crew):
        if engine == "legacy":
            pr.run_pipeline_stage_job(conn, run_id, admin)
        else:
            execution_graph.run_pipeline_graph_job(conn, run_id, admin)
    rows = [tuple(r) for r in conn.execute(
        "SELECT stage_id, stage_attempt, duration_ms, prompt_tokens, source FROM llm_usage WHERE pipeline_run_id = ? ORDER BY id",
        (run_id,))]
    assert rows == [(s1, 1, 1500, 1200, "crewai"), (s2, 1, 1500, 1200, "crewai")]

    run = pr.list_pipeline_runs_for_task(conn, task)[0]
    usage = [sr["usage"] for sr in run["stage_results"]]
    assert usage == [{"calls": 1, "prompt_tokens": 1200, "completion_tokens": 300, "duration_ms": 1500, "untimed": 0,
                      "cost": None, "unpriced": 1}] * 2  # 단가 미입력 모델 — 금액 없이


def test_trace_endpoint_orders_events_and_checks_access(client_and_conn):
    client, conn = client_and_conn
    admin, tid, (s1, _s2), task = _setup(conn)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_crew):
        pr.run_pipeline_stage_job(conn, run_id, admin)
    with llm_usage.scope(pipeline_run_id=run_id):  # 단계 밖 호출(결재 도우미 등)
        llm_usage.record("anthropic", "claude-x", 10, 5, duration_ms=200)

    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/pipeline-runs/{run_id}/trace").status_code == 403  # 참가자 아님
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    assert client.get("/api/pipeline-runs/999999/trace").status_code == 404
    body = client.get(f"/api/pipeline-runs/{run_id}/trace").json()
    kinds = [(e["kind"], e["stage"]) for e in body["events"]]
    assert kinds == [("model", "1. 조사"), ("tool", "1. 조사"), ("model", "2. 정리"), ("tool", "2. 정리"), ("model", None)]
    assert body["total"] == {"model_calls": 3, "tool_calls": 2, "prompt_tokens": 2410, "completion_tokens": 605,
                             "model_ms": 3200, "tool_ms": 80, "outside_stage_calls": 1, "fallback_calls": 0,
                             "masked": 0, "local_only_withheld": 0, "local_model_switches": 0, "cost": 0, "unpriced_calls": 3}
    assert body["truncated"] is False and body["events"][0]["via"] == "CrewAI"


def test_direct_and_ollama_calls_record_duration(client_and_conn):
    _, conn = client_and_conn
    llm_usage.record_anthropic("claude-x", SimpleNamespace(usage=SimpleNamespace(input_tokens=3, output_tokens=4)),
                               started=time.monotonic() - 0.25)
    llm_usage.record_ollama("qwen3", {"prompt_eval_count": 5, "eval_count": 6, "total_duration": 2_500_000_000})
    llm_usage.record_openai("gpt-x", SimpleNamespace(usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1)))
    rows = [tuple(r) for r in conn.execute("SELECT model, duration_ms, stage_id FROM llm_usage ORDER BY id DESC LIMIT 3")]
    by = {m: d for m, d, _ in rows}
    assert 240 <= by["claude-x"] < 2000 and by["qwen3"] == 2500 and by["gpt-x"] is None  # started 없으면 시간 없이
    assert all(st is None for *_x, st in rows)  # 단계 밖


def test_old_schema_without_trace_columns_still_records(tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / "old.db", check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.executescript(llm_usage.SCHEMA)
    for col in ("task_id", "agent_id", "pipeline_run_id", "conversation_id", "user_id"):
        conn.execute(f"ALTER TABLE llm_usage ADD COLUMN {col} INTEGER")
    prev = llm_usage._CONN
    llm_usage.configure(conn)
    try:
        llm_usage.record("ollama", "m", 1, 2, duration_ms=10)
    finally:
        llm_usage.configure(prev)
    assert conn.execute("SELECT prompt_tokens, completion_tokens FROM llm_usage").fetchone()[:] == (1, 2)
    assert llm_usage.usage_by_stage_attempt(conn, 1) == {}


def test_inline_js_has_trace_panel_and_no_html_comment_opener():
    from pathlib import Path

    js = Path(__file__).resolve().parents[2] / "src/hair_platform/webui_assets/js"
    core = (js / "00-core.js").read_text()
    assert "data-run-trace" in (js / "05-mywork.js").read_text() and "/trace\"" in core


def test_cost_uses_registry_prices(client_and_conn):
    """금액(2026-11-29, AI Agent 2차 Phase C) — 모델 레지스트리 단가(100만 토큰당)가 있는 모델만 더한다."""
    _, conn = client_and_conn
    conn.execute("INSERT INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) VALUES ('openai', 'priced', 2.0, 8.0)")
    conn.commit()
    with llm_usage.scope(pipeline_run_id=8801):
        llm_usage.record("openai", "priced", 500_000, 100_000, duration_ms=10)   # 1.0 + 0.8 = 1.8
        llm_usage.record("ollama", "free-local", 1000, 1000, duration_ms=10)  # 단가 없음
    t = llm_usage.run_trace(conn, 8801)
    assert t["total"]["cost"] == 1.8 and t["total"]["unpriced_calls"] == 1
    assert [e["cost"] for e in t["events"]] == [1.8, None]
