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
    conn.executescript(STEP_SCHEMA)  # 사고 대응 다섯 단계(LCY-10, 2026-12-17)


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


# ================================================================== 사고 대응 다섯 단계(2026-12-17, 운영 표준 LCY-10)
# 고객이나 외부에 영향이 닿은 사고는 정지·보존 → 영향 범위 산정 → 고객 시정 → 신고 의무 확인 → 원인 분류와 재인증
# 순서로 처리하고, 각 단계의 담당자를 사고 전에 정해 둔다(사고 대응 역할표). 킬스위치 발동(감사 기록 한 줄)이 사고 한 건이다.
# - 정지·보존: 킬스위치 기록이 남은 순간 끝난다(감사 기록은 지우지 않는다 — 보존은 법적 증거 패키지로 묶는다).
# - 영향 범위: 정지 전 `IMPACT_DAYS`일 동안 이 에이전트가 쓰고 사람이 승인한(밖으로 나갔을 수 있는) 결과물을 자동으로 뽑고,
#   담당자가 확인 메모를 남긴다. 백서 기준값 — 1차 산정 24시간 이내(`SCOPE_HOURS`).
# - 고객 시정·신고 의무 확인: 사람이 메모를 남겨 끝낸다(신고 대상이 아니면 그 판단을 적는다).
# - 원인 분류·재인증: 포스트모템(다섯 함정 분류·재발 방지)이 있으면 끝난다.
STEPS: list[tuple[str, str]] = [("contain", "정지·보존"), ("scope", "영향 범위 산정"), ("remedy", "고객 시정"),
                                ("report", "신고 의무 확인"), ("cause", "원인 분류·재인증")]
_HUMAN_STEPS = ("scope", "remedy", "report")
IMPACT_DAYS = 30
SCOPE_HOURS = 24
OPEN_DAYS = 90

