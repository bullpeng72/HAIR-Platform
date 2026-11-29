"""두 실행 엔진의 전체 실행 비교(2026-11-29, LangGraph 기본 엔진 전환 판단 근거).

같은 3단계 파이프라인을 사용자가 쓰는 길 그대로 — 실행 API(`/api/tasks/{id}/execute-pipeline`)로 시작하고 결재 API로 승인 — 두
엔진에서 돌린 뒤, 남은 기록을 단계·시도 단위로 비교한다.

- 1단계 "조사": 필수 도구(재무 지표 계산기). 1차 시도는 Gate 미달 → 다시 시도, 2차 시도에서 도구를 부르고 통과.
- 2단계 "검토": 사람 승인 단계 → 결재 대기 → manager가 승인 → 이어서.
- 3단계 "정리": 통과 → 실행 완료.
비교: 단계·시도·상태·Gate 항목, 실행 상태, 도구 기록(단계·시도), 모델 사용 기록(단계·시도·시간), 결재 건, 결과물.
"""

from __future__ import annotations

import datetime as dt
import json
from unittest.mock import patch

import pytest

from hair_platform import llm_usage, tool_audit
from hair_platform import pipeline_runtime as pr

TOOL = "재무 지표 계산기"


def _setup(conn):
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tool_id = conn.execute("SELECT id FROM tool_pool WHERE name = ?", (TOOL,)).fetchone()[0]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('비교분석가', '[]', 'active')").lastrowid
    conn.execute("INSERT INTO agent_tool_links (agent_id, tool_pool_id) VALUES (?, ?)", (agent, tool_id))
    tid = pr.create_pipeline_template(conn, admin, "엔진 전체 비교")
    s1 = pr.add_stage(conn, admin, tid, "조사", "single", [("비교분석가", "")], min_gate_pass_ratio=0.5, max_retry=2)
    conn.execute("UPDATE pipeline_stages SET required_tools = ? WHERE id = ?", (json.dumps([TOOL], ensure_ascii=False), s1))
    pr.add_stage(conn, admin, tid, "검토", "single", [("비교분석가", "")], requires_human_approval=True)
    pr.add_stage(conn, admin, tid, "정리", "single", [("비교분석가", "")], min_gate_pass_ratio=0.5)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '분기 실적 정리')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '실적 정리')", (b,)).lastrowid
    conn.commit()
    return tid, task


def _fake_crew(conn):
    attempts: dict[str, int] = {}

    def crew(conn_, agent_ids, task_descriptions, actor_id, *args, **kwargs):
        st = tool_audit._STAGE.get() or {}
        name = conn.execute("SELECT name FROM pipeline_stages WHERE id = ?", (st.get("stage_id"),)).fetchone()[0]
        attempts[name] = attempts.get(name, 0) + 1
        start = dt.datetime.now()
        llm_usage._litellm_success({"model": "ollama_chat/m", "litellm_params": {"custom_llm_provider": "ollama_chat"}},
                                   {"usage": {"prompt_tokens": 100, "completion_tokens": 50}}, start,
                                   start + dt.timedelta(milliseconds=700))
        good = not (name == "조사" and attempts[name] == 1)
        if name == "조사" and good:
            tool_audit.record(TOOL, TOOL, {"x": 1}, "영업이익률 12.5%", 5, ok=True)
        gates = {"A": {"score": 0.9 if good else 0.1, "passed": good}}
        return {"final_output": f"{name} 결과", "agents": [{"agent_id": a, "role_name": "비교분석가", "output": "o"} for a in agent_ids],
                "gate_scores": gates, "tcr": 90.0 if good else 10.0, "delegations": []}

    return crew


