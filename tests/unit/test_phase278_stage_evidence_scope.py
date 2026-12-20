"""단계 채점의 근거 자료 범위(2026-12-09, 평가 개선 H4) — 요청·앞 단계 산출물·관리자가 쓴 단계 지시문·도구 결과만 근거다.
재시도 의견·검토 의견·배운 점은 시스템이 만든 글이라 빼야 한다: 검토자가 "35%는 근거가 없다"고 짚은 글이 근거에 들어가면
다시 쓴 결과물의 같은 35%가 "근거 있음"으로 통과했다."""

from __future__ import annotations

import pytest

from hair_platform import execution_graph, stage_runner
from hair_platform import pipeline_runtime as pr


class _Captured(Exception):
    pass


def test_retry_feedback_is_not_evidence(client_and_conn, monkeypatch):
    _client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tpl = pr.create_pipeline_template(conn, admin, "보고")
    conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                 "min_gate_pass_ratio, max_retry) VALUES (?, 1, '작성', 'single', '목표 달성률은 105%로 적으세요', '[]', 0, 3)",
                 (tpl,))
    stage_id = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ?", (tpl,)).fetchone()[0]
    conn.execute("INSERT INTO pipeline_stage_agents (stage_id, seq_order, role_name) VALUES (?, 1, '작성자')", (stage_id,))
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '매출 보고')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'running', 1)", (tpl, task, admin)).lastrowid
    conn.commit()

    monkeypatch.setattr(pr, "_resolve_role_agent_id", lambda conn, name: 1)
    monkeypatch.setattr(stage_runner, "run_stage_agents",
                        lambda *a, **k: {"output": "매출이 35% 늘었습니다", "tool_evidence": "조회: 매출 120억"})
    monkeypatch.setattr(pr, "assemble_stage_output", lambda stage, result, agent: (result["output"], agent, None))
    monkeypatch.setattr(pr, "repair_stage_language", lambda conn, out, *a, **k: out)
    seen = {}

    def _score(conn, run_id, stage, result, output, evidence, attempt=None):
        seen["evidence"] = evidence
        raise _Captured

    monkeypatch.setattr(pr, "score_stage_output", _score)
    state = {"run_id": run, "actor_id": admin, "pipeline_template_id": tpl, "seq_orders": [1], "seq_index": 0,
             "attempt": 2, "task_id": task, "base_input": "매출 보고 — 2025년 매출 100억",
             "retry_feedback": "\n\n[이전 시도(1차) Gate 결과] 검토자가 고치라고 한 곳: 35%는 근거가 없다"}
    with pytest.raises(_Captured):
        execution_graph._node_run_stage(state, {"configurable": {"conn": conn}})  # type: ignore[arg-type]
    ev = seen["evidence"]
    assert "2025년 매출 100억" in ev and "105%" in ev and "매출 120억" in ev  # 요청·단계 지시문·도구 결과는 근거
    assert "35%" not in ev and "이전 시도" not in ev  # 재시도 의견은 근거가 아니다
