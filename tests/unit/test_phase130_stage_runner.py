"""파이프라인 단계 실행기(2026-11-25, P1-7 1단계 — `stage_runner.py`)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import db, stage_runner, execution_graph
from hair_platform import pipeline_runtime as pr
from hair_platform.auth import Role, create_user


@pytest.fixture
def conn():
    c = db.get_connection(":memory:")
    db.init_schema(c)
    return c


@pytest.fixture
def file_conn(tmp_path):
    """파일 DB(`db.ThreadLocalConnection`) — `:memory:`(위 `conn`)와 달리 실제 운영처럼 `with conn:`이 트랜잭션이 아니라
    연결 전체를 닫는 그 차이가 드러난다(2026-12-22, AI 실행 엔진 점검 P0-3 중 발견)."""
    c = db.get_connection(str(tmp_path / "hair.db"))
    db.init_schema(c)
    yield c
    c.close()


def _ids(conn, *roles):
    return [conn.execute("SELECT id FROM agent_pool WHERE role_name = ?", (r,)).fetchone()[0] for r in roles]


def test_stage_runs_on_team_engine_with_same_arguments(conn):
    """단계 실행은 팀·크루와 같은 직접 호출 엔진(`team_runtime.run`, 2026-12-02 #14 E3 — CrewAI·`HAIR_STAGE_RUNTIME` 제거)."""
    stage = {"mode": "sequential_relay", "name": "작성"}
    with patch("hair_platform.team_runtime.run", return_value={"agents": []}) as run:
        stage_runner.run_stage_agents(conn, stage, [1, 2], ["요청", "요청"], 7, provider="ollama", model="m",
                                      expected_outputs=["보고서", "보고서"], self_review=True)
    args, kwargs = run.call_args
    assert args[1:] == ([1, 2], ["요청", "요청"], 7)
    assert kwargs["provider"] == "ollama" and kwargs["expected_outputs"] == ["보고서", "보고서"]
    assert kwargs["self_review"] is True and kwargs["label"] == "작성(순차 2명)"
    assert not hasattr(stage_runner, "runtime_for")


def test_direct_relay_passes_previous_output_expected_format_and_tool_evidence(conn, monkeypatch):
    a, b = _ids(conn, "외부 자료 조사가", "기획서 작성자")
    prompts = []

    def fake_execute(conn_, agent_id, actor_id, prompt, provider=None, model=None, *, retrieval_sink=None, **kw):
        prompts.append((agent_id, prompt))
        if retrieval_sink is not None and agent_id == a:
            retrieval_sink["tool_results"] = ['{"매출": 55}']
        return f"{agent_id}의 결과"

    with patch("hair_platform.agent_runtime.execute_agent", side_effect=fake_execute):
        result = stage_runner.run_stage_agents(
            conn, {"mode": "sequential_relay", "name": "조사·작성"}, [a, b], ["요청 A", "요청 B"], 7,
            expected_outputs=["표 1개 포함", "표 1개 포함"],
        )
    assert [p[0] for p in prompts] == [a, b]
    assert "[기대 산출물 형식] 표 1개 포함" in prompts[0][1]
    assert f"{a}의 결과" in prompts[1][1] and "[앞 참여자 결과" in prompts[1][1]  # 앞사람 결과를 이어받음
    assert [x["agent_id"] for x in result["agents"]] == [a, b]
    assert result["final_output"] == f"{b}의 결과" and result["runtime"] == "direct"
    assert '{"매출": 55}' in result["tool_evidence"]
    assert set(result["gate_scores"]) >= {"A", "G"}
    # 단계 산출물 조립(두 엔진 공통 함수)이 그대로 읽는다 — 순차 릴레이는 참여자 결과를 이어 붙인다
    stage_output, author, _retrieved = pr.assemble_stage_output({"mode": "sequential_relay", "is_primary_deliverable": 0},
                                                                result, b)
    assert f"{a}의 결과" in stage_output and f"{b}의 결과" in stage_output


def test_direct_retries_once_on_empty_output(conn, monkeypatch):
    (a,) = _ids(conn, "기획서 작성자")
    outputs = iter(["", "다시 쓴 결과"])
    calls = []

    def fake_execute(conn_, agent_id, actor_id, prompt, provider=None, model=None, **kw):
        calls.append(prompt)
        return next(outputs)

    with patch("hair_platform.agent_runtime.execute_agent", side_effect=fake_execute):
        result = stage_runner.run_stage_agents(conn, {"mode": "single", "name": "작성"}, [a], ["요청"], 7)
    assert len(calls) == 2 and "[다시 작성]" in calls[1]
    assert result["final_output"] == "다시 쓴 결과"


def test_pipeline_runs_end_to_end_with_direct_runtime(conn, monkeypatch):
    """두 엔진 공통 실행기를 거쳐 기본 엔진 파이프라인이 직접 실행으로 끝까지 돈다(CrewAI를 부르지 않음)."""
    admin = create_user(conn, "sr_admin", "pw", Role.ADMIN)
    tid = pr.create_pipeline_template(conn, admin, "direct", "", "general")
    pr.add_stage(conn, admin, tid, "조사", "single", [("외부 자료 조사가", "")])
    pr.add_stage(conn, admin, tid, "작성", "sequential_relay", [("기획서 작성자", ""), ("문서 검토자", "")],
                 is_primary_deliverable=True)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, '기획서', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert task is not None
    with patch("hair_platform.agent_runtime.execute_agent", return_value="결과 본문"):
        run_id = pr.start_pipeline_run(conn, admin, tid, task)
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    assert conn.execute("SELECT COUNT(*) FROM pipeline_run_stages WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0] == 2


def test_graph_engine_with_direct_runtime_via_api(client_and_conn, monkeypatch):
    """LangGraph 엔진도 같은 공통 실행기를 쓴다 — 실제 API(실행 시작 → 결재 승인으로 그래프 재개)로 끝까지."""
    pytest.importorskip("langgraph")
    client, conn = client_and_conn
    admin = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()[0]
    tid = pr.create_pipeline_template(conn, admin, "graph-direct", "", "general")
    pr.add_stage(conn, admin, tid, "정리", "single", [("업무 요구사항 분석가", "")], requires_human_approval=True)
    pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")], is_primary_deliverable=True)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, '기획서', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    with patch("hair_platform.agent_runtime.execute_agent", return_value="결과 본문"):
        r = client.post(f"/api/tasks/{task}/execute-pipeline", json={"pipeline_template_id": tid, "use_graph_engine": True})
        assert r.status_code == 202
        run_id = r.json()["run_id"]
        ap = conn.execute("SELECT a.id FROM approvals a JOIN pipeline_run_stages prs ON prs.id = a.subject_id "
                          "WHERE a.subject_type = 'pipeline_run_stage' AND a.status = 'pending' AND prs.pipeline_run_id = ?",
                          (run_id,)).fetchone()
        assert ap is not None  # 1단계 사람 승인에서 멈춤
        # 실행한 사람은 자기 결재를 승인할 수 없다(자기 승인 금지) — 다른 결재권자(manager)가 승인
        assert client.post("/login", json={"username": "manager1", "password": "managerpass"}).status_code == 200
        assert client.post(f"/api/approvals/{ap[0]}/decide", json={"approve": True}).status_code == 200
    row = conn.execute("SELECT status, engine FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert tuple(row) == ("completed", "graph")


def test_stall_watchdog_abandons_stuck_stage_and_allows_resume(conn, monkeypatch):
    """진척 없는 단계(실측: 도구 호출 뒤 잠금 대기로 21분 멈춤)를 정리한다 — 스택을 활동 기록에 남기고 "재시작으로
    중단됨"으로 표시(이어서 실행 가능), 뒤늦게 깨어난 시도는 결과를 쓰지 않는다."""
    import threading

    monkeypatch.setenv("HAIR_STAGE_STALL_SECONDS", "0.5")
    monkeypatch.setenv("HAIR_STAGE_WATCHDOG_POLL_SECONDS", "0.1")
    admin = create_user(conn, "wd_admin", "pw", Role.ADMIN)
    tid = pr.create_pipeline_template(conn, admin, "stall", "", "general")
    pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")], is_primary_deliverable=True)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, 'x', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert task is not None
    release = threading.Event()

    def stuck_agent(*a, **k):
        import time

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:  # 멈춘 척 — 감시가 정리한 뒤 풀어 준다
            row = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
            if row[0] != "running":
                break
            time.sleep(0.05)
        release.set()
        return "뒤늦은 결과"

    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.agent_runtime.execute_agent", side_effect=stuck_agent):
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    assert release.is_set()
    row = conn.execute("SELECT status, interrupted_at, progress FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "failed" and row["interrupted_at"] and "멈춤 감지" in row["progress"]
    assert conn.execute("SELECT COUNT(*) FROM pipeline_run_stages WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0] == 0
    audit = conn.execute("SELECT after_value FROM audit_log WHERE action = 'pipeline_stage_stalled'").fetchone()
    assert audit is not None and "Thread" in audit[0]  # 모든 스레드 스택이 남는다
    # 이어서 실행 가능(P1-6과 같은 경로)
    assert pr.resume_interrupted_run(conn, admin, run_id) == "graph"  # 실행 엔진은 LangGraph 하나(2026-12-01)


def test_stall_watchdog_on_a_file_db_does_not_close_the_shared_connection(file_conn, monkeypatch):
    """운영에서 쓰는 연결(`db.ThreadLocalConnection`)로 멈춤 감시가 발동했을 때 — `__exit__`이 연결 전체를 닫아 버리면
    이후 그 서버의 모든 DB 접근이 죽는다. `:memory:`로 도는 `test_stall_watchdog_abandons_stuck_stage_and_allows_resume`는
    이 차이를 가리므로 파일 DB로 따로 확인한다."""
    import threading

    conn = file_conn
    monkeypatch.setenv("HAIR_STAGE_STALL_SECONDS", "0.5")
    monkeypatch.setenv("HAIR_STAGE_WATCHDOG_POLL_SECONDS", "0.1")
    admin = create_user(conn, "wd_file_admin", "pw", Role.ADMIN)
    tid = pr.create_pipeline_template(conn, admin, "stall-file", "", "general")
    pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")], is_primary_deliverable=True)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, 'x', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert task is not None
    release = threading.Event()

    def stuck_agent(*a, **k):
        import time

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            row = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
            if row[0] != "running":
                break
            time.sleep(0.05)
        release.set()
        return "뒤늦은 결과"

    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.agent_runtime.execute_agent", side_effect=stuck_agent):
        execution_graph.continue_pipeline_graph_job(conn, run_id, admin)
    assert release.is_set()
    # 핵심 확인 — 감시가 정리한 뒤에도 이 연결로 계속 쿼리할 수 있다(닫히지 않았다).
    row = conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "failed"
    assert conn.execute("SELECT 1").fetchone()[0] == 1


def test_adhoc_crew_stall_watchdog_unblocks_the_task_for_a_new_run(client_and_conn, monkeypatch):
    """임시 팀 실행이 멈추면(바로 이 "직접 실행" 경로에서 실측된 사고 — `StageWatchdog`의 docstring 참고) 멈춤 감시가
    남은 `agent_execution_jobs`를 전부 실패로 표시해, 서버 재시작 없이도 이 task에 새 실행을 다시 시작할 수 있다
    (2026-12-22, AI 실행 엔진 점검 P0-3 — 이전엔 `already_running` 가드가 영구히 막았다)."""
    import threading

    from hair_platform import deliverable_execution

    client, conn = client_and_conn
    monkeypatch.setenv("HAIR_EXECUTION_STALL_SECONDS", "0.5")
    monkeypatch.setenv("HAIR_EXECUTION_WATCHDOG_POLL_SECONDS", "0.1")
    resp = client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert resp.status_code == 200, resp.text
    admin_id = conn.execute("SELECT id FROM users WHERE username = 'admin1'").fetchone()["id"]

    resp = client.post("/api/briefs", json={"raw_text": "역할"})
    brief_id = resp.json()["id"]
    resp = client.post(f"/api/briefs/{brief_id}/tasks",
                       json={"tasks": [{"role_name": "역할", "required_skills": []}]})
    task_id = resp.json()["tasks"][0]["id"]
    agent1 = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('백엔드 개발자', '[]', 'active')"
                          ).lastrowid
    agent2 = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('프론트엔드 개발자', '[]', "
                          "'active')").lastrowid
    conn.commit()

    job = deliverable_execution.start_adhoc_crew_execution(conn, task_id, admin_id, [agent1, agent2],
                                                            allow_supervisor_override=True)
    job_ids = sorted(job["job_by_agent_id"].values())
    release = threading.Event()

    def stuck_team_run(*a, **k):
        import time

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            rows = conn.execute("SELECT status FROM agent_execution_jobs WHERE id IN (?, ?)",
                                job_ids).fetchall()
            if any(r["status"] != "running" for r in rows):
                break
            time.sleep(0.05)
        release.set()
        return {"agents": []}

    with patch("hair_platform.team_runtime.run", side_effect=stuck_team_run):
        deliverable_execution.run_adhoc_crew_job(
            conn, job["job_by_agent_id"], task_id, admin_id, [agent1, agent2], ["작업1", "작업2"],
            "sequential", None, None, None,
        )
    assert release.is_set()
    rows = conn.execute("SELECT status, error FROM agent_execution_jobs WHERE id IN (?, ?)", job_ids).fetchall()
    assert all(r["status"] == "failed" and "멈춤 감지" in (r["error"] or "") for r in rows)
    audit_row = conn.execute("SELECT after_value FROM audit_log WHERE action = 'agent_execution_stalled'").fetchone()
    assert audit_row is not None and "Thread" in audit_row[0]
    # 핵심 확인 — "이미 실행 중" 가드가 더는 막지 않는다(재시작 없이 새 실행 가능).
    still_blocked = conn.execute(
        "SELECT id FROM agent_execution_jobs WHERE task_id = ? AND status = 'running'", (task_id,)
    ).fetchone()
    assert still_blocked is None


def test_watchdog_does_not_fire_while_progress_keeps_coming(conn, monkeypatch):
    from hair_platform import progress

    monkeypatch.setenv("HAIR_STAGE_STALL_SECONDS", "0.4")
    monkeypatch.setenv("HAIR_STAGE_WATCHDOG_POLL_SECONDS", "0.05")
    admin = create_user(conn, "wd2_admin", "pw", Role.ADMIN)
    tid = pr.create_pipeline_template(conn, admin, "busy", "", "general")
    pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")])
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, 'x', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert task is not None
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ?", (tid,)).fetchone()
    import time

    with pr.stage_progress(conn, run_id, stage):  # 1초 동안 진행 문구가 계속 들어온다 — 멈춤 아님
        for _ in range(10):
            progress.report("생성 중")
            time.sleep(0.1)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "running"


def test_graph_engine_job_marks_run_failed_on_error(conn, monkeypatch):
    """그래프 엔진 노드에서 예외가 나도 실행이 'running'으로 남지 않는다(예전 공백)."""
    pytest.importorskip("langgraph")
    from hair_platform import execution_graph

    admin = create_user(conn, "ge_admin", "pw", Role.ADMIN)
    tid = pr.create_pipeline_template(conn, admin, "graph-fail", "", "general")
    pr.add_stage(conn, admin, tid, "작성", "single", [("기획서 작성자", "")], is_primary_deliverable=True)
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, stub_roles) VALUES (?, 'x', '[]')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name, required_skills) VALUES (?, 'x', '[]')", (brief,)).lastrowid
    conn.commit()
    assert task is not None
    run_id = pr.start_pipeline_run(conn, admin, tid, task)
    with patch("hair_platform.agent_runtime.execute_agent", side_effect=RuntimeError("모델 연결 실패")):
        assert execution_graph.run_pipeline_graph_job(conn, run_id, admin) is None
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "failed"
    err = conn.execute("SELECT after_value FROM audit_log WHERE action = 'pipeline_run_failed' ORDER BY id DESC").fetchone()
    assert "모델 연결 실패" in err[0]


def test_conditional_approval_catches_phrases_missed_in_measurement():
    t1 = "## 판정\n\n**승인(조건부)** — 실무 발송 직전 상태입니다. 단, 수신자 확인 후 발송하세요.\n"
    t2 = "## 판정\n**승인** — 요구사항을 충족합니다. 3개 개선사항은 반영하면 좋습니다.\n"
    assert pr.review_verdict(t1)["verdict"] == pr.review_verdict(t2)["verdict"] == "조건부 승인"


def test_plan_merge_stage_can_be_created_via_api_and_parallel_delegated_cannot(client_and_conn):
    """2026-11-26 — 예전엔 API 모델에 plan_merge가 빠져 화면에서 계획 분담 단계를 만들면 422였다(선택지는 있었음)."""
    client, _conn = client_and_conn
    assert client.post("/login", json={"username": "admin1", "password": "adminpass"}).status_code == 200
    tpl = client.post("/api/pipeline-templates", json={"name": "api-plan", "description": "", "category": "general"}).json()
    tid = tpl["id"] if isinstance(tpl, dict) else tpl
    body = {"name": "분담", "mode": "plan_merge", "agents": [{"role_name": "PM"}, {"role_name": "데이터 분석가"}],
            "lead_role_name": "PM"}
    r = client.post(f"/api/pipeline-templates/{tid}/stages", json=body)
    assert r.status_code in (200, 201), r.text
    r2 = client.post(f"/api/pipeline-templates/{tid}/stages", json={**body, "name": "위임", "mode": "parallel_delegated"})
    assert r2.status_code == 422
