"""팀·크루 실행 = 직접 호출 엔진(2026-12-02, 아키텍처 개선 #14 E2 — `team_runtime`).

예전엔 팀 멘션·즉석 크루·할 일의 팀 실행이 CrewAI로 돌았고, 실측에서 팀 멘션이 28분이 지나도 끝나지 않았다. 이제 모든
다인원 실행이 파이프라인 단계와 같은 엔진(`agent_runtime.execute_agent` + 순차 릴레이 / 계획 분담)을 쓴다."""

from __future__ import annotations

import pathlib

import pytest

from hair_platform import team_runtime
from tests.unit.team_engine_fake import fake_engine


def _agent(conn, role, status="active"):
    cur = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES (?, '[]', ?)", (role, status))
    conn.commit()
    return cur.lastrowid


def _admin(conn):
    return conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()["id"]


def test_sequential_relay_hands_previous_output_to_next(client_and_conn):
    _c, conn = client_and_conn
    a, b = _agent(conn, "기획자"), _agent(conn, "검토자")
    done = []
    with fake_engine(["기획안", "검토본"]) as calls:
        result = team_runtime.run(conn, [a, b], ["기획하라", "검토하라"], _admin(conn), on_task_complete=done.append)
    assert [x["output"] for x in result["agents"]] == ["기획안", "검토본"]
    assert result["final_output"] == "검토본" and result["process"] == "sequential"
    assert "기획안" in calls.prompts_for(b)[0] and "검토하라" in calls.prompts_for(b)[0]  # 앞사람 결과를 이어받는다
    assert "기획안" not in calls.prompts_for(a)[0]
    assert [d["agent_role"] for d in done] == ["기획자", "검토자"]  # 참여자마다 바로 진행 기록
    assert set(result) >= {"gate_scores", "tcr", "delegations", "tool_evidence", "token_usage", "resolved_provider"}
    assert result["memory"] is None


def test_sequential_relay_keeps_the_last_participants_retrieved_context(client_and_conn):
    """최종본의 근거는 그 최종본을 쓴 참여자의 조회 결과다(KNW-02, 2026-12-20) — 예전엔 조용히 버려졌다."""
    _c, conn = client_and_conn
    a, b = _agent(conn, "기획자"), _agent(conn, "검토자")
    with fake_engine(["기획안", "검토본"], retrieved=["### [청크#1] 가", "### [청크#2] 나"]) as calls:
        result = team_runtime.run(conn, [a, b], ["기획하라", "검토하라"], _admin(conn))
    assert [x.get("retrieved_context") for x in result["agents"]] == ["### [청크#1] 가", "### [청크#2] 나"]
    assert calls  # 호출 자체는 그대로 일어났다


def test_parallel_group_does_not_see_each_other(client_and_conn):
    _c, conn = client_and_conn
    a, b, c = _agent(conn, "자료조사"), _agent(conn, "시장분석"), _agent(conn, "정리")
    with fake_engine(["조사", "분석", "정리본"]) as calls:
        team_runtime.run(conn, [a, b, c], ["1", "2", "3"], _admin(conn), parallel_agent_ids=[a, b])
    assert "조사" not in calls.prompts_for(b)[0]  # 같은 차례 — 서로의 결과는 안 받는다
    assert "조사" in calls.prompts_for(c)[0] and "분석" in calls.prompts_for(c)[0]  # 다음 차례는 둘 다 받는다


def test_hierarchical_returns_one_merged_result_and_records_subtasks(client_and_conn):
    _c, conn = client_and_conn
    lead, worker = _agent(conn, "리드"), _agent(conn, "작성자")
    plan = '[{"role": "작성자", "task": "본문 작성"}]'
    with fake_engine([plan, "본문", "병합본"]) as calls:
        result = team_runtime.run(conn, [lead, worker], ["보고서", "보고서"], _admin(conn),
                                  process="hierarchical", manager_agent_id=lead)
    assert [a["agent_id"] for a in result["agents"]] == [lead]  # 결과물은 병합본 하나
    assert result["final_output"] == "병합본"
    assert result["delegations"][0]["to"] == "작성자" and result["delegations"][0]["output"] == "본문"
    assert "본문 작성" in calls.prompts_for(worker)[0]


def test_hierarchical_keeps_the_merge_calls_retrieved_context(client_and_conn):
    """계획 분담은 병합본이 단계 산출물이라, 그 병합 호출의 조회 결과가 근거다(KNW-02, 2026-12-20)."""
    _c, conn = client_and_conn
    lead, worker = _agent(conn, "리드"), _agent(conn, "작성자")
    plan = '[{"role": "작성자", "task": "본문 작성"}]'
    with fake_engine([plan, "본문", "병합본"], retrieved=[None, None, "### [청크#3] 다"]) as calls:
        result = team_runtime.run(conn, [lead, worker], ["보고서", "보고서"], _admin(conn),
                                  process="hierarchical", manager_agent_id=lead)
    assert result["agents"][0]["retrieved_context"] == "### [청크#3] 다"
    assert calls


def test_self_review_keeps_draft_in_history_only(client_and_conn):
    _c, conn = client_and_conn
    a = _agent(conn, "작성자")
    with fake_engine(["초안", "최종본"]) as calls:
        result = team_runtime.run(conn, [a], ["써라"], _admin(conn), self_review=True)
    assert [(x["stage"], x["output"]) for x in result["agents"]] == [("draft", "초안"), ("final", "최종본")]
    assert result["final_output"] == "최종본" and "초안" in calls[1]["prompt"]


