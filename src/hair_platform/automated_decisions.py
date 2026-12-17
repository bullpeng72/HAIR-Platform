"""자동화된 결정 — 거부·설명 요구 창구(2026-12-17, 운영 표준 PPL-05).

한국 개인정보 보호법은 완전히 자동화된 시스템으로 개인에게 중대한 영향을 미치는 결정을 하면, 그 사람이 결정을 거부하거나
설명을 요구할 수 있게 한다. 이 플랫폼에서 에이전트가 개인에 관한 결정을 확정하는 파이프라인(채용 서류 선별·신용·징계 의견 등)은
관리자가 **'자동화된 결정'으로 표시**하고, 그 결과물에 대해 누구나(대상자 본인 또는 대신 접수한 담당자) 거부·설명 요구를 넣을
수 있다.

- 접수되면 파이프라인 책임자(없으면 admin)의 인박스에 처리 기한(`RESPONSE_DAYS`일 — 법령상 기한은 사업장에서 확인)과 함께 뜬다.
- 거부(object)는 사람이 다시 판단한 결과를, 설명 요구(explain)는 결정의 주요 기준과 과정을 답으로 남긴다. 요청한 사람은 답할 수 없다.
- 결정 기록(`run_outcomes.decision_record`)에 '자동화된 결정' 여부와 접수 건이 함께 보인다.
"""

from __future__ import annotations

import sqlite3

