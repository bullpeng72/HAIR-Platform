"""결정 기록 단일 뷰(1.2, 2026-12-15, 백서 Ch07 "6필드") — 위임된 목표·수행한 행동·근거·예외 플래그·책임 소유자·
에스컬레이션 결과가 briefs·deliverables·agent_evaluations·approvals·audit_log에 흩어져 있던 것을 새 테이블 없이
한 번에 모아 보여준다. 사고 조사 때 "이 결과물이 왜 이렇게 나왔는가"를 여기저기 돌아다니지 않고 재구성할 수 있어야 한다."""

from __future__ import annotations

from hair_platform import run_outcomes


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _agent(conn, owner=None):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, owner_user_id) VALUES ('작성', '[]', 'active', ?)",
                       (owner,)).lastrowid
    conn.commit()
    return aid


def _agent_deliverable(conn, requester, agent_id, text="거래처 견적서를 작성해 주세요", content="견적서 초안입니다"):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (requester, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, ?, 'approved')",
                     (task, agent_id, content)).lastrowid
    conn.commit()
    return b, task, d


def _human_deliverable(conn, requester, author_id, text="견적서를 검토해 주세요", content="검토 완료"):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, ?)", (requester, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '검토')", (b,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, ?, 'approved')",
                     (task, author_id, content)).lastrowid
    conn.commit()
    return b, task, d


def test_decision_record_assembles_all_six_fields(client_and_conn):
    _client, conn = client_and_conn
    requester, owner = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, owner=owner)
    b, _task, d = _agent_deliverable(conn, requester, aid)
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, '{\"A\": true}', 90)", (d,))
    approval_id = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, step, approver_id, status, "
                               "approved_by, escalation_count) VALUES (?, 'deliverable', ?, 1, ?, 'approved', ?, 1)",
                               (requester, d, owner, owner)).lastrowid
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'approval_self_decided_sole_approver', "
                 "'approval', ?)", (owner, approval_id))
    conn.commit()

    rec = run_outcomes.decision_record(conn, d)
    assert rec["deliverable_id"] == d
    assert rec["delegated_goal"]["brief_id"] == b and rec["delegated_goal"]["raw_text"] == "거래처 견적서를 작성해 주세요"
    assert rec["delegated_goal"]["role_name"] == "작성" and rec["delegated_goal"]["requested_by"] == requester
    assert rec["delegated_goal"]["requested_by_name"] == "member1"
    assert rec["action_taken"]["author_type"] == "agent" and rec["action_taken"]["author_id"] == aid and rec["action_taken"]["status"] == "approved"
    assert rec["evidence"]["gate_scores"] == {"A": True} and rec["evidence"]["tcr"] == 90
    assert rec["accountable_owner"] == owner and rec["accountable_owner_name"] == "manager1"
    assert len(rec["escalation_outcome"]) == 1
    step = rec["escalation_outcome"][0]
    assert step["escalation_count"] == 1 and step["status"] == "approved" and step["approved_by_name"] == "manager1"
    assert rec["exception_flag"] is True and rec["exception_detail"][0]["action"] == "approval_self_decided_sole_approver"
    assert rec["exception_detail"][0]["actor_name"] == "manager1"


def test_decision_record_for_human_deliverable_has_no_evidence_and_owner_is_author(client_and_conn):
    _client, conn = client_and_conn
    requester, author = _uid(conn, "member1"), _uid(conn, "manager1")
    _b, _task, d = _human_deliverable(conn, requester, author)

    rec = run_outcomes.decision_record(conn, d)
    assert rec["evidence"] is None  # 사람 산출물엔 Gate 평가가 없다
    assert rec["accountable_owner"] == author  # 에이전트가 아니면 책임자는 작성자 본인
    assert rec["escalation_outcome"] == [] and rec["exception_flag"] is False and rec["exception_detail"] == []


def test_decision_record_finds_approvals_routed_through_pipeline_stage(client_and_conn):
    """파이프라인 단계 산출물의 결재는 `subject_type='deliverable'`이 아니라 `'pipeline_run_stage'`에 걸린다
    (`approval_assist.py`와 같은 역추적 패턴) — 에스컬레이션 결과를 놓치면 안 된다."""
    _client, conn = client_and_conn
    requester, approver = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn)
    _b, _task, d = _agent_deliverable(conn, requester, aid)
    tpl = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('t')").lastrowid
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, name, seq_order) VALUES (?, 's', 1)", (tpl,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')",
                       (tpl, _task, requester)).lastrowid
    prs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, deliverable_id) VALUES (?, ?, 'approved', ?)",
                       (run, stage, d)).lastrowid
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, step, approver_id, status, approved_by, "
                 "escalation_count) VALUES (?, 'pipeline_run_stage', ?, 1, ?, 'approved', ?, 2)", (requester, prs, approver, approver))
    conn.commit()

    rec = run_outcomes.decision_record(conn, d)
    assert len(rec["escalation_outcome"]) == 1 and rec["escalation_outcome"][0]["escalation_count"] == 2


def test_decision_record_missing_deliverable_raises(client_and_conn):
    import pytest

    _client, conn = client_and_conn
    with pytest.raises(LookupError, match="deliverable_not_found"):
        run_outcomes.decision_record(conn, 99999)


def test_decision_record_api_endpoint_matches_deliverable_view_permission(client_and_conn):
    client, conn = client_and_conn
    requester, owner = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn, owner=owner)
    _b, _task, d = _agent_deliverable(conn, requester, aid)
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.get(f"/api/deliverables/{d}/decision-record").status_code == 403  # 참가자가 아님
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    r = client.get(f"/api/deliverables/{d}/decision-record")
    assert r.status_code == 200 and r.json()["deliverable_id"] == d
    assert client.get("/api/deliverables/999999/decision-record").status_code == 404
