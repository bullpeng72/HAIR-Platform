"""위험 기반 LLM 채점·대화 품질 추이(2026-12-09, 평가 개선 S10·H7)."""

from __future__ import annotations

import json

from hair_platform import agent_changes, agent_evaluation, evaluation_config, llm_usage, tool_audit
from hair_platform import pipeline_runtime as pr


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def test_judge_runs_risk_first():
    cfg = {"judge": {"enabled": True, "sample_rate": 0.0, "provider": "ollama", "model": "m", "blend_weight": 0.7,
                     "independent_provider": None, "independent_model": None}}
    assert agent_evaluation._judge_kwargs(cfg, "작성자")["judge_select"] == "risk"


def test_human_approval_stage_is_judged_even_at_rate_zero(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "보고")
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                         "min_gate_pass_ratio, max_retry, requires_human_approval) VALUES (?, 1, '작성', 'single', '', '[]', 0, 1, 1)",
                         (tpl,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고서')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'running', 1)", (tpl, task, admin)).lastrowid
    conn.commit()
    evaluation_config.configure(conn)
    assert evaluation_config.stage_needs_human(stage) is True
    calls = []
    judged = '{"completeness": 4, "relevance": 4, "factual_consistency": 4, "explainability": 4, "reasoning": "근거 있음"}'
    monkeypatch.setattr(agent_evaluation, "_judge_kwargs", lambda cfg, role: {
        "enable_llm_judge": True, "judge_model": "j", "judge_select": "risk", "judge_sample_rate": 0.0,
        "judge_call_fn": lambda s, u, m: calls.append(m) or judged})
    with llm_usage.scope(pipeline_run_id=run), tool_audit.stage(stage, 1):
        agent_evaluation.run_and_score("작성자", lambda: "보고서 본문입니다. 근거는 자료입니다.", long_running=True)
    assert calls == ["j"]


def test_weekly_trend_counts_chat_answers(client_and_conn):
    _client, conn = client_and_conn
    agent = conn.execute("SELECT id FROM agent_pool LIMIT 1").fetchone()[0]
    admin = _uid(conn, "admin1")
    conv = conn.execute("INSERT INTO conversations (title, created_by) VALUES ('t', ?)", (admin,)).lastrowid
    clean = {"A": {"score": 0.9, "passed": True}}
    flagged = {"A": {"score": 0.3, "passed": False}}
    for scores in (clean, clean, flagged):
        conn.execute("INSERT INTO conversation_messages (conversation_id, author_type, author_id, content, gate_scores) "
                     "VALUES (?, 'agent', ?, '답', ?)", (conv, agent, json.dumps(scores)))
    conn.commit()
    last = agent_changes.weekly_trend(conn, agent)[-1]
    assert last["chat_answers"] == 3 and abs(last["chat_clean_rate"] - 0.6667) < 1e-3