def _history(conn, run_id):
    stages = [(r["name"], r["attempt"], r["status"], sorted(k for k in json.loads(r["gate_scores"] or "{}") if not k.startswith("_")))
              for r in conn.execute("SELECT ps.name, prs.attempt, prs.status, prs.gate_scores FROM pipeline_run_stages prs "
                                    "JOIN pipeline_stages ps ON ps.id = prs.stage_id WHERE prs.pipeline_run_id = ? "
                                    "ORDER BY ps.seq_order, prs.attempt", (run_id,))]
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM pipeline_stages")}
    tools = [(names.get(r[0]), r[1], r[2]) for r in conn.execute(
        "SELECT stage_id, stage_attempt, ok FROM tool_calls WHERE pipeline_run_id = ? ORDER BY id", (run_id,))]
    usage = [(names.get(r[0]), r[1], r[2]) for r in conn.execute(
        "SELECT stage_id, stage_attempt, duration_ms FROM llm_usage WHERE pipeline_run_id = ? ORDER BY id", (run_id,))]
    run = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0]
    approvals = [r[0] for r in conn.execute(
        "SELECT a.status FROM approvals a JOIN pipeline_run_stages prs ON prs.id = a.subject_id "
        "WHERE a.subject_type = 'pipeline_run_stage' AND prs.pipeline_run_id = ? ORDER BY a.id", (run_id,))]
    deliverables = conn.execute("SELECT COUNT(*) FROM deliverables d JOIN pipeline_run_stages prs ON prs.deliverable_id = d.id "
                                "WHERE prs.pipeline_run_id = ?", (run_id,)).fetchone()[0]
    required = json.loads(conn.execute(
        "SELECT prs.gate_scores FROM pipeline_run_stages prs JOIN pipeline_stages ps ON ps.id = prs.stage_id "
        "WHERE prs.pipeline_run_id = ? AND ps.name = '조사' ORDER BY prs.attempt DESC LIMIT 1", (run_id,)).fetchone()[0])["required_tools"]
    return {"run": run, "stages": stages, "tools": tools, "usage": usage, "approvals": approvals,
            "deliverables": deliverables, "required_tools_passed": required["passed"]}


def _decide_pending(client, conn, run_id, approve: bool):
    approval = conn.execute(
        "SELECT a.id FROM approvals a JOIN pipeline_run_stages prs ON prs.id = a.subject_id WHERE a.subject_type = "
        "'pipeline_run_stage' AND a.status = 'pending' AND prs.pipeline_run_id = ?", (run_id,)).fetchone()[0]
    client.post("/login", json={"username": "manager1", "password": "managerpass"})
    body = {"approve": True, "reason": "확인"} if approve else {"approve": False, "reason": "표로 다시 정리해 주세요"}
    r = client.post(f"/api/approvals/{approval}/decide", json=body)
    assert r.status_code == 200, r.text


def _run_with_rejection(client, conn, use_graph: bool):
    """검토 단계를 한 번 반려 → 같은 단계를 다시 시도 → 승인."""
    tid, task = _setup(conn)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_crew(conn)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        assert client.post(f"/api/tasks/{task}/execute-pipeline",
                           json={"pipeline_template_id": tid, "use_graph_engine": use_graph}).status_code == 202
        run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)).fetchone()[0]
        _decide_pending(client, conn, run_id, approve=False)
        after_reject = _history(conn, run_id)
        _decide_pending(client, conn, run_id, approve=True)
    return after_reject, _history(conn, run_id)


def test_rejection_then_approval_matches_on_both_engines(client_and_conn):
    client, conn = client_and_conn
    legacy = _run_with_rejection(client, conn, False)
    graph = _run_with_rejection(client, conn, True)
    assert legacy == graph, {"legacy": legacy, "graph": graph}
    after_reject, final = legacy
    assert after_reject["run"] == "paused_for_approval"  # 다시 시도한 검토 단계가 다시 결재를 기다린다
    assert [(n, a, st) for n, a, st, _ in final["stages"]][2:] == [("검토", 1, "rejected"), ("검토", 2, "approved"), ("정리", 1, "passed")]
    assert final["run"] == "completed" and final["approvals"] == ["rejected", "approved"]


