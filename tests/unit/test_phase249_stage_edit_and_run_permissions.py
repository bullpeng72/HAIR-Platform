"""(1) 파이프라인 단계 결과물을 사람이 직접 고치기 (2) 실행 권한이 없으면 버튼을 미리 끄기 위한 권한 표시(2026-12-03).

(1) 사용자 요청 "파이프라인 중 AI 생성 결과물에 대해 사람이 일부 내용을 수정하는 기능" — 결재 대기 중인 단계 결과물을 고치면
    결재 화면 내용·단계 결과물·다음 단계 입력이 고친 글이 되고, AI 원문은 결과물 수정 이력에 남는다.
(2) 사용자 요청 "실행권한이 없는 경우는 디스에이블" — 업무 요청 진행 보기(`can_open_workspace`)와 워크스페이스 실행 버튼
    (`execution-permission`의 팀·파이프라인·즉석 Crew)이 서버 판정과 같은 규칙으로 권한을 미리 안다.
"""

from __future__ import annotations

import pytest

from hair_platform import approvals, execution_graph
from hair_platform import pipeline_runtime as pr

AI_TEXT = "# 요약\n매출이 12% 늘었다.\n\n# 근거\n지역별 표\n\n# 다음 할 일\n확인 필요"


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _login(client, username, password):
    token = client.post("/login", json={"username": username, "password": password}).json()["token"]
    client.headers["Authorization"] = "Bearer " + token


@pytest.fixture
def paused(client_and_conn):
    """2단계 파이프라인의 1단계가 사람 결재를 기다린다(결과물 연결). 요청자는 member1."""
    client, conn = client_and_conn
    admin, member = _uid(conn, "admin1"), _uid(conn, "member1")
    conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('작성자', '[]', 'active')")
    tid = pr.create_pipeline_template(conn, admin, "보고서")
    s1 = pr.add_stage(conn, admin, tid, "초안", "single", [("작성자", "")], max_retry=1, requires_human_approval=True)
    pr.add_stage(conn, admin, tid, "다듬기", "single", [("작성자", "")], max_retry=1)
    bid = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '분기 보고서')", (member,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (bid,)).lastrowid
    run_id = conn.execute(
        "INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status, current_stage_seq) "
        "VALUES (?, ?, ?, 'paused_for_approval', 1)", (tid, task, member)).lastrowid
    did = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) "
                       "VALUES (?, 'agent', 1, ?, 'pending_review')", (task, AI_TEXT)).lastrowid
    rs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, output, deliverable_id) "
                      "VALUES (?, ?, 'passed', ?, ?)", (run_id, s1, AI_TEXT, did)).lastrowid
    approvals.create_approval_chain(conn, member, "pipeline_run_stage", rs)
    conn.commit()
    aid = conn.execute("SELECT id FROM approvals WHERE subject_type = 'pipeline_run_stage' AND subject_id = ?",
                       (rs,)).fetchone()[0]
    return client, conn, {"run": run_id, "row": rs, "approval": aid, "deliverable": did, "task": task}


def _edited():
    return AI_TEXT.replace("매출이 12% 늘었다.", "매출이 11.8% 늘었다(반올림 전 값).")


# ── (1) 단계 결과물 직접 고치기 ──────────────────────────────────────────────────────
def test_manager_edits_stage_output_and_ai_original_is_kept(paused):
    client, conn, ids = paused
    _login(client, "manager1", "managerpass")
    content = client.get(f"/api/approvals/{ids['approval']}/content").json()
    assert content["can_edit_output"] is True and content["ai_original"] is None
    r = client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()})
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True and r.json()["changed_lines"] == 2
    assert conn.execute("SELECT output FROM pipeline_run_stages WHERE id = ?", (ids["row"],)).fetchone()[0] == _edited()
    assert conn.execute("SELECT content FROM deliverables WHERE id = ?", (ids["deliverable"],)).fetchone()[0] == _edited()
    first_rev = conn.execute("SELECT content FROM deliverable_revisions WHERE deliverable_id = ? ORDER BY id LIMIT 1",
                             (ids["deliverable"],)).fetchone()[0]
    assert first_rev == AI_TEXT  # AI 원문 보관 — "사람이 고친 내용에서 배우기"가 쓰는 비교 기준
    again = client.get(f"/api/approvals/{ids['approval']}/content").json()
    assert again["content"] == _edited() and again["ai_original"] == AI_TEXT
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'pipeline_stage_output_edited'").fetchone()[0] == 1


