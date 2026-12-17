"""분기 통합 리뷰 사이클(3.4, 2026-12-16, 백서 Ch09·Ch08·Ch10).

재인증(2.4)·지식 티어 승급(1.3)·비용 리뷰(1.4)가 각자 다른 인박스 카드·화면에 흩어져 있으면, 분기마다 한 번 전체를
훑어보기가 어렵다. 새 알림·새 상태를 만들지 않고, 이미 있는 함수들의 결과를 "분기 운영 리뷰" 체크리스트 한 화면으로
모아 보여주기만 한다(계획서 3.4 — "새 회의체를 만드는 것이 아니다").

`sole_approver_exceptions`(5.3, 2026-12-16) — 자기요청승인금지의 유일승인자 예외를 분기마다 반드시 훑도록
한 항목 추가(이해상충 방지 장치라 개별 사고 조사 때만 보지 않는다).

`overdue_cross_checks`(3.2)·`missing_postmortems`(3.5) — 킬스위치·재인증 강등이 다른 사람의 재확인이나
포스트모템 없이 방치되지 않도록, 개별 인박스 알림과 별개로 분기마다 한 번 더 훑는다."""

from __future__ import annotations

import sqlite3


def overview(conn: sqlite3.Connection) -> dict:
    from hair_platform import agent_changes, agent_ownership, incident_postmortem, knowledge_freshness, resource_lifecycle, run_outcomes

    return {
        "requalification_failures": agent_ownership.requalification_failures(conn, days=90),
        "retirement_candidates": agent_changes.retirement_candidates(conn),
        "tier_promotions_due": knowledge_freshness.tier_promotion_due(conn),
        "cost_categories": resource_lifecycle.cost_categories(conn),
        "sole_approver_exceptions": run_outcomes.sole_approver_exceptions(conn, days=90),
        "overdue_cross_checks": agent_ownership.overdue_cross_checks(conn),
        # 자기 서명 예외(2026-12-17, ACC-03) — 관리자가 한 명뿐이라 책임자 본인이 서명했거나 증거 미달인데 혼자 올린 것.
        "self_signed_exceptions": agent_ownership.self_signed_exceptions(conn, days=90),
        "halt_drills": agent_ownership.drill_report(conn),  # LCY-09(2026-12-17)
        "open_incidents": [{k: p[k] for k in ("halt_audit_id", "name", "halted_at", "next", "scope_overdue")}
                           for p in incident_postmortem.open_incidents(conn)],  # LCY-10(2026-12-17)
        "incident_roles": incident_postmortem.roles(conn),
        "role_candidates": [dict(r) for r in conn.execute(
            "SELECT id, username FROM users WHERE is_active = 1 AND role != 'viewer' ORDER BY username")],
        "missing_postmortems": incident_postmortem.missing_postmortems(conn),
        **_stage_d(conn),
    }


def _stage_d(conn: sqlite3.Connection) -> dict:
    """운영 표준 Stage D(2026-12-17) — 자동 채점 보정(EVD-04)·표본률(EVD-06)·결정권 매트릭스 빈칸과 겸임(ACC-05·06)·
    금지선(GOV-04)·검토되지 않은 외부 도구(SEC-04)·벤더 계약 위험(GOV-05)."""
    from hair_platform import approval_assist, evaluation_calibration, governance

    try:
        calibration = evaluation_calibration.trust(conn)
    except Exception as exc:  # noqa: BLE001 — 평가 도구가 없거나 계산이 안 되면 그 사실만
        calibration = {"error": str(exc)[:200]}
    policies = [r[0] for r in conn.execute("SELECT id FROM pipeline_templates WHERE auto_approve_low_risk = 1")]
    m = governance.matrix(conn)
    return {
        "calibration": calibration,
        "sample_rates": [approval_assist.sample_every(conn, t) for t in policies],
        "decision_matrix_blanks": m["blanks"],
        "concurrent_roles": m["concurrent"],
        "red_lines": governance.red_lines(conn),
        "unreviewed_tools": [t for t in governance.tool_provenance(conn) if not t["reviewed"]],
        "vendor_risks": governance.vendors(conn)["risks"],
        "org_checks_open": [{k: c[k] for k in ("key", "clause", "title")} for c in governance.org_checks(conn) if c["status"] is None],
    }
