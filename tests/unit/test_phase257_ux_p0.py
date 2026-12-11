"""(2026-12-07, 사용자 요청 "UX 전문가로 정독해 우선순위대로 개선") — P0.

- P0-3 AI 배정 결재 정책: 정식 업무의 사람 결재를 "배정 결재 → 결과물 결재" 두 번에서, AI 에이전트·파이프라인 배정은 결재
  없이 확정하고 결과물 결재 한 번으로 모을 수 있다(admin 설정, 기본은 지금처럼 결재). 사람·팀 배정은 늘 결재.
- P0-1·P0-4 화면(결재 판단 카드·지금 내가 할 일·배지)은 e2e(`tests/e2e`)가 본다. 여기서는 그 화면이 기대는 서버 모양만.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hair_platform import org_policy


def _login(client, username, password):
    assert client.post("/login", json={"username": username, "password": password}).status_code == 200


def _task(client) -> int:
    _login(client, "manager1", "managerpass")
    brief_id = client.post("/api/briefs", json={"raw_text": "UX P0 업무"}).json()["id"]
    return client.post(f"/api/briefs/{brief_id}/tasks",
                       json={"tasks": [{"role_name": "보고서 작성", "required_skills": []}]}).json()["tasks"][0]["id"]


def _agent_id(conn) -> int:
    return conn.execute("SELECT id FROM agent_pool WHERE status = 'active' ORDER BY id LIMIT 1").fetchone()["id"]


def _set_mode(client, mode: str):
    _login(client, "admin1", "adminpass")
    r = client.put("/api/org-policy/ai-assignment", json={"mode": mode})
    assert r.status_code == 200, r.text
    return r.json()


def test_required_mode_keeps_assignment_approval(client_and_conn):
    client, conn = client_and_conn
    assert org_policy.ai_assignment_approval() == "skip"  # 기본은 결재 없이(2026-12-10)
    _set_mode(client, "required")
    task_id = _task(client)
    r = client.post(f"/api/tasks/{task_id}/assignments", json={"resource_type": "agent", "resource_id": _agent_id(conn)})
    assert r.status_code == 201 and r.json()["status"] == "requested" and r.json()["approval_id"]


def test_skip_mode_confirms_agent_assignment_without_approval(client_and_conn):
    client, conn = client_and_conn
    policy = _set_mode(client, "skip")
    assert policy["mode"] == "skip" and {o["mode"] for o in policy["options"]} == {"required", "skip"}
    task_id = _task(client)
    r = client.post(f"/api/tasks/{task_id}/assignments", json={"resource_type": "agent", "resource_id": _agent_id(conn)})
    body = r.json()
    assert r.status_code == 201 and body["status"] == "confirmed" and body["confirmed_by"] == "policy"
    assert body["approval_id"] is None
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE subject_type = 'assignment' AND subject_id = ?",
                        (body["assignment_id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'assignment_confirmed_by_policy' AND subject_id = ?",
                        (body["assignment_id"],)).fetchone()
    assert conn.execute("SELECT 1 FROM audit_log WHERE action = 'org_policy_ai_assignment_changed'").fetchone()


def test_skip_mode_still_requires_approval_for_people_and_teams(client_and_conn):
    client, conn = client_and_conn
    _set_mode(client, "skip")
    task_id = _task(client)
    human = conn.execute("SELECT id FROM human_pool WHERE user_id IS NULL OR user_id != "
                         "(SELECT id FROM users WHERE username = 'manager1') LIMIT 1").fetchone()
    if human is None:
        human_id = conn.execute("INSERT INTO human_pool (name, role) VALUES ('P0 담당', '작성자')").lastrowid
        conn.commit()
    else:
        human_id = human["id"]
    r = client.post(f"/api/tasks/{task_id}/assignments", json={"resource_type": "human", "resource_id": human_id})
    assert r.status_code == 201 and r.json()["status"] == "requested" and r.json()["approval_id"]


def test_skip_mode_starts_a_pipeline_right_away(client_and_conn):
    client, conn = client_and_conn
    _set_mode(client, "skip")
    task_id = _task(client)
    template_id = conn.execute("SELECT id FROM pipeline_templates WHERE is_active = 1 LIMIT 1").fetchone()["id"]

    def _fake_team_run(*_a, **_k):
        return {"final_output": "단계 산출물", "agents": [], "gate_scores": {"A": {"score": 0.9, "passed": True}},
                "tcr": 90.0, "delegations": [], "tool_evidence": ""}

    with patch("hair_platform.team_runtime.run", side_effect=_fake_team_run):
        r = client.post(f"/api/tasks/{task_id}/assignments", json={"resource_type": "pipeline", "resource_id": template_id})
    body = r.json()
    assert r.status_code == 201 and body["status"] == "confirmed" and body["pipeline_run_id"]
    run = conn.execute("SELECT task_id, pipeline_template_id FROM pipeline_runs WHERE id = ?", (body["pipeline_run_id"],)).fetchone()
    assert (run["task_id"], run["pipeline_template_id"]) == (task_id, template_id)


def test_policy_is_admin_only_and_validated(client_and_conn):
    client, _conn = client_and_conn
    _login(client, "manager1", "managerpass")
    assert client.put("/api/org-policy/ai-assignment", json={"mode": "skip"}).status_code == 403
    _login(client, "admin1", "adminpass")
    assert client.put("/api/org-policy/ai-assignment", json={"mode": "never"}).status_code == 400
    assert client.get("/api/org-policy").json()["ai_assignment"]["mode"] == "skip"


@pytest.mark.parametrize("section", ["act", "wait", "info"])
def test_inbox_items_carry_a_section_for_the_my_turn_badge(client_and_conn, section):
    """홈 "지금 내가 할 일"·인박스 배지는 서버가 붙인 구역(section)으로 센다 — 모든 구역 이름이 정해져 있다."""
    from hair_platform import inbox

    assert section in inbox.SECTIONS
    assert all(sec in inbox.SECTIONS for sec, _rank in inbox._ORDER.values())
