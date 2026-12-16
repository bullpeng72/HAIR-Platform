"""법적 증거 패키지(2.7, 2026-12-15, 백서 Ch04 "법적 함정") — 에이전트 하나의 활동 기록·평가·결재를
사건(에이전트)·기간 단위로 새 데이터 없이 묶어낸다."""

from __future__ import annotations

import pytest

from hair_platform import legal_evidence


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _agent(conn, owner=None):
    aid = conn.execute("INSERT INTO agent_pool (role_name, skill_tags, status, owner_user_id) VALUES ('작성', '[]', 'active', ?)",
                       (owner,)).lastrowid
    conn.commit()
    return aid


def _deliverable(conn, agent_id, requester):
    b = conn.execute("INSERT INTO briefs (submitted_by, raw_text) VALUES (?, '보고서 작성')", (requester,)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '작성')", (b,)).lastrowid
    d = conn.execute("INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'agent', ?, '내용', 'approved')",
                     (task, agent_id)).lastrowid
    conn.commit()
    return d


def test_package_gathers_audit_evaluations_and_approvals_for_one_agent(client_and_conn):
    _client, conn = client_and_conn
    requester, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    aid = _agent(conn, owner=admin)
    d = _deliverable(conn, aid, requester)
    other_agent = _agent(conn)
    other_d = _deliverable(conn, other_agent, requester)  # 다른 에이전트 — 패키지에 안 섞여야 함

    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'agent_halted', 'agent_pool', ?)",
                 (admin, aid))
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'agent_halted', 'agent_pool', ?)",
                 (admin, other_agent))
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, '{}', 80)", (d,))
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, tcr) VALUES (?, '{}', 50)", (other_d,))
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'deliverable', ?, 'approved')",
                 (requester, d))
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status) VALUES (?, 'deliverable', ?, 'approved')",
                 (requester, other_d))
    conn.commit()

    pkg = legal_evidence.build_package(conn, aid)
    assert pkg["agent"]["id"] == aid
    assert len(pkg["audit_log"]) == 1 and pkg["audit_log"][0]["subject_id"] == aid
    assert len(pkg["agent_evaluations"]) == 1 and pkg["agent_evaluations"][0]["deliverable_id"] == d
    assert len(pkg["approvals"]) == 1 and pkg["approvals"][0]["subject_id"] == d
    assert pkg["truncated"] == {"audit_log": False, "agent_evaluations": False, "approvals": False}


def test_package_finds_approvals_routed_through_pipeline_stage(client_and_conn):
    _client, conn = client_and_conn
    requester, approver = _uid(conn, "member1"), _uid(conn, "manager1")
    aid = _agent(conn)
    d = _deliverable(conn, aid, requester)
    task = conn.execute("SELECT task_id FROM deliverables WHERE id = ?", (d,)).fetchone()[0]
    tpl = conn.execute("INSERT INTO pipeline_templates (name) VALUES ('t')").lastrowid
    stage = conn.execute("INSERT INTO pipeline_stages (pipeline_template_id, name, seq_order) VALUES (?, 's', 1)", (tpl,)).lastrowid
    run = conn.execute("INSERT INTO pipeline_runs (pipeline_template_id, task_id, actor_id, status) VALUES (?, ?, ?, 'running')",
                       (tpl, task, requester)).lastrowid
    prs = conn.execute("INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, status, deliverable_id) VALUES (?, ?, 'approved', ?)",
                       (run, stage, d)).lastrowid
    conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by) VALUES (?, 'pipeline_run_stage', "
                 "?, 'approved', ?)", (requester, prs, approver))
    conn.commit()

    pkg = legal_evidence.build_package(conn, aid)
    assert len(pkg["approvals"]) == 1 and pkg["approvals"][0]["subject_type"] == "pipeline_run_stage"


def test_period_filters_audit_log_and_evaluations(client_and_conn):
    _client, conn = client_and_conn
    requester, admin = _uid(conn, "member1"), _uid(conn, "admin1")
    aid = _agent(conn)
    d = _deliverable(conn, aid, requester)
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'agent_halted', "
                 "'agent_pool', ?, '2020-01-01')", (admin, aid))
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'agent_halted', "
                 "'agent_pool', ?, '2026-12-15')", (admin, aid))
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, evaluated_at) VALUES (?, '{}', '2020-01-01')", (d,))
    conn.execute("INSERT INTO agent_evaluations (deliverable_id, gate_scores, evaluated_at) VALUES (?, '{}', '2026-12-15')", (d,))
    conn.commit()

    pkg = legal_evidence.build_package(conn, aid, since="2026-01-01")
    assert len(pkg["audit_log"]) == 1 and pkg["audit_log"][0]["created_at"].startswith("2026-12-15")
    assert len(pkg["agent_evaluations"]) == 1 and pkg["agent_evaluations"][0]["evaluated_at"].startswith("2026-12-15")


def test_bad_date_and_missing_agent_raise(client_and_conn):
    _client, conn = client_and_conn
    aid = _agent(conn)
    with pytest.raises(ValueError, match="date_must_be_yyyy_mm_dd"):
        legal_evidence.build_package(conn, aid, since="not-a-date")
    with pytest.raises(LookupError, match="agent_not_found"):
        legal_evidence.build_package(conn, 999999)


def test_api_endpoint_requires_admin_or_manager_and_records_export(client_and_conn):
    client, conn = client_and_conn
    aid = _agent(conn)
    client.post("/login", json={"username": "member1", "password": "memberpass"})
    assert client.get(f"/api/agent-pool/{aid}/legal-evidence-package.json").status_code == 403
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    r = client.get(f"/api/agent-pool/{aid}/legal-evidence-package.json")
    assert r.status_code == 200 and r.json()["agent"]["id"] == aid
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'legal_evidence_package_exported'").fetchone()[0] == 1
    assert client.get("/api/agent-pool/999999/legal-evidence-package.json").status_code == 404
    assert client.get(f"/api/agent-pool/{aid}/legal-evidence-package.json?since=bad").status_code == 422
