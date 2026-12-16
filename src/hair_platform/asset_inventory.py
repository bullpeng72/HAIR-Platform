"""AI 자산 중앙 인벤토리(1.1, 2026-12-16, 백서 Ch11 — AI 코딩 도구·에이전트·모델 의존성의 중앙 인벤토리, 고위험/저위험
리스크 등급).

세 레지스트리(`agent_pool`·`tool_pool`·`model_registry`)에 이미 있는 행을 공통 `risk_tier`('high'/'low',
`schema_versions._v25_shadow_and_risk_tier`)와 함께 한 화면에서 교차 조회만 한다 — 새 레지스트리를 만들지 않는다."""

from __future__ import annotations

import sqlite3

RISK_LABELS = {"high": "고위험", "low": "저위험"}


def overview(conn: sqlite3.Connection) -> dict:
    agents = conn.execute(
        "SELECT a.id, COALESCE(a.name, a.role_name) AS name, a.autonomy, a.status, a.risk_tier, "
        "u.username AS owner FROM agent_pool a LEFT JOIN users u ON u.id = a.owner_user_id "
        "WHERE a.status != 'deprecated' ORDER BY a.risk_tier DESC, name"
    ).fetchall()
    tools = conn.execute(
        "SELECT id, name, kind, category, approval, side_effects, risk_tier FROM tool_pool "
        "WHERE is_active = 1 ORDER BY risk_tier DESC, name"
    ).fetchall()
    models = conn.execute(
        "SELECT id, provider, name, is_active, risk_tier FROM model_registry "
        "WHERE is_active = 1 ORDER BY risk_tier DESC, provider, name"
    ).fetchall()
    return {
        "agents": [dict(r) for r in agents],
        "tools": [dict(r) for r in tools],
        "models": [dict(r) for r in models],
        "high_risk_count": sum(1 for r in agents if r["risk_tier"] == "high")
        + sum(1 for r in tools if r["risk_tier"] == "high")
        + sum(1 for r in models if r["risk_tier"] == "high"),
    }
