"""받아들일 조건(2026-12-09, 평가 개선 H5) — 할 일 조건 + 단계 기대 결과물 또는 이 실행의 1단계 요구사항으로 결과물을 본다
(Agent-Evaluator 1.5 `criteria`). 조건 점검은 참고(확인할 점)로만 — 통과 판정은 바꾸지 않는다."""

from __future__ import annotations

from hair_platform import agent_evaluation, evaluation_config, llm_usage, tool_audit
from hair_platform import pipeline_runtime as pr

REQUIREMENTS = "# 요구사항\n\n**SPEC-001**\n시작 버튼을 누르면 게임 화면을 렌더링한다.\n\n**SPEC-002**\n일시정지 버튼을 누르면 PAUSE 오버레이를 표시한다.\n"
DESIGN = "## 설계\nSPEC-001: 시작 화면 렌더링 모듈. 패들·공 모듈은 루프에서 상태를 갱신한다.\n점수 표시는 상단에 둔다."


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


def _run(conn, criteria=None):
    admin = _uid(conn, "admin1")
    tpl = pr.create_pipeline_template(conn, admin, "개발")
    s1 = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                      "min_gate_pass_ratio, max_retry) VALUES (?, 1, '요구분석', 'single', '요구사항', '[]', 0, 1)",
                      (tpl,)).lastrowid
    s2 = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, seq_order, name, mode, instructions, gate_ids, "
                      "min_gate_pass_ratio, max_retry) VALUES (?, 2, '설계', 'single', '설계하세요', '[]', 0, 1)",
                      (tpl,)).lastrowid
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '벽돌깨기 게임 개발')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, acceptance_criteria) VALUES (?, '개발', ?)",
                        (bid, criteria)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
                       "VALUES (?, ?, ?, 'running', 2)", (tpl, task, admin)).lastrowid
    conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output) "
                 "VALUES (?, ?, 1, 'passed', ?)", (run, s1, REQUIREMENTS))
    conn.commit()
    evaluation_config.configure(conn)
    return run, s1, s2, task, bid


def test_later_stages_use_the_run_requirements(client_and_conn):
    _client, conn = client_and_conn
    run, s1, s2, _task, _bid = _run(conn)
    assert evaluation_config.stage_subject(run, s2)["criteria"] == [
        "SPEC-001 시작 버튼을 누르면 게임 화면을 렌더링한다.", "SPEC-002 일시정지 버튼을 누르면 PAUSE 오버레이를 표시한다."]
    assert evaluation_config.stage_subject(run, s1)["criteria"] == []  # 요구사항 단계 자신에는 쓰지 않는다


def test_task_criteria_come_first(client_and_conn):
    _client, conn = client_and_conn
    run, _s1, s2, _task, _bid = _run(conn, criteria="- 점수 표시는 상단\n\n- 최고 점수 저장")
    crit = evaluation_config.stage_subject(run, s2)["criteria"]
    assert crit[:2] == ["점수 표시는 상단", "최고 점수 저장"] and crit[2].startswith("SPEC-001")


def test_stage_evaluation_reports_unaddressed_requirements_as_advisory(client_and_conn):
    _client, conn = client_and_conn
    run, _s1, s2, _task, _bid = _run(conn)
    with llm_usage.scope(pipeline_run_id=run), tool_audit.stage(s2, 1):
        res = agent_evaluation.run_and_score("설계자", lambda: DESIGN, long_running=True, llm_judge=False)
    check = res["gate_scores"]["acceptance_criteria"]
    assert check["advisory"] is True and check["met"] == 1 and check["not_met"] == 1
    assert res["meta"]["record"]["criteria_result"]["not_met"] == 1


def test_criteria_api_follows_note_permissions(client_and_conn):
    client, conn = client_and_conn
    _run_id, _s1, _s2, task, _bid = _run(conn)
    _login(client, "admin1", "adminpass")
    r = client.patch(f"/api/tasks/{task}/acceptance-criteria", json={"criteria": "위험 조항 표\n출처 표기"})
    assert r.status_code == 200 and r.json()["acceptance_criteria"] == "위험 조항 표\n출처 표기"
    _login(client, "viewer1", "viewerpass")
    assert client.patch(f"/api/tasks/{task}/acceptance-criteria", json={"criteria": "x"}).status_code == 403
    _login(client, "admin1", "adminpass")
    assert client.patch("/api/tasks/99999/acceptance-criteria", json={"criteria": "x"}).status_code == 404
    assert client.patch(f"/api/tasks/{task}/acceptance-criteria", json={"criteria": "x" * 4001}).status_code == 422