STEP_SCHEMA = """
CREATE TABLE IF NOT EXISTS incident_steps (
    halt_audit_id INTEGER NOT NULL,
    step TEXT NOT NULL,
    note TEXT NOT NULL,
    done_by INTEGER NOT NULL,
    done_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (halt_audit_id, step)
);
CREATE TABLE IF NOT EXISTS incident_roles (
    step TEXT PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def _ensure_steps(conn: sqlite3.Connection) -> None:
    conn.executescript(STEP_SCHEMA)


def roles(conn: sqlite3.Connection) -> dict[str, int | None]:
    _ensure_steps(conn)
    got = {r[0]: r[1] for r in conn.execute("SELECT step, user_id FROM incident_roles")}
    return {k: got.get(k) for k, _ in STEPS}


def set_roles(conn: sqlite3.Connection, user: sqlite3.Row, assignment: dict) -> dict:
    """사고 대응 역할표 — 관리자가 미리 정한다. 값이 없으면 그 단계는 관리자 모두가 맡는다."""
    from hair_platform import audit

    if user["role"] != "admin":
        raise PermissionError("사고 대응 역할표는 관리자가 정합니다")
    _ensure_steps(conn)
    before = roles(conn)
    for step, uid in assignment.items():
        if step not in dict(STEPS):
            raise ValueError("incident_step_unknown")
        if uid is not None and conn.execute("SELECT 1 FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'",
                                            (uid,)).fetchone() is None:
            raise ValueError("담당자는 쓰는 중인 계정(열람자 제외)이어야 합니다")
        conn.execute("INSERT INTO incident_roles (step, user_id, updated_by) VALUES (?, ?, ?) ON CONFLICT(step) DO UPDATE SET "
                     "user_id = excluded.user_id, updated_by = excluded.updated_by, updated_at = datetime('now')", (step, uid, user["id"]))
    after = roles(conn)
    audit.record(conn, user["id"], "incident_roles_set", "incident_roles", None, before=before, after=after)
    conn.commit()
    return after


def _halt(conn: sqlite3.Connection, halt_audit_id: int):
    row = conn.execute("SELECT al.id, al.subject_id AS agent_id, al.created_at, al.after_value, COALESCE(a.name, a.role_name) AS name "
                       "FROM audit_log al JOIN agent_pool a ON a.id = al.subject_id WHERE al.id = ? AND al.action = 'agent_halted'",
                       (halt_audit_id,)).fetchone()
    if row is None:
        raise LookupError("incident_not_found")
    return row


def impact(conn: sqlite3.Connection, agent_id: int, halted_at: str) -> list[dict]:
    """정지 전 `IMPACT_DAYS`일 — 이 에이전트가 쓰고 사람이 승인한 결과물(밖으로 나갔을 수 있는 것)."""
    return [dict(r) for r in conn.execute(
        "SELECT d.id AS deliverable_id, d.task_id, d.created_at, t.role_name FROM deliverables d JOIN tasks t ON t.id = d.task_id "
        "WHERE d.author_type = 'agent' AND d.author_id = ? AND d.status = 'approved' AND d.created_at <= ? "
        "AND d.created_at >= datetime(?, ?) ORDER BY d.id DESC LIMIT 200", (agent_id, halted_at, halted_at, f"-{IMPACT_DAYS} days"))]


def progress(conn: sqlite3.Connection, halt_audit_id: int) -> dict:
    _ensure_steps(conn)
    h = _halt(conn, halt_audit_id)
    done = {r["step"]: dict(r) for r in conn.execute(
        "SELECT s.step, s.note, s.done_at, u.username AS done_by_name FROM incident_steps s LEFT JOIN users u ON u.id = s.done_by "
        "WHERE s.halt_audit_id = ?", (halt_audit_id,))}
    pm = conn.execute("SELECT category, created_at FROM incident_postmortems WHERE halt_audit_id = ? ORDER BY id LIMIT 1",
                      (halt_audit_id,)).fetchone()
    owners = roles(conn)
    steps = []
    for key, label in STEPS:
        if key == "contain":
            st = {"done": True, "note": "킬스위치 발동·기록 보존", "done_at": h["created_at"], "done_by_name": None}
        elif key == "cause":
            st = {"done": pm is not None, "note": f"포스트모템 — {pm['category']}" if pm else None,
                  "done_at": pm["created_at"] if pm else None, "done_by_name": None}
        else:
            d = done.get(key)
            st = {"done": d is not None, "note": d and d["note"], "done_at": d and d["done_at"], "done_by_name": d and d["done_by_name"]}
        steps.append({"key": key, "label": label, "owner_user_id": owners.get(key), **st})
    nxt = next((s for s in steps if not s["done"]), None)
    scope_late = not steps[1]["done"] and conn.execute("SELECT datetime(?, ?) < datetime('now')",
                                                       (h["created_at"], f"+{SCOPE_HOURS} hours")).fetchone()[0] == 1
    return {"halt_audit_id": h["id"], "agent_id": h["agent_id"], "name": h["name"], "halted_at": h["created_at"],
            "steps": steps, "next": nxt and nxt["key"], "scope_overdue": bool(scope_late),
            "impact": impact(conn, h["agent_id"], h["created_at"])}


def complete_step(conn: sqlite3.Connection, user: sqlite3.Row, halt_audit_id: int, step: str, note: str) -> dict:
    """사람이 끝내는 단계(영향 범위·고객 시정·신고 의무 확인) — 순서대로, 그 단계 담당자나 관리자·매니저가, 메모와 함께."""
    from hair_platform import audit

    if step not in _HUMAN_STEPS:
        raise ValueError("이 단계는 직접 완료하지 않습니다(정지·보존은 자동, 원인 분류는 포스트모템으로)")
    p = progress(conn, halt_audit_id)
    s = next(x for x in p["steps"] if x["key"] == step)
    if user["role"] not in ("admin", "manager") and s["owner_user_id"] != user["id"]:
        raise PermissionError("이 단계의 담당자나 관리자·매니저가 완료합니다")
    if s["done"]:
        raise ValueError("이미 끝난 단계입니다")
    if p["next"] != step:
        raise ValueError(f"순서대로 진행합니다 — 먼저 '{dict(STEPS)[p['next']]}'를 끝내세요")
    if not note.strip():
        raise ValueError("무엇을 확인·조치했는지 적으세요")
    conn.execute("INSERT INTO incident_steps (halt_audit_id, step, note, done_by) VALUES (?, ?, ?, ?)",
                 (halt_audit_id, step, note.strip()[:2000], user["id"]))
    audit.record(conn, user["id"], "incident_step_completed", "agent_pool", p["agent_id"],
                 after={"halt_audit_id": halt_audit_id, "step": step, **({"impact": len(p["impact"])} if step == "scope" else {})})
    conn.commit()
    return progress(conn, halt_audit_id)


def open_incidents(conn: sqlite3.Connection, days: int = OPEN_DAYS) -> list[dict]:
    """다섯 단계가 다 끝나지 않은 최근 사고."""
    ids = [r[0] for r in conn.execute("SELECT id FROM audit_log WHERE action = 'agent_halted' AND subject_type = 'agent_pool' "
                                      "AND created_at >= datetime('now', ?) ORDER BY id DESC", (f"-{days} days",))]
    out = []
    for i in ids:
        try:
            p = progress(conn, i)
        except LookupError:
            continue
        if p["next"]:
            out.append(p)
    return out


def inbox_items(conn: sqlite3.Connection, role: str, user_id: int | None) -> list[dict]:
    """다음 단계의 담당자에게(담당자를 정하지 않은 단계는 관리자에게). 원인 분류 단계는 포스트모템 카드가 따로 있다."""
    out = []
    for p in open_incidents(conn):
        if p["next"] == "cause":
            continue
        owner = next(s["owner_user_id"] for s in p["steps"] if s["key"] == p["next"])
        if (owner is not None and owner == user_id) or (owner is None and role == "admin"):
            out.append({"type": "incident_step_due", "halt_audit_id": p["halt_audit_id"], "agent_id": p["agent_id"], "name": p["name"],
                        "step": p["next"], "step_label": dict(STEPS)[p["next"]], "halted_at": p["halted_at"],
                        "impact": len(p["impact"]), "scope_overdue": p["scope_overdue"]})
    return out