def test_input_checks(client_and_conn):
    _c, conn = client_and_conn
    a = _agent(conn, "작성자")
    idle = _agent(conn, "대기", status="pending")
    with pytest.raises(ValueError):
        team_runtime.run(conn, [a], ["1", "2"], _admin(conn))
    with pytest.raises(ValueError):
        team_runtime.run(conn, [a], ["1"], _admin(conn), process="parallel_delegated")
    with pytest.raises(PermissionError):
        team_runtime.run(conn, [idle], ["1"], _admin(conn))


def test_crewai_is_gone_from_the_engine():
    """CrewAI 실행기가 없어졌다(2026-12-02, #14 E3) — 팀·크루·파이프라인 단계 모두 이 엔진."""
    src = pathlib.Path(team_runtime.__file__).parent
    assert not (src / "crew_runtime.py").exists()
    offenders = [f.name for f in src.glob("*.py")
                 if any(x in f.read_text() for x in ("import crewai", "from crewai", "import litellm", "from litellm"))]
    assert offenders == []


def test_rewrites_once_on_repetition_or_work_notes_or_cut_html(client_and_conn):
    """결과물 품질 바닥선(2026-12-02, #14 후속) — 예전 CrewAI 출력 검사가 하던 재작성. 이유를 알려 한 번만 다시 시킨다."""
    _c, conn = client_and_conn
    a = _agent(conn, "작성자")
    looping = "\n".join(["같은 문장을 계속 되풀이하는 긴 줄입니다 — 끝나지 않는다"] * 25)
    cut = "<main>\n<section><h1>표지</h1></section>\n<section><h2>본문"
    for bad, word in ((looping, "되풀이"), (cut, "잘렸습니다")):
        with fake_engine([bad, "완성본"]) as calls:
            result = team_runtime.run(conn, [a], ["써라"], _admin(conn))
        assert result["final_output"] == "완성본" and len(calls) == 2
        assert word in calls[1]["prompt"]
    with fake_engine(["좋은 결과물입니다."]) as calls:  # 문제없으면 한 번만
        team_runtime.run(conn, [a], ["써라"], _admin(conn))
    assert len(calls) == 1
    with fake_engine([cut, ""]) as calls:  # 다시 쓴 게 비면 첫 결과를 남긴다
        result = team_runtime.run(conn, [a], ["써라"], _admin(conn))
    assert result["final_output"] == cut


def test_retry_reason_matches_model_output_checks():
    assert team_runtime.retry_reason("") == "empty"
    assert team_runtime.retry_reason("<html><body>끝") == "truncated"
    assert team_runtime.retry_reason("정상적인 한 문단 결과") is None


def test_team_runs_feed_collaboration_gate_f():
    """Gate F(협업) 신호(2026-12-02, #14 후속) — 예전 CrewAI 결과에서 SDK가 뽑던 참여자별 주고받음을 직접 넘긴다.
    2명 이상이면 F를 재고, 1명이면 "측정 안 됨"."""
    from hair_platform import agent_evaluation

    two = [{"role_name": "기획", "output": "기획안"}, {"role_name": "검토", "output": "검토본"}]
    inter = team_runtime.relay_interactions(two)
    assert [(i["from_agent"], i["to_agent"], i["type"]) for i in inter] == [("기획", "검토", "handoff"),
                                                                          ("검토", "final", "task_completion")]
    multi = agent_evaluation.run_and_score("팀", lambda: "검토본", long_running=True, interactions_fn=lambda: inter)
    assert multi["gate_scores"]["F"].get("not_measured") is not True
    single = agent_evaluation.run_and_score("한 명", lambda: "결과", long_running=True,
                                            interactions_fn=lambda: team_runtime.relay_interactions(two[:1]))
    assert single["gate_scores"]["F"]["not_measured"] is True


def test_result_reports_the_local_model_when_local_only_data_forced_it(client_and_conn, monkeypatch):
    """로컬 전용 자료를 쓴 실행은 호출마다 로컬 모델로 바뀐다 — 결과의 "사용 모델"도 그 모델이어야 한다(2026-12-02)."""
    from hair_platform import data_policy

    _c, conn = client_and_conn
    a = _agent(conn, "작성자")
    monkeypatch.setattr(data_policy, "is_marked", lambda ctx=None: True)
    monkeypatch.setattr(data_policy, "local_model", lambda: ("ollama", "local-m"))
    with fake_engine(["결과"]):
        result = team_runtime.run(conn, [a], ["써라"], _admin(conn), provider="openai", model="gpt-x")
    assert (result["resolved_provider"], result["resolved_model"]) == ("ollama", "local-m")
    assert result["policy_note"] and "로컬" in result["policy_note"]


def test_sandbox_crew_run_has_its_own_run_identity(client_and_conn):
    """즉석 테스트 Crew(`/api/crew/run`)도 실행 식별이 있어야 로컬 전용 자료 표시가 그 실행에 묶인다(2026-12-02)."""
    from unittest.mock import patch

    from hair_platform import progress

    client, conn = client_and_conn
    a = _agent(conn, "작성자")
    seen = {}

    def fake_run(*args, **kwargs):
        seen["job"] = progress.current_job()
        return {"agents": [], "final_output": "", "gate_scores": {}, "tcr": None, "delegations": [], "tool_evidence": "",
                "resolved_provider": None, "resolved_model": None, "token_usage": {}, "memory": None}

    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    with patch("hair_platform.team_runtime.run", side_effect=fake_run):
        r = client.post("/api/crew/run", json={"agent_ids": [a], "task_descriptions": ["써라"]})
    assert r.status_code == 201, r.text
    assert seen["job"] and seen["job"][0] == "crew_sandbox"
    assert progress.current_job() is None  # 실행이 끝나면 풀린다