def _run(client, conn, use_graph: bool):
    tid, task = _setup(conn)
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_fake_crew(conn)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        r = client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": use_graph})
        assert r.status_code == 202, r.text
        run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)).fetchone()[0]
        paused = _history(conn, run_id)
        approval = conn.execute(
            "SELECT a.id FROM approvals a JOIN pipeline_run_stages prs ON prs.id = a.subject_id WHERE a.subject_type = "
            "'pipeline_run_stage' AND a.status = 'pending' AND prs.pipeline_run_id = ?", (run_id,)).fetchone()[0]
        client.post("/login", json={"username": "manager1", "password": "managerpass"})
        r = client.post(f"/api/approvals/{approval}/decide", json={"approve": True, "reason": "확인"})
        assert r.status_code == 200, r.text
    engine = conn.execute("SELECT engine FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0]
    return engine, paused, _history(conn, run_id)


@pytest.fixture
def both(client_and_conn, tmp_path, monkeypatch):
    client, conn = client_and_conn
    return {"legacy": _run(client, conn, False), "graph": _run(client, conn, True)}


def test_both_engines_record_the_same_history(both):
    legacy_engine, legacy_paused, legacy = both["legacy"]
    graph_engine, graph_paused, graph = both["graph"]
    assert (legacy_engine, graph_engine) == ("legacy", "graph")
    # 결재 대기에서 멈춘 모습이 같다
    assert legacy_paused["run"] == graph_paused["run"] == "paused_for_approval"
    # 결재를 기다리는 단계는 두 엔진 모두 '통과'(Gate 통과, 사람 결재 대기) — 예전 그래프 엔진은 'running'으로 남겨
    # 진행 카드에 "진행 중"으로 보였다(이 비교에서 발견, 2026-11-29).
    assert legacy_paused["stages"][-1][:3] == graph_paused["stages"][-1][:3] == ("검토", 1, "passed")
    assert legacy_paused == graph_paused
    # 끝까지 같은 길을 걸었다
    assert legacy == graph, {"legacy": legacy, "graph": graph}


def test_history_is_what_the_pipeline_should_produce(both):
    _, _, h = both["legacy"]
    assert h["run"] == "completed"
    assert [(s[0], s[1], s[2]) for s in h["stages"]] == [
        ("조사", 1, "failed_retrying"), ("조사", 2, "passed"), ("검토", 1, "approved"), ("정리", 1, "passed")]
    assert h["tools"] == [("조사", 2, 1)] and h["required_tools_passed"] is True
    assert h["usage"] == [("조사", 1, 700), ("조사", 2, 700), ("검토", 1, 700), ("정리", 1, 700)]
    assert h["approvals"] == ["approved"]


@pytest.mark.parametrize("use_graph", [False, True])
def test_rejection_reason_reaches_rerun_and_last_attempt_rejection_fails_run(client_and_conn, use_graph):
    """예전 그래프 엔진: 반려 사유가 Gate 요약으로 덮여 다시 쓰는 Agent에게 가지 않았고, 시도 한도를 다 쓴 뒤 반려해도 끝없이 다시 돌았다."""
    client, conn = client_and_conn
    tid, task = _setup(conn)
    review = conn.execute("SELECT id FROM pipeline_stages WHERE pipeline_template_id = ? AND name = '검토'", (tid,)).fetchone()[0]
    conn.execute("UPDATE pipeline_stages SET max_retry = 2 WHERE id = ?", (review,))
    conn.commit()
    prompts: list[str] = []
    inner = _fake_crew(conn)

    def crew(conn_, agent_ids, task_descriptions, actor_id, *args, **kwargs):
        if (tool_audit._STAGE.get() or {}).get("stage_id") == review:
            prompts.append("\n".join(task_descriptions))
        return inner(conn_, agent_ids, task_descriptions, actor_id, *args, **kwargs)

    with patch("hair_platform.crew_runtime.run_crew", side_effect=crew):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": use_graph})
        run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ? ORDER BY id DESC LIMIT 1", (task,)).fetchone()[0]
        _decide_pending(client, conn, run_id, approve=False)  # 1차 반려 → 2차 시도
        _decide_pending(client, conn, run_id, approve=False)  # 2차(마지막) 반려 → 실행 실패
    assert len(prompts) == 2 and "[이전 시도(1차) 사람 반려 사유] 표로 다시 정리해 주세요" in prompts[1]
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "failed"
    reasons = [r[0] for r in conn.execute("SELECT decision_reason FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? "
                                          "ORDER BY attempt", (run_id, review))]
    assert reasons == ["표로 다시 정리해 주세요"] * 2
