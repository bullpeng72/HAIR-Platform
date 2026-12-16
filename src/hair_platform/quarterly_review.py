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
        "missing_postmortems": incident_postmortem.missing_postmortems(conn),
    }
