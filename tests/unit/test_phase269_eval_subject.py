"""평가 1단계(2026-12-09) — 실제 요청으로 채점, 같은 단계 이력으로 응답 시간, 판정 근거 저장, 평가 도구 버전 경고.

운영 파이프라인 #21: 단계 결과물이 역할 이름과 견줘 채점돼 좋은 설계 문서가 A 0·C 0("요청과 무관")이었고, D는 고정 10분
기준이라 5건 중 4건이 0점, 왜 그런 점수인지는 남지 않았다(Agent-Evaluator 1.5 `with_subject`·`with_latency_baseline`·
`evaluation_record`).
"""

from __future__ import annotations

import json

from hair_platform import agent_evaluation, evaluation_config, llm_usage, system_status, tool_audit
from hair_platform import pipeline_runtime as pr

DESIGN = "\n".join(
    f"{i}. 모듈 {i}: 벽돌 깨기 게임의 {w} 처리를 맡는다. 입력을 받아 상태를 갱신하고 렌더링에 넘긴다."
    for i, w in enumerate(["패들", "공", "벽돌", "충돌", "점수", "사운드", "레벨", "입력"], 1)
)


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _stage_run(conn, *, expected_output="모듈 목록\n데이터 흐름", content_type="markdown"):
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "개발")
    stage = conn.execute(
        "INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
        "min_gate_pass_ratio, max_retry, expected_output, output_content_type) "
        "VALUES (?, 1, '설계', 'single', '앞 단계 요구사항으로 설계하세요', '[\"A\"]', 0.0, 1, ?, ?)",
        (tpl, expected_output, content_type)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '벽돌깨기 게임 개발')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, notes) VALUES (?, '개발 파이프라인', '브라우저용')",
                        (bid,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'running', 1)", (tpl, task, admin)).lastrowid
    conn.commit()
    return run, stage, tpl, task


def _score(conn, run, stage, **kw):
    evaluation_config.configure(conn)
    with llm_usage.scope(pipeline_run_id=run), tool_audit.stage(stage, 1):
        return agent_evaluation.run_and_score("설계자 AA", lambda: DESIGN, long_running=True, llm_judge=False, **kw)


def test_stage_subject_is_the_work_request_and_stage_goal(client_and_conn):
    _client, conn = client_and_conn
    run, stage, _tpl, _task = _stage_run(conn)
    evaluation_config.configure(conn)
    subj = evaluation_config.stage_subject(run, stage)
    assert subj["request"].startswith("벽돌깨기 게임 개발")
    assert "할 일: 개발 파이프라인 — 브라우저용" in subj["request"] and "이번 단계: 설계 — 모듈 목록" in subj["request"]
    assert subj["criteria"] == ["모듈 목록", "데이터 흐름"] and subj["kind"] == "document"


def test_stage_output_is_scored_against_the_request_not_the_role(client_and_conn):
    _client, conn = client_and_conn
    run, stage, _tpl, _task = _stage_run(conn)
    res = _score(conn, run, stage)
    rec = res["meta"]["record"]
    assert rec["request_known"] is True and rec["request"].startswith("벽돌깨기 게임 개발")
    assert rec["criteria"] == ["모듈 목록", "데이터 흐름"]
    # 역할 이름과 견주던 예전 방식보다 높고, "요청과 무관"(C 0) 오판이 없다
    role = agent_evaluation.run_and_score("설계자 AA", lambda: DESIGN, llm_judge=False, request="설계자 AA 역할")
    assert res["gate_scores"]["A"]["score"] > role["gate_scores"]["A"]["score"]
    assert res["gate_scores"]["C"]["score"] == 1.0


def test_no_request_outside_a_pipeline_is_not_guessed():
    res = agent_evaluation.run_and_score("팀 실행(순차 3명)", lambda: DESIGN, llm_judge=False)
    assert res["gate_scores"]["A"].get("not_measured") is True
    assert {"gate": "A", "reason_code": "no_request"} in res["meta"]["record"]["not_measured"]


def test_explicit_request_wins(client_and_conn):
    _client, conn = client_and_conn
    run, stage, _tpl, _task = _stage_run(conn)
    res = _score(conn, run, stage, request="사용자가 입력한 지시")
    assert res["meta"]["record"]["request"] == "사용자가 입력한 지시"


def test_stage_latency_uses_the_same_stage_history(client_and_conn):
    _client, conn = client_and_conn
    run, stage, tpl, task = _stage_run(conn)
    first = _score(conn, run, stage)
    assert first["meta"]["record"]["latency_baseline"] == {"samples": 0, "enough": False}
    admin = _uid(conn, "admin1")
    for secs in (900, 1100, 1300):  # 다른 실행에서 같은 단계가 걸린 시간
        other = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, "
                             "current_stage_seq) VALUES (?, ?, ?, 'completed', 1)", (tpl, task, admin)).lastrowid
        conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, started_at, "
                     "finished_at) VALUES (?, ?, 1, 'passed', datetime('now', ?), datetime('now'))",
                     (other, stage, f"-{secs} seconds"))
    conn.commit()
    assert sorted(round(x) for x in evaluation_config.stage_durations(stage, exclude_run_id=run)) == [900, 1100, 1300]
    res = _score(conn, run, stage)
    assert res["meta"]["record"]["latency_baseline"]["median_s"] == 1100.0


def test_record_is_stored_with_the_evaluation(client_and_conn):
    _client, conn = client_and_conn
    run, stage, _tpl, task = _stage_run(conn)
    res = _score(conn, run, stage)
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content) VALUES (?, 'agent', 1, ?)",
                       (task, DESIGN)).lastrowid
    agent_evaluation.record_evaluation(conn, did, res["gate_scores"], res["tcr"], res["meta"])
    conn.commit()
    stored = json.loads(conn.execute("SELECT record FROM agent_evaluations WHERE deliverable_id = ?",
                                     (did,)).fetchone()[0])
    assert stored["request"].startswith("벽돌깨기") and stored["sdk_version"]


def test_schema_has_the_record_column(client_and_conn):
    _client, conn = client_and_conn
    assert "record" in {r[1] for r in conn.execute("PRAGMA table_info(agent_evaluations)")}


def test_evaluator_version_mismatch_warns(monkeypatch):
    import importlib.metadata

    import agent_evaluator

    loaded = agent_evaluator.__version__
    monkeypatch.setattr(importlib.metadata, "version", lambda name: loaded)
    assert system_status.evaluator_version_item()["status"] == "ok"
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "99.0.0")
    item = system_status.evaluator_version_item()
    assert item["status"] == "warn" and "재시작" in item["detail"] and "99.0.0" in item["detail"]
