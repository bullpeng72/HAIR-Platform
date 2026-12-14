"""업무 실행 API(`routes_execution.py`)의 예외 → HTTP 상태코드 매핑 분기 — 기술 부채 우선순위 분석(2026-12-14)에서
실측 커버리지로 확인한, 여러 엔드포인트에 흩어져 한 번도 실행된 적 없던 에러 경로들(복잡도 스캔이 아니라 404/403/400/409
매핑이 실제로 문서화된 대로 동작하는지 — 각 분기는 사용자에게 보이는 에러 메시지이기도 하다)."""

from __future__ import annotations

from hair_platform import pipeline_runtime as pr


def _login(client, username, password):
    r = client.post("/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _make_task(client, role_name="테스트 업무"):
    resp = client.post("/api/briefs", json={"raw_text": role_name})
    brief_id = resp.json()["id"]
    resp = client.post(f"/api/briefs/{brief_id}/tasks", json={"tasks": [{"role_name": role_name, "required_skills": []}]})
    return resp.json()["tasks"][0]["id"]


def _make_team(client, team_name="팀"):
    resp = client.post("/api/teams", json={"name": team_name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _human_step(conn, assignee):
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "에러 경로 프로세스")
    hs = pr.add_stage(conn, admin, tid, "현장 확인", "human", [])
    pr.update_stage(conn, admin, hs, human_assignee_user_id=assignee)
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '에러 경로 테스트')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '확인')", (b,)).lastrowid
    conn.commit()
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    from hair_platform import execution_graph

    execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    step_id = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    return step_id, run_id, task


# ------------------------------------------------------------------ execute-agent