def test_approved_edit_becomes_next_stage_input(paused):
    client, conn, ids = paused
    _login(client, "manager1", "managerpass")
    client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()})
    conn.execute("UPDATE pipeline_run_stages SET status = 'approved' WHERE id = ?", (ids["row"],))
    conn.execute("UPDATE pipeline_runs SET current_stage_seq = 2, status = 'running' WHERE id = ?", (ids["run"],))
    conn.commit()
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (ids["run"],)).fetchone()
    state = execution_graph._continue_state(conn, ids["run"], run["actor_id"], run)
    assert state is not None
    assert "11.8%" in state["base_input"] and "매출이 12% 늘었다" not in state["base_input"]


def test_requester_member_can_edit_but_other_member_and_viewer_cannot(paused):
    from hair_platform.auth import Role, create_user

    client, conn, ids = paused
    create_user(conn, "member2", "member2pass", Role.MEMBER)
    _login(client, "viewer1", "viewerpass")
    assert client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()}).status_code == 403
    _login(client, "member2", "member2pass")
    assert client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()}).status_code == 403
    _login(client, "member1", "memberpass")  # 파이프라인을 시작한 요청자
    assert client.get(f"/api/approvals/{ids['approval']}/content").json()["can_edit_output"] is True
    assert client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()}).status_code == 200


def test_cannot_edit_after_decision_or_with_empty_text(paused):
    client, conn, ids = paused
    _login(client, "manager1", "managerpass")
    assert client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": "  "}).status_code == 400
    conn.execute("UPDATE approvals SET status = 'approved' WHERE id = ?", (ids["approval"],))
    conn.commit()
    assert client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": _edited()}).status_code == 409
    assert client.get(f"/api/approvals/{ids['approval']}/content").json()["can_edit_output"] is False


def test_unchanged_text_records_nothing(paused):
    client, conn, ids = paused
    _login(client, "manager1", "managerpass")
    r = client.patch(f"/api/approvals/{ids['approval']}/stage-output", json={"content": AI_TEXT})
    assert r.status_code == 200 and r.json()["changed"] is False
    assert conn.execute("SELECT COUNT(*) FROM deliverable_revisions").fetchone()[0] == 0


# ── (2) 실행 권한을 미리 알기 ─────────────────────────────────────────────────────────
def test_task_list_tells_who_can_open_the_workspace(paused):
    client, conn, ids = paused
    brief = conn.execute("SELECT brief_id FROM tasks WHERE id = ?", (ids["task"],)).fetchone()[0]
    _login(client, "member1", "memberpass")  # 요청은 했지만 이 할 일의 참가자가 아니다 — 읽기 전용으로 연다(2026-12-06)
    rows = client.get(f"/api/briefs/{brief}/tasks").json()
    assert rows[0]["can_open_workspace"] is True
    assert client.get(f"/api/tasks/{ids['task']}/deliverables").status_code == 200  # 서버 판정과 같다
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["view_only"] is True and perm["can_write"] is False and perm["pipeline"] is True  # 요청한 사람도 실행(2026-12-10)
    _login(client, "manager1", "managerpass")
    assert client.get(f"/api/briefs/{brief}/tasks").json()[0]["can_open_workspace"] is True


def test_execution_permission_flags_match_server_rules(paused):
    client, conn, ids = paused
    member = _uid(conn, "member1")
    hp = conn.execute("INSERT INTO human_pool (name, role, user_id) VALUES ('멤버', '작성', ?)", (member,)).lastrowid
    conn.execute("INSERT INTO assignments (task_id, resource_type, resource_id, requested_by, status) "
                 "VALUES (?, 'human', ?, ?, 'confirmed')", (ids["task"], hp, _uid(conn, "manager1")))
    conn.commit()
    _login(client, "member1", "memberpass")  # 사람 담당자: 파이프라인·즉석 Crew는 되고, 팀·단일 에이전트 실행은 안 된다
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["relationship"] == "assignee"
    assert perm["pipeline"] is True and perm["adhoc_crew"] is True
    assert perm["team_crew"] is False and perm["eligible"] is False
    _login(client, "manager1", "managerpass")
    perm = client.get(f"/api/tasks/{ids['task']}/execution-permission").json()
    assert perm["team_crew"] is True and perm["pipeline"] is True
