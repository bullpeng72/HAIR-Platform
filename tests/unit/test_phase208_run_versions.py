"""실행마다 시작할 때의 설정으로 돈다·진행 중에는 구조를 바꾸지 않는다(2026-11-30, AI Native 재분석 Phase A) — 두 실행 엔진 모두."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import pipeline_runtime as pr
from hair_platform import run_versions

OLD = "기존 지시문: 결과를 표로 정리하세요"
NEW = "바뀐 지시문: 결과를 세 줄 요약으로 정리하세요"


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _crew(prompts):
    def run(conn, agent_ids, task_descriptions, actor_id, *a, **k):
        prompts.append("\n".join(task_descriptions))
        return {"final_output": "AI 결과", "agents": [{"agent_id": x, "role_name": "r", "output": "AI 결과"} for x in agent_ids],
                "gate_scores": {"A": {"score": 0.9, "passed": True}}, "tcr": 90.0, "delegations": []}
    return run


def _setup(conn):
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT OR IGNORE INTO agent_pool (role_name, skill_tags, status) VALUES ('버전정리가', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "버전 고정 프로세스")
    pr.add_stage(conn, admin, tid, "조사", "single", [("버전정리가", "")])
    hs = pr.add_stage(conn, admin, tid, "사람 확인", "human", [])
    pr.update_stage(conn, admin, hs, instructions="확인하세요", human_assignee_user_id=member)
    last = pr.add_stage(conn, admin, tid, "정리", "single", [("버전정리가", "")])
    pr.update_stage(conn, admin, last, instructions=OLD)
    conn.commit()
    return admin, tid, hs, last


def _start(client, conn, tid, admin, prompts, use_graph):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '버전 확인')", (admin,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '정리')", (b,)).lastrowid
    conn.commit()
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        client.post("/login", json={"username": "admin1", "password": "adminpass"})
        assert client.post(f"/api/tasks/{task}/execute-pipeline",
                           json={"pipeline_template_id": tid, "use_graph_engine": use_graph}).status_code == 202
    run_id = conn.execute("SELECT id FROM pipeline_runs WHERE task_id = ?", (task,)).fetchone()[0]
    return run_id, task


def _finish_human(client, conn, run_id, prompts):
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ? AND status = 'pending'", (run_id,)).fetchone()[0]
    with patch("hair_platform.crew_runtime.run_crew", side_effect=_crew(prompts)):
        client.post("/login", json={"username": "member1", "password": "memberpass"})
        assert client.post(f"/api/human-steps/{step}/complete", json={"output": "확인 완료"}).status_code == 200


@pytest.mark.parametrize("use_graph", [False, True])
def test_settings_changed_mid_run_apply_from_next_run(client_and_conn, use_graph):
    client, conn = client_and_conn
    admin, tid, _hs, last = _setup(conn)
    prompts: list[str] = []
    run_id, task = _start(client, conn, tid, admin, prompts, use_graph)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "paused_for_approval"
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.patch(f"/api/pipeline-templates/{tid}/stages/{last}", json={"instructions": NEW}).status_code == 200  # 설정은 받는다
    run = next(r for r in pr.list_pipeline_runs_for_task(conn, task) if r["id"] == run_id)
    assert run["settings_changed"] == ["정리"]  # 업무 화면에 "시작할 때 설정으로 돈다"
    _finish_human(client, conn, run_id, prompts)
    assert conn.execute("SELECT status FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()[0] == "completed"
    assert OLD in prompts[-1] and NEW not in prompts[-1]  # 진행 중이던 실행은 시작할 때 지시문 그대로
    run2, _ = _start(client, conn, tid, admin, prompts, use_graph)
    _finish_human(client, conn, run2, prompts)
    assert NEW in prompts[-1] and OLD not in prompts[-1]  # 다음 실행부터 새 지시문


@pytest.mark.parametrize("use_graph", [False, True])
def test_structure_changes_wait_until_runs_finish(client_and_conn, use_graph):
    client, conn = client_and_conn
    admin, tid, hs, _last = _setup(conn)
    prompts: list[str] = []
    run_id, _task = _start(client, conn, tid, admin, prompts, use_graph)
    assert run_versions.active_runs(conn, tid) == 1
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    add = client.post(f"/api/pipeline-templates/{tid}/stages", json={"name": "추가 단계", "mode": "single",
                                                                       "agents": [{"role_name": "버전정리가", "instructions": ""}]})
    assert add.status_code == 409 and "진행 중인 실행 1건" in add.json()["detail"]
    assert client.post(f"/api/pipeline-templates/{tid}/stages/{hs}/reorder", json={"direction": "down"}).status_code == 409
    assert client.get(f"/api/pipeline-templates/{tid}").json()["active_runs"] == 1
    _finish_human(client, conn, run_id, prompts)
    assert run_versions.active_runs(conn, tid) == 0
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    assert client.post(f"/api/pipeline-templates/{tid}/stages/{hs}/reorder", json={"direction": "down"}).status_code == 200
    # 3단계 모두 한 번씩 — 건너뛰거나 두 번 돈 단계가 없다
    names = [r[0] for r in conn.execute("SELECT ps.name FROM pipeline_run_stages s JOIN pipeline_stages ps ON ps.id = s.stage_id "
                                        "WHERE s.pipeline_run_id = ? ORDER BY s.id", (run_id,))]
    assert sorted(names) == ["사람 확인", "정리", "조사"]


def test_run_started_before_upgrade_is_pinned_at_its_next_step(client_and_conn):
    client, conn = client_and_conn
    admin, tid, _hs, last = _setup(conn)
    prompts: list[str] = []
    run_id, _task = _start(client, conn, tid, admin, prompts, False)
    conn.execute("DE" "LETE FROM pipeline_run_versions WHERE pipeline_run_id = ?", (run_id,))  # 업그레이드 전에 시작한 실행
    conn.commit()
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (last,)).fetchone()
    assert run_versions.pin(conn, run_id, stage)["instructions"] == OLD  # 지금 설정으로 고정
    pr.update_stage(conn, admin, last, instructions=NEW)
    conn.commit()
    stage = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (last,)).fetchone()
    assert run_versions.pin(conn, run_id, stage)["instructions"] == OLD
    assert run_versions.pin(conn, run_id, None) is None


def test_deleting_request_and_factory_reset_clear_run_records(client_and_conn):
    """요청 삭제·공장 초기화가 실행에 딸린 새 기록(사람 작업·올린 파일·비교 배정·시작할 때 설정)까지 지운다."""
    from hair_platform import data_admin, human_steps
    from hair_platform import process_experiments as px

    client, conn = client_and_conn
    admin, tid, _hs, last = _setup(conn)
    px.start(conn, admin, tid, last, "instructions", NEW, 50)
    prompts: list[str] = []
    run_id, task = _start(client, conn, tid, admin, prompts, False)
    step = conn.execute("SELECT id FROM human_step_tasks WHERE pipeline_run_id = ?", (run_id,)).fetchone()[0]
    human_steps.add_file(conn, _uid(conn, "member1"), step, "근거.txt", "서명 확인".encode())
    conn.execute("INSERT OR IGNORE INTO experiment_runs (experiment_id, pipeline_run_id, arm) "
                 "SELECT id, ?, 'current' FROM process_experiments WHERE template_id = ?", (run_id, tid))
    conn.commit()
    counts = lambda: [conn.execute(f"SELECT COUNT(*) FROM {t} WHERE {c} = ?", (v,)).fetchone()[0] for t, c, v in (  # noqa: E731, S608
        ("pipeline_run_versions", "pipeline_run_id", run_id), ("human_step_tasks", "pipeline_run_id", run_id),
        ("human_step_files", "human_step_id", step), ("experiment_runs", "pipeline_run_id", run_id))]
    assert all(counts())
    brief = conn.execute("SELECT brief_id FROM tasks WHERE id = ?", (task,)).fetchone()[0]
    data_admin.delete_brief(conn, admin, brief)
    assert counts() == [0, 0, 0, 0]
    # 공장 초기화 — 다시 쌓은 뒤 전부 비워진다(파이프라인 템플릿은 남는다)
    _start(client, conn, tid, admin, prompts, False)
    data_admin.reset_to_factory_state(conn)
    for t in ("pipeline_run_versions", "human_step_tasks", "human_step_files", "experiment_runs", "process_experiments"):
        assert conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0, t  # noqa: S608
    assert conn.execute("SELECT COUNT(*) FROM pipeline_templates WHERE id = ?", (tid,)).fetchone()[0] == 1