def test_execute_agent_rejects_member_choosing_provider(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    _login(client, "member1", "memberpass")
    r = client.post(f"/api/tasks/{task_id}/execute-agent", data={"provider": "anthropic"})
    assert r.status_code == 400


def test_execute_agent_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    r = client.post("/api/tasks/999999/execute-agent", data={})
    assert r.status_code == 404


# ------------------------------------------------------------------ execute-team-crew


def test_execute_team_crew_forbidden_for_non_participant_member(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    _login(client, "member1", "memberpass")
    r = client.post(f"/api/tasks/{task_id}/execute-team-crew", json={"team_id": 999999})
    assert r.status_code == 403


def test_execute_team_crew_team_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    r = client.post(f"/api/tasks/{task_id}/execute-team-crew", json={"team_id": 999999})
    assert r.status_code == 400
    assert r.json()["detail"] == "팀을 찾을 수 없습니다"


def test_execute_team_crew_team_not_confirmed_for_task(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    team_id = _make_team(client)
    r = client.post(f"/api/tasks/{task_id}/execute-team-crew", json={"team_id": team_id})
    assert r.status_code == 400
    assert r.json()["detail"] == "이 할 일에 확정 배정된 팀이 아닙니다"


def test_execute_team_crew_already_running(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    conn.execute("INSERT INTO agent_execution_jobs (task_id, requested_by, status) VALUES (?, ?, 'running')",
                 (task_id, _uid(conn, "manager1")))
    conn.commit()
    r = client.post(f"/api/tasks/{task_id}/execute-team-crew", json={"team_id": 999999})
    assert r.status_code == 409
    assert "이미 실행 중" in r.json()["detail"]


def test_execute_adhoc_crew_already_running(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    conn.execute("INSERT INTO agent_execution_jobs (task_id, requested_by, status) VALUES (?, ?, 'running')",
                 (task_id, _uid(conn, "manager1")))
    conn.commit()
    r = client.post(f"/api/tasks/{task_id}/execute-adhoc-crew", json={"agent_ids": [], "task_descriptions": []})
    assert r.status_code == 409
    assert "이미 실행 중" in r.json()["detail"]


# ------------------------------------------------------------------ execute-adhoc-crew


def test_execute_adhoc_crew_forbidden_for_non_participant_member(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    _login(client, "member1", "memberpass")
    r = client.post(f"/api/tasks/{task_id}/execute-adhoc-crew", json={"agent_ids": [], "task_descriptions": []})
    assert r.status_code == 403


def test_execute_adhoc_crew_no_agents_selected(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    r = client.post(f"/api/tasks/{task_id}/execute-adhoc-crew", json={"agent_ids": [], "task_descriptions": []})
    assert r.status_code == 400
    assert r.json()["detail"] == "참여할 에이전트를 1명 이상 선택하세요"


def test_execute_adhoc_crew_some_agents_not_active(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    inactive = conn.execute(
        "INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('쉬는 중', '[]', 'inactive')"
    ).lastrowid
    conn.commit()
    r = client.post(f"/api/tasks/{task_id}/execute-adhoc-crew",
                     json={"agent_ids": [inactive], "task_descriptions": ["아무 일"]})
    assert r.status_code == 400
    assert r.json()["detail"] == "선택한 에이전트 중 온보딩(active) 상태가 아닌 에이전트가 있습니다"


# ------------------------------------------------------------------ 읽기 전용 404


def test_suggested_agents_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.get("/api/tasks/999999/suggested-agents").status_code == 404


def test_list_task_pipeline_runs_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.get("/api/tasks/999999/pipeline-runs").status_code == 404


def test_list_task_crew_runs_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.get("/api/tasks/999999/crew-runs").status_code == 404


def test_list_task_agent_execution_jobs_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.get("/api/tasks/999999/agent-execution-jobs").status_code == 404


def test_pipeline_run_tool_calls_and_trace_run_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.get("/api/pipeline-runs/999999/tool-calls").status_code == 404
    assert client.get("/api/pipeline-runs/999999/trace").status_code == 404


def _running_pipeline_run(client, conn, task_id):
    admin = _uid(conn, "admin1")
    tid = pr.create_pipeline_template(conn, admin, "취소 테스트")
    pr.add_stage(conn, admin, tid, "단계 1", "single", [("상담원", "")])
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('상담원', '[]', 'active')")
    conn.commit()
    return pr.start_pipeline_run(conn, admin, tid, task_id)


def test_pipeline_run_tool_calls_and_trace_succeed_for_participant(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    run_id = _running_pipeline_run(client, conn, task_id)
    assert client.get(f"/api/pipeline-runs/{run_id}/tool-calls").status_code == 200
    assert client.get(f"/api/pipeline-runs/{run_id}/trace").status_code == 200


def test_pipeline_run_tool_calls_forbidden_for_unrelated_member(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    run_id = _running_pipeline_run(client, conn, task_id)
    _login(client, "member1", "memberpass")
    assert client.get(f"/api/pipeline-runs/{run_id}/tool-calls").status_code == 403
    assert client.get(f"/api/pipeline-runs/{run_id}/trace").status_code == 403


# ------------------------------------------------------------------ execute-pipeline


def test_execute_pipeline_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    r = client.post("/api/tasks/999999/execute-pipeline", json={"pipeline_template_id": 1})
    assert r.status_code == 404


def test_execute_pipeline_template_not_found(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    r = client.post(f"/api/tasks/{task_id}/execute-pipeline", json={"pipeline_template_id": 999999})
    assert r.status_code == 400
    assert r.json()["detail"] == "파이프라인 템플릿을 찾을 수 없습니다"


# ------------------------------------------------------------------ 파이프라인 실행 취소


def test_cancel_pipeline_run_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.post("/api/pipeline-runs/999999/cancel").status_code == 404


def test_cancel_pipeline_run_forbidden_for_unrelated_member(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    run_id = _running_pipeline_run(client, conn, task_id)
    _login(client, "member1", "memberpass")
    assert client.post(f"/api/pipeline-runs/{run_id}/cancel").status_code == 403


def test_cancel_pipeline_run_already_finished(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    run_id = _running_pipeline_run(client, conn, task_id)
    conn.execute("UPDATE pipeline_runs SET status = 'completed' WHERE id = ?", (run_id,))
    conn.commit()
    r = client.post(f"/api/pipeline-runs/{run_id}/cancel")
    assert r.status_code == 409
    assert r.json()["detail"] == "이미 끝난 실행입니다"


def test_cancel_pipeline_run_succeeds_while_running(client_and_conn):
    client, conn = client_and_conn
    _login(client, "manager1", "managerpass")
    task_id = _make_task(client)
    run_id = _running_pipeline_run(client, conn, task_id)
    assert client.post(f"/api/pipeline-runs/{run_id}/cancel").status_code == 200
    assert conn.execute("SELECT cancel_requested FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == 1


# ------------------------------------------------------------------ 사람 작업 단계


def test_get_human_step_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.get("/api/human-steps/999999").status_code == 404


def test_get_human_step_forbidden_for_unrelated_viewer(client_and_conn):
    client, conn = client_and_conn
    step_id, _run_id, _task_id = _human_step(conn, _uid(conn, "member1"))
    _login(client, "viewer1", "viewerpass")
    assert client.get(f"/api/human-steps/{step_id}").status_code == 403


def test_run_feedback_run_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/pipeline-runs/999999/feedback", json={"verdict": "as_is"})
    assert r.status_code == 404


def test_reassign_human_step_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/human-steps/999999/reassign", json={"user_id": 1})
    assert r.status_code == 404


def test_reassign_human_step_invalid_user_id_type(client_and_conn):
    client, conn = client_and_conn
    step_id, _run_id, _task_id = _human_step(conn, _uid(conn, "member1"))
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/human-steps/{step_id}/reassign", json={"user_id": "not-an-int"})
    assert r.status_code == 400
    assert r.json()["detail"] == "user_id가 필요합니다"


def test_upload_human_step_file_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/human-steps/999999/files", files={"file": ("a.txt", b"hi", "text/plain")})
    assert r.status_code == 404


def test_delete_human_step_file_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.delete("/api/human-step-files/999999").status_code == 404


def test_complete_human_step_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/human-steps/999999/complete", json={"output": "다 함"})
    assert r.status_code == 404


def test_complete_human_step_values_must_be_dict(client_and_conn):
    client, conn = client_and_conn
    step_id, _run_id, _task_id = _human_step(conn, _uid(conn, "member1"))
    _login(client, "member1", "memberpass")
    r = client.post(f"/api/human-steps/{step_id}/complete", json={"output": "결과", "values": "그냥 문자열"})
    assert r.status_code == 400
    assert r.json()["detail"] == "values는 {칸: 값} 형태입니다"


# ------------------------------------------------------------------ 작업 목록·중단(/api/work)


def test_cancel_work_job_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.post("/api/work/jobs/999999/cancel").status_code == 404


def test_cancel_work_job_already_finished(client_and_conn):
    client, conn = client_and_conn
    job_id = conn.execute(
        "INSERT INTO background_jobs (kind, status, requested_by) VALUES ('agent.test_run', 'done', ?)",
        (_uid(conn, "admin1"),),
    ).lastrowid
    conn.commit()
    _login(client, "admin1", "adminpass")
    r = client.post(f"/api/work/jobs/{job_id}/cancel")
    assert r.status_code == 409
    assert r.json()["detail"] == "이미 끝난 작업입니다"


def test_cancel_work_call_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.post("/api/work/calls/999999/cancel").status_code == 404


def test_cancel_work_call_forbidden_for_other_users_call(client_and_conn, monkeypatch):
    """다른 사람이 시작한, 아직 작업(job)에 묶이지 않은 모델 호출은 본인·admin·manager만 멈출 수 있다."""
    import threading

    client, conn = client_and_conn
    from hair_platform import llm_gate, work

    monkeypatch.setitem(llm_gate._LIMITS, ("ollama", "m-error-paths"), 1)
    started, release = threading.Event(), threading.Event()

    def run():
        with work.context("남의 모델 호출", user_id=_uid(conn, "manager1"), kind="request"), \
             llm_gate.slot("ollama", "m-error-paths"):
            started.set()
            release.wait(5)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    try:
        assert started.wait(5)
        call_id = next(c["id"] for c in work.calls() if c["label"] == "남의 모델 호출")
        _login(client, "member1", "memberpass")
        assert client.post(f"/api/work/calls/{call_id}/cancel").status_code == 403
    finally:
        release.set()
        t.join(5)


# ------------------------------------------------------------------ 실행 권한·재시도


def test_execution_permission_task_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    assert client.get("/api/tasks/999999/execution-permission").status_code == 404


def test_retry_job_item_not_found(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "admin1", "adminpass")
    r = client.post("/api/jobs/999999/items/999999/retry", params={"use_llm": True})
    assert r.status_code == 400
