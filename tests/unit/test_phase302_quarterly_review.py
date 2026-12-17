"""분기 통합 리뷰 사이클(3.4, 2026-12-16) — 이미 있는 함수들의 결과를 한 화면으로 모으기만 한다.

5.3(sole_approver_exceptions)·3.2(overdue_cross_checks)·3.5(missing_postmortems)가 나중에 같은 방식으로
더해졌다(2026-12-16) — 전부 새 상태를 만들지 않고 이미 있는 함수를 그대로 부른다."""

from __future__ import annotations

from hair_platform import quarterly_review


def test_overview_assembles_all_without_new_state(client_and_conn):
    _client, conn = client_and_conn
    out = quarterly_review.overview(conn)
    assert set(out) == {"requalification_failures", "retirement_candidates", "tier_promotions_due", "cost_categories", "self_signed_exceptions", "halt_drills", "open_incidents", "incident_roles", "role_candidates",
                        "sole_approver_exceptions", "overdue_cross_checks", "missing_postmortems",
                        # 운영 표준 Stage D(2026-12-17)
                        "calibration", "sample_rates", "decision_matrix_blanks", "concurrent_roles", "red_lines", "unreviewed_tools",
                        "vendor_risks", "org_checks_open"}
    assert out["requalification_failures"] == [] and out["retirement_candidates"] == [] and out["tier_promotions_due"] == []
    assert out["sole_approver_exceptions"] == [] and out["overdue_cross_checks"] == [] and out["missing_postmortems"] == []
    assert set(out["cost_categories"]) == {"consumption", "labor", "incident_recovery", "governance", "platform",
                                           "infrastructure", "compliance"}


def test_api_endpoint_is_admin_manager_only(client_and_conn):
    client, _conn = client_and_conn
    client.post("/login", json={"username": "admin1", "password": "adminpass"})
    r = client.get("/api/quarterly-review")
    assert r.status_code == 200 and "cost_categories" in r.json()
    client.post("/logout")
    client.post("/login", json={"username": "viewer1", "password": "viewerpass"})
    assert client.get("/api/quarterly-review").status_code == 403