RESPONSE_DAYS = 30
KINDS = {"object": "거부(사람이 다시 판단)", "explain": "설명 요구"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS automated_decision_templates (
    template_id INTEGER PRIMARY KEY,
    note TEXT NOT NULL DEFAULT '',
    set_by INTEGER,
    set_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS decision_objections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    deliverable_id INTEGER NOT NULL,
    template_id INTEGER,
    kind TEXT NOT NULL CHECK (kind IN ('object', 'explain')),
    reason TEXT NOT NULL DEFAULT '',
    requested_by INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered')),
    response TEXT,
    answered_by INTEGER,
    answered_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    due_at TEXT NOT NULL
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def set_flag(conn: sqlite3.Connection, actor_id: int, template_id: int, on: bool, note: str = "") -> dict:
    from hair_platform import audit

    if conn.execute("SELECT 1 FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone() is None:
        raise LookupError("template_not_found")
    if on:
        conn.execute("INSERT INTO automated_decision_templates (template_id, note, set_by) VALUES (?, ?, ?) "
                     "ON CONFLICT(template_id) DO UPDATE SET note = excluded.note, set_by = excluded.set_by, set_at = datetime('now')",
                     (template_id, (note or "").strip()[:500], actor_id))
    else:
        conn.execute("DELETE FROM automated_decision_templates WHERE template_id = ?", (template_id,))
    audit.record(conn, actor_id, "automated_decision_flag_set", "pipeline_template", template_id, after={"on": bool(on), "note": note})
    conn.commit()
    return {"template_id": template_id, "automated_decision": bool(on)}


def flagged_templates(conn: sqlite3.Connection) -> set[int]:
    try:
        return {r[0] for r in conn.execute("SELECT template_id FROM automated_decision_templates")}
    except sqlite3.OperationalError:
        return set()


def template_of(conn: sqlite3.Connection, deliverable_id: int) -> int | None:
    row = conn.execute(
        "SELECT r.pipeline_template_id FROM pipeline_run_stages s JOIN pipeline_runs r ON r.id = s.pipeline_run_id "
        "WHERE s.deliverable_id = ? LIMIT 1", (deliverable_id,)).fetchone()
    if row is None:
        row = conn.execute("SELECT r.pipeline_template_id FROM deliverables d JOIN pipeline_runs r ON r.task_id = d.task_id "
                           "WHERE d.id = ? LIMIT 1", (deliverable_id,)).fetchone()
    return row[0] if row else None


def for_deliverable(conn: sqlite3.Connection, deliverable_id: int) -> dict:
    """결정 기록에 붙이는 정보 — 자동화된 결정인지, 접수된 거부·설명 요구."""
    tid = template_of(conn, deliverable_id)
    flagged = tid is not None and tid in flagged_templates(conn)
    try:
        items = [dict(r) for r in conn.execute(
            "SELECT o.id, o.kind, o.status, o.reason, o.response, o.created_at, o.due_at, o.answered_at, "
            "u.username AS requested_by_name, a.username AS answered_by_name FROM decision_objections o "
            "LEFT JOIN users u ON u.id = o.requested_by LEFT JOIN users a ON a.id = o.answered_by "
            "WHERE o.deliverable_id = ? ORDER BY o.id", (deliverable_id,))]
    except sqlite3.OperationalError:
        items = []
    return {"automated": flagged, "template_id": tid, "objections": items}


def file(conn: sqlite3.Connection, actor_id: int, deliverable_id: int, kind: str, reason: str) -> dict:
    from hair_platform import audit

    if kind not in KINDS:
        raise ValueError("bad_objection_kind")
    if conn.execute("SELECT 1 FROM deliverables WHERE id = ?", (deliverable_id,)).fetchone() is None:
        raise LookupError("deliverable_not_found")
    tid = template_of(conn, deliverable_id)
    if tid is None or tid not in flagged_templates(conn):
        raise ValueError("not_automated_decision")
    cur = conn.execute(
        "INSERT INTO decision_objections (deliverable_id, template_id, kind, reason, requested_by, due_at) "
        "VALUES (?, ?, ?, ?, ?, datetime('now', ?))",
        (deliverable_id, tid, kind, (reason or "").strip()[:2000], actor_id, f"+{RESPONSE_DAYS} days"))
    audit.record(conn, actor_id, "decision_objection_filed", "deliverable", deliverable_id, after={"kind": kind, "objection_id": cur.lastrowid})
    conn.commit()
    due = conn.execute("SELECT due_at FROM decision_objections WHERE id = ?", (cur.lastrowid,)).fetchone()[0]
    return {"id": cur.lastrowid, "kind": kind, "status": "open", "due_at": due}


def answer(conn: sqlite3.Connection, actor_id: int, objection_id: int, response: str) -> dict:
    from hair_platform import audit

    row = conn.execute("SELECT * FROM decision_objections WHERE id = ?", (objection_id,)).fetchone()
    if row is None:
        raise LookupError("objection_not_found")
    if row["status"] != "open":
        raise ValueError("objection_already_answered")
    if row["requested_by"] == actor_id:
        raise PermissionError("self_answer_forbidden")
    text = (response or "").strip()
    if len(text) < 10:
        raise ValueError("objection_response_too_short")
    conn.execute("UPDATE decision_objections SET status = 'answered', response = ?, answered_by = ?, answered_at = datetime('now') "
                 "WHERE id = ?", (text[:4000], actor_id, objection_id))
    audit.record(conn, actor_id, "decision_objection_answered", "deliverable", row["deliverable_id"],
                 after={"objection_id": objection_id, "kind": row["kind"]})
    conn.commit()
    return {"id": objection_id, "status": "answered"}


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """열린 접수 건 — 파이프라인 책임자에게, 책임자가 없거나 비활성이면 admin에게. 요청한 사람 본인에게는 띄우지 않는다."""
    if role not in ("admin", "manager"):
        return []
    try:
        rows = conn.execute(
            "SELECT o.id, o.deliverable_id, o.kind, o.reason, o.requested_by, o.created_at, o.due_at, "
            "o.due_at < datetime('now') AS overdue, t.name AS template_name, t.owner_id, "
            "(SELECT is_active FROM users WHERE id = t.owner_id) AS owner_active "
            "FROM decision_objections o LEFT JOIN pipeline_templates t ON t.id = o.template_id "
            "WHERE o.status = 'open' ORDER BY o.due_at").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        if r["requested_by"] == user_id:
            continue
        mine = r["owner_id"] == user_id or (role == "admin" and (r["owner_id"] is None or not r["owner_active"]))
        if mine:
            out.append({"type": "decision_objection", "objection_id": r["id"], "deliverable_id": r["deliverable_id"],
                        "kind": r["kind"], "kind_label": KINDS[r["kind"]], "reason": r["reason"], "template_name": r["template_name"],
                        "created_at": r["created_at"], "due_at": r["due_at"], "overdue": bool(r["overdue"])})
    return out
