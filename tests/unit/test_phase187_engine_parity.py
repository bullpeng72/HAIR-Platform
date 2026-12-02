"""두 실행 엔진의 도구 기록·필수 도구 판정이 같은가(2026-11-29, AI Agent 관점 Phase A).

같은 단계(필수 도구 = 단계 Agent에 연결된 "재무 지표 계산기")를 기존 엔진과 LangGraph 엔진의 **실제 진입점**으로 돌리고,
가짜 Crew가 그 도구를 한 번 성공적으로 부른다(실제 도구 계층이 하듯 `tool_audit.record`). 두 엔진 모두 그 호출이 이 실행·
단계·시도에 묶여 기록되고 `required_tools` 판정이 통과해야 한다. 결재 뒤 재개 경로(구성원이 실제로 쓰는 길)도 본다."""

from __future__ import annotations

import json
from unittest.mock import patch

from hair_platform import execution_graph, tool_audit
from hair_platform import pipeline_runtime as pr

TOOL = "재무 지표 계산기"


def _fake_run_crew(conn, agent_ids, task_descriptions, actor_id, **kwargs):
    tool_audit.record(TOOL, TOOL, {"x": 1}, "ok", 5, ok=True)  # 도구 계층이 남기는 기록과 같다
    return {"final_output": "분석 결과", "agents": [{"agent_id": a, "role_name": "r", "output": "o"} for a in agent_ids],
            "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}


def _setup(conn, approval_first: bool = False):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tool_id = conn.execute("SELECT id FROM tool_pool WHERE name = ?", (TOOL,)).fetchone()[0]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('패리티분석가', '[]', 'active')").lastrowid
    conn.execute("INSERT INTO agent_tool_links (agent_id, tool_pool_id) VALUES (?, ?)", (agent, tool_id))
    tid = pr.create_pipeline_template(conn, admin, "엔진 패리티")
    if approval_first:  # 1단계는 사람 승인 — 2단계는 결재 뒤 재개로 실행된다
        pr.add_stage(conn, admin, tid, "계획", "single", [("패리티분석가", "")], requires_human_approval=True)
    sid = pr.add_stage(conn, admin, tid, "분석", "single", [("패리티분석가", "")], min_gate_pass_ratio=0.5)
    conn.execute("UPDATE pipeline_stages SET required_tools = ? WHERE id = ?", (json.dumps([TOOL], ensure_ascii=False), sid))
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    conn.commit()
    return admin, tid, sid, task


def _required_gate(conn, run_id, sid):
    row = conn.execute("SELECT gate_scores FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
                       (run_id, sid)).fetchone()
    return json.loads(row["gate_scores"])["required_tools"]


def _tool_rows(conn, run_id):
    return [tuple(r) for r in conn.execute(
        "SELECT pipeline_run_id, stage_id, stage_attempt FROM tool_calls WHERE tool_label = ? AND pipeline_run_id IS ? "
        "OR (tool_label = ? AND pipeline_run_id IS NULL)", (TOOL, run_id, TOOL))]


def test_legacy_engine_records_tool_against_run_and_passes(client_and_conn):
    _, conn = client_and_conn
    admin, tid, sid, task = _setup(conn)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_run_crew):
        pr.run_pipeline_stage_job(conn, run_id, admin)
    assert _tool_rows(conn, run_id) == [(run_id, sid, 1)]
    assert _required_gate(conn, run_id, sid)["passed"] is True


def test_graph_engine_records_tool_against_run_and_passes(client_and_conn):
    _, conn = client_and_conn
    admin, tid, sid, task = _setup(conn)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_run_crew):
        execution_graph.run_pipeline_graph_job(conn, run_id, admin)  # 워크스페이스 실행이 쓰는 진입점(job "pipeline.graph")
    assert _tool_rows(conn, run_id) == [(run_id, sid, 1)]
    assert _required_gate(conn, run_id, sid)["passed"] is True


def test_graph_engine_after_approval_resume_keeps_run_context(client_and_conn):
    from hair_platform import conversation_jobs

    _, conn = client_and_conn
    admin, tid, sid, task = _setup(conn, approval_first=True)
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_run_crew):
        execution_graph.run_pipeline_graph_job(conn, run_id, admin)
        assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
        conversation_jobs.resume_pipeline_graph_from_approval_and_notify(conn, run_id, {"decision": "approve", "reason": None})
    rows = [r for r in _tool_rows(conn, run_id) if r[1] == sid or r[0] is None]
    assert rows == [(run_id, sid, 1)]  # 결재 뒤 단계의 도구 호출도 이 실행에 묶인다
    assert _required_gate(conn, run_id, sid)["passed"] is True


def test_graph_engine_external_data_taints_later_stages(client_and_conn):
    """외부 데이터 표시가 단계를 넘어 이어진다(그래프 엔진) — 1단계에서 메일을 읽으면 2단계는 오염된 실행으로 보고 쓰기 도구를
    막는다. (실행 맥락 버그가 있던 때에도 이 판단은 작업 행 맥락으로 이어졌다 — 회귀 방지용 확인.)"""
    _, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('오염분석가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "오염 전파")
    pr.add_stage(conn, admin, tid, "메일 읽기", "single", [("오염분석가", "")])
    pr.add_stage(conn, admin, tid, "답장 쓰기", "single", [("오염분석가", "")])
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, 'x')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, 'r')", (b,)).lastrowid
    conn.commit()
    seen = []

    def crew(conn_, agent_ids, task_descriptions, actor_id, **kwargs):
        seen.append(tool_audit.is_tainted())
        if len(seen) == 1:
            tool_audit.record("메일수신함조회", "메일수신함조회", {}, "고객 메일 본문", 5, ok=True, external=True)
        return {"final_output": "결과", "agents": [{"agent_id": a, "role_name": "r", "output": "o"} for a in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}

    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=crew):
        execution_graph.run_pipeline_graph_job(conn, run_id, admin)
    assert seen[0] is False and seen[1] is True
