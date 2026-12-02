"""수치 근거 확인 후 승인(2026-12-02, 사용자 결정 "require review" — 결재를 막지 않고 사람이 숫자마다 확인).

숫자 근거 검사(`numeric_check`)는 "근거 자료로 재현되지 않는다"만 알린다. (1) 자동 승인은 하지 않고 (2) 사람 결재자는 걸린
숫자마다 "맞음/고침"을 표시해야 승인할 수 있으며 (3) 그 표시가 결재 기록에 남아 검사가 헛걸린 비율을 보여 준다."""

from __future__ import annotations

import json

from hair_platform import approval_assist
from tests.unit.team_engine_fake import fake_engine

FLAGGED = {"numeric_grounding": {"score": 0.5, "status": "warn", "passed": False, "not_measured": False, "checked": 2,
                                 "unsupported": [{"text": "115%", "sentence": "달성률 115%로 목표를 넘었다."}]}}


def _login(client, username, password):
    assert client.post("/login", json={"username": username, "password": password}).status_code == 200


def _flagged_deliverable_approval(client, conn) -> int:
    _login(client, "admin1", "adminpass")
    brief = client.post("/api/briefs", json={"raw_text": "실적 보고"}).json()["id"]
    task = client.post(f"/api/briefs/{brief}/tasks",
                       json={"tasks": [{"role_name": "실적 보고", "required_skills": []}]}).json()["tasks"][0]["id"]
    agent = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status) VALUES ('보고 작성', '[]', 'active')").lastrowid
    conn.commit()
    with fake_engine(["달성률 115%로 목표를 넘었다."]):
        r = client.post(f"/api/tasks/{task}/execute-adhoc-crew",
                        json={"agent_ids": [agent], "task_descriptions": ["실적을 보고하라"]})
    assert r.status_code == 202, r.text
    d = conn.execute("SELECT id FROM deliverables WHERE task_id = ? AND author_type = 'agent'", (task,)).fetchone()[0]
    conn.execute("UPDATE agent_evaluations SET gate_scores = ? WHERE deliverable_id = ?", (json.dumps(FLAGGED), d))
    conn.commit()
    return conn.execute("SELECT id FROM approvals WHERE subject_type = 'deliverable' AND subject_id = ? AND status = 'pending'",
                        (d,)).fetchone()[0]


def test_approval_requires_a_verdict_per_flagged_number(client_and_conn):
    client, conn = client_and_conn
    approval_id = _flagged_deliverable_approval(client, conn)
    _login(client, "manager1", "managerpass")  # 요청자(admin1)가 아닌 결재권자
    brief = client.get(f"/api/approvals/{approval_id}/brief")
    assert brief.status_code == 200, brief.text
    assert brief.json()["numeric_review"][0]["text"] == "115%"  # 결재 도우미가 미리 보여 준다

    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "numeric_review_required" and r.json()["detail"]["claims"][0]["text"] == "115%"
    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True, "numeric_confirmations": ["maybe"]})
    assert r.status_code == 400  # 정해진 판정만

    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": True, "numeric_confirmations": ["corrected"]})
    assert r.status_code == 200, r.text
    row = conn.execute("SELECT after_value FROM audit_log WHERE action = 'numeric_claims_reviewed' AND subject_id = ?",
                       (approval_id,)).fetchone()
    assert json.loads(row[0])["verdicts"] == ["corrected"]
    stats = approval_assist.numeric_review_stats(conn)
    assert stats["corrected"] == 1 and stats["false_alarm_rate"] == 0.0


def test_reject_needs_no_number_review(client_and_conn):
    client, conn = client_and_conn
    approval_id = _flagged_deliverable_approval(client, conn)
    _login(client, "manager1", "managerpass")
    r = client.post(f"/api/approvals/{approval_id}/decide", json={"approve": False, "reason": "숫자가 이상함"})
    assert r.status_code == 200, r.text


def test_flagged_numbers_are_never_auto_approved():
    assert approval_assist.numeric_flags(FLAGGED) == [{"index": 0, "text": "115%", "sentence": "달성률 115%로 목표를 넘었다."}]
    assert approval_assist.numeric_flags({"numeric_grounding": {"passed": True, "status": "pass"}}) == []
    assert approval_assist.numeric_flags({"numeric_grounding": {"not_measured": True, "passed": True}}) == []
    stage = {"requires_human_approval": 1, "id": 1, "pipeline_template_id": 1}
    assert approval_assist.auto_approval_check(None, stage, False, FLAGGED, False) is None  # type: ignore[arg-type]
