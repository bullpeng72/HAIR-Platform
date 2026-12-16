"""비용 7범주(1.4, 2026-12-15, 백서 Ch10) — 소비·인력은 이미 있던 것, 장애복구·거버넌스는 실제 기록으로 새로
금액화, 플랫폼·인프라·컴플라이언스는 이 시스템에 근거가 없어 금액을 지어내지 않고 '측정 안 함'으로 둔다."""

from __future__ import annotations

from hair_platform import resource_lifecycle


def _uid(conn, name):
    return conn.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


def _model(conn, provider="anthropic", name="claude", price_in=3.0, price_out=15.0):
    conn.execute("INSERT INTO model_registry (provider, name, price_input_per_1m, price_output_per_1m) VALUES (?, ?, ?, ?)",
                (provider, name, price_in, price_out))
    conn.commit()


def test_platform_infra_are_explicitly_unmeasured_not_zero(client_and_conn):
    _client, conn = client_and_conn
    cats = resource_lifecycle.cost_categories(conn)
    assert cats["platform"]["amount"] is None and cats["platform"]["measured"] is False and cats["platform"]["reason"]
    assert cats["infrastructure"]["amount"] is None and cats["infrastructure"]["measured"] is False
    assert set(cats) == {"consumption", "labor", "incident_recovery", "governance", "platform", "infrastructure", "compliance"}


def test_incident_recovery_cost_counts_only_retries(client_and_conn):
    _client, conn = client_and_conn
    _model(conn)
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, stage_attempt) VALUES "
                 "('anthropic', 'claude', 1000000, 0, 1)")  # 첫 시도 — 재시도 아님
    conn.execute("INSERT INTO llm_usage (provider, model, prompt_tokens, completion_tokens, stage_attempt) VALUES "
                 "('anthropic', 'claude', 1000000, 0, 2)")  # 재시도 — $3
    conn.commit()
    cats = resource_lifecycle.cost_categories(conn)
    assert cats["incident_recovery"]["amount"] == 3.0 and cats["incident_recovery"]["retries"] == 1
    assert cats["incident_recovery"]["measured"] is True


def test_governance_cost_uses_decision_latency_and_approver_rate(client_and_conn):
    _client, conn = client_and_conn
    manager = _uid(conn, "manager1")
    conn.execute("INSERT INTO human_pool (name, role, hourly_rate, user_id) VALUES ('박매니저', '매니저', 40, ?)", (manager,))
    aid = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by, pending_since) "
                       "VALUES (1, 'deliverable', 1, 'approved', ?, '2026-12-15 09:00:00')", (manager,)).lastrowid
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'approval_approved', "
                 "'approval', ?, '2026-12-15 11:00:00')", (manager, aid))
    conn.commit()
    cats = resource_lifecycle.cost_categories(conn)
    gov = cats["governance"]
    assert gov["hours"] == 2.0 and gov["amount"] == 80.0 and gov["decisions"] == 1 and gov["unrated"] == 0 and gov["measured"] is True


def test_governance_cost_counts_hours_but_not_amount_when_approver_has_no_rate(client_and_conn):
    _client, conn = client_and_conn
    manager = _uid(conn, "manager1")  # 시급 없음(human_pool 연결 없음)
    aid = conn.execute("INSERT INTO approvals (requested_by, subject_type, subject_id, status, approved_by, pending_since) "
                       "VALUES (1, 'deliverable', 1, 'approved', ?, '2026-12-15 09:00:00')", (manager,)).lastrowid
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id, created_at) VALUES (?, 'approval_approved', "
                 "'approval', ?, '2026-12-15 10:00:00')", (manager, aid))
    conn.commit()
    gov = resource_lifecycle.cost_categories(conn)["governance"]
    assert gov["hours"] == 1.0 and gov["amount"] == 0.0 and gov["unrated"] == 1 and gov["measured"] is False


def test_compliance_counts_activity_without_a_dollar_amount(client_and_conn):
    _client, conn = client_and_conn
    admin = _uid(conn, "admin1")
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type) VALUES (?, 'audit_log_exported', 'system')", (admin,))
    conn.execute("INSERT INTO audit_log (actor_id, action, subject_type, subject_id) VALUES (?, 'legal_evidence_package_exported', "
                 "'agent_pool', 1)", (admin,))
    conn.commit()
    comp = resource_lifecycle.cost_categories(conn)["compliance"]
    assert comp["amount"] is None and comp["activity_count"] == 2 and comp["measured"] is False


def test_cost_overview_includes_categories(client_and_conn):
    _client, conn = client_and_conn
    overview = resource_lifecycle.cost_overview(conn)
    assert "categories" in overview and overview["categories"]["consumption"]["measured"] is True
