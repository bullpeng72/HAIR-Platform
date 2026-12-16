"""사고 대응 프로세스(3.5, 2026-12-16, 백서 Ch04 "다섯 가지 숨은 함정").

킬스위치(`agent_ownership.halt`)를 눌러 멈추는 것으로 사고 대응이 끝나지 않는다 — 왜 멈췄는지, 그게 백서가 말하는
다섯 함정(법적·보안·시장·사람·기술한계) 중 어디에 해당하는지, 같은 함정이 또 터지지 않게 무엇을 할지가 남아야
한다. 분류마다 "이 플랫폼에 이미 있는 대응책"을 같이 보여 준다 — 새 장치를 또 만들라는 게 아니라 이미 구현된
것(법적 증거 패키지·보안 레드팀·AI 고지·근거 검증)을 사고 대응에 연결하라는 것이다."""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS incident_postmortems (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id INTEGER NOT NULL,
    halt_audit_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    summary TEXT NOT NULL,
    prevention TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_incident_postmortems_agent ON incident_postmortems(agent_id);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


PITFALLS: dict[str, dict[str, str]] = {
    "법적": {"label": "법적 함정", "countermeasure": "법적 증거 패키지(에이전트 설정 → 법적 증거 패키지)로 사건 구간의 기록·평가·결재를 바로 묶어 보존하세요."},
    "보안": {"label": "보안 함정", "countermeasure": "표준 보안 레드팀 시나리오(⚙ 설정 → 테스트)를 다시 돌려 어떤 시나리오가 새로 뚫렸는지 확인하세요."},
    "시장": {"label": "시장 함정", "countermeasure": "AI 고지 스탬프가 실제로 나갔는지, '사람과 통화' 요청이 묻히지 않았는지 인박스에서 확인하세요."},
    "사람": {"label": "사람 함정", "countermeasure": "이 에이전트에게 일을 넘긴 사람의 업무량·사기 점검을 다시 보고, 책임자 배정이 맞는지 확인하세요."},
    "기술": {"label": "기술한계 함정", "countermeasure": "근거 검증(지어낸 기한·담당·출처 탐지)이 이 사례에서 왜 걸러내지 못했는지 점검하세요."},
}


def _agent(conn: sqlite3.Connection, agent_id: int):
    row = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if row is None:
        raise LookupError("agent_not_found")
    return row


def _latest_halt_audit(conn: sqlite3.Connection, agent_id: int):
    return conn.execute(
        "SELECT id, created_at FROM audit_log WHERE action = 'agent_halted' AND subject_type = 'agent_pool' "
        "AND subject_id = ? ORDER BY id DESC LIMIT 1", (agent_id,)).fetchone()


def create_postmortem(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, category: str,
                      summary: str, prevention: str) -> dict:
    _agent(conn, agent_id)
    if category not in PITFALLS:
        raise ValueError("pitfall_category_unknown")
    summary, prevention = summary.strip(), prevention.strip()
    if not summary or not prevention:
        raise ValueError("postmortem_needs_summary_and_prevention")
    halt = _latest_halt_audit(conn, agent_id)
    if halt is None:
        raise LookupError("no_halt_to_write_up")
    cur = conn.execute(
        "INSERT INTO incident_postmortems (agent_id, halt_audit_id, category, summary, prevention, created_by) "
        "VALUES (?, ?, ?, ?, ?, ?)", (agent_id, halt["id"], category, summary[:2000], prevention[:2000], user["id"]))
    from hair_platform import audit

    audit.record(conn, user["id"], "incident_postmortem_created", "agent_pool", agent_id,
                after={"category": category, "halt_audit_id": halt["id"]})
    conn.commit()
    return {"id": cur.lastrowid, "agent_id": agent_id, "category": category}


def list_for_agent(conn: sqlite3.Connection, agent_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id, halt_audit_id, category, summary, prevention, created_by, created_at FROM incident_postmortems "
        "WHERE agent_id = ? ORDER BY id DESC", (agent_id,))]


def missing_postmortems(conn: sqlite3.Connection, days: int = 90) -> list[dict]:
    """포스트모템이 아직 없는 킬스위치 발동 — 최근 `days`일. 관리자 인박스·분기 리뷰에 쓴다."""
    halts = conn.execute(
        "SELECT al.id AS halt_audit_id, al.subject_id AS agent_id, al.created_at, "
        "COALESCE(a.name, a.role_name) AS name "
        "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id "
        "WHERE al.action = 'agent_halted' AND al.created_at >= datetime('now', ?) "
        "ORDER BY al.id DESC", (f"-{days} days",)).fetchall()
    out = []
    for h in halts:
        if conn.execute("SELECT 1 FROM incident_postmortems WHERE halt_audit_id = ?", (h["halt_audit_id"],)).fetchone():
            continue
        out.append(dict(h))
    return out
