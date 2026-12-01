"""회사 지식의 검토 주기(2026-12-01, AI Native Phase O — 1번).

지식 베이스 문서에 책임자도 검토일도 없어, 바뀐 규정·지난 가격표가 언제까지나 AI 답의 근거로 쓰였다. 문서마다 검토 주기(기본
180일)와 책임자(기본 올린 사람)를 두고:

- 검토 기한이 지나면 책임자 인박스에 "검토할 때가 된 지식"이 뜬다 → **검토함**을 누르면 다음 기한이 새로 시작된다.
- AI가 그 문서를 근거로 쓸 때 출처 옆에 "⚠️ 검토 기한 지남(마지막 검토 날짜)"를 붙이고, 그 내용이 지금도 맞는지 확인하라고
  답에 밝히게 한다. 검색에서 빼지는 않는다(지난 문서라도 없는 것보다 낫고, 빼면 왜 못 찾는지 알 수 없다).
- 주기 0 = 검토하지 않는 문서(예: 변하지 않는 역사 자료).
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

DEFAULT_DAYS = 180
ALLOWED_DAYS = (0, 30, 90, 180, 365)


def ensure_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
    for col, decl in (("review_owner_id", "INTEGER"), ("review_every_days", f"INTEGER NOT NULL DEFAULT {DEFAULT_DAYS}"),
                      ("reviewed_at", "TEXT")):
        if col not in cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {col} {decl}")  # noqa: S608 — 고정 이름


def _parse(v: str | None) -> datetime | None:
    if not v:
        return None
    try:
        return datetime.strptime(str(v)[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def status(row) -> dict:
    """문서 한 건의 검토 상태 — {last_reviewed, due_on, stale}. 주기 0이면 기한 없음."""
    keys = row.keys()
    days = row["review_every_days"] if "review_every_days" in keys and row["review_every_days"] is not None else DEFAULT_DAYS
    last = _parse(row["reviewed_at"] if "reviewed_at" in keys else None) or _parse(row["created_at"])
    if not days or last is None:
        return {"last_reviewed": last.strftime("%Y-%m-%d") if last else None, "due_on": None, "stale": False, "every_days": days}
    due = last + timedelta(days=days)
    return {"last_reviewed": last.strftime("%Y-%m-%d"), "due_on": due.strftime("%Y-%m-%d"),
            "stale": datetime.now(timezone.utc) >= due, "every_days": days}


def stale_documents(conn: sqlite3.Connection) -> list[dict]:
    try:
        rows = conn.execute("SELECT * FROM documents").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        st = status(r)
        if st["stale"]:
            out.append({"document_id": r["id"], "filename": r["filename"], "owner_id": r["review_owner_id"] or r["uploaded_by"], **st})
    return out


def _doc(conn: sqlite3.Connection, document_id: int):
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (document_id,)).fetchone()
    if row is None:
        raise LookupError("document_not_found")
    return row


def mark_reviewed(conn: sqlite3.Connection, actor_id: int, document_id: int) -> dict:
    from hair_platform import audit

    _doc(conn, document_id)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    conn.execute("UPDATE documents SET reviewed_at = ? WHERE id = ?", (now, document_id))
    audit.record(conn, actor_id, "document_reviewed", "documents", document_id, after={"reviewed_at": now})
    conn.commit()
    return status(_doc(conn, document_id))


def set_cycle(conn: sqlite3.Connection, actor_id: int, document_id: int, days: int, owner_id: int | None = None) -> dict:
    from hair_platform import audit

    row = _doc(conn, document_id)
    if days not in ALLOWED_DAYS:
        raise ValueError("invalid_review_cycle")
    if owner_id is not None and not conn.execute(
            "SELECT 1 FROM users WHERE id = ? AND is_active = 1 AND role IN ('admin', 'manager')", (owner_id,)).fetchone():
        raise ValueError("invalid_review_owner")
    conn.execute("UPDATE documents SET review_every_days = ?, review_owner_id = COALESCE(?, review_owner_id) WHERE id = ?",
                 (days, owner_id, document_id))
    audit.record(conn, actor_id, "document_review_cycle_set", "documents", document_id,
                 before={"review_every_days": row["review_every_days"]}, after={"review_every_days": days, "owner_id": owner_id})
    conn.commit()
    return status(_doc(conn, document_id))


def label_for_chunk(conn: sqlite3.Connection, hit: dict) -> str:
    """검색 결과 한 건의 출처 옆 표시 — 검토 기한이 지난 문서면 경고, 아니면 빈 문자열."""
    doc_id = hit.get("source_document_id")
    if not doc_id:
        return ""
    try:
        row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    except sqlite3.OperationalError:
        return ""
    if row is None:
        return ""
    st = status(row)
    return f" · ⚠️ 검토 기한 지남(마지막 검토 {st['last_reviewed']}) — 지금도 맞는지 확인 필요" if st["stale"] else ""


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    """책임자(없으면 올린 사람)에게 검토할 때가 된 문서 묶음. admin은 책임자가 없거나 비활성인 문서도 받는다."""
    if role not in ("admin", "manager"):
        return []
    stale = stale_documents(conn)
    if not stale:
        return []
    active = {r[0] for r in conn.execute("SELECT id FROM users WHERE is_active = 1 AND role IN ('admin', 'manager')")}
    mine = [d for d in stale if d["owner_id"] == user_id or (role == "admin" and d["owner_id"] not in active)]
    if not mine:
        return []
    return [{"type": "knowledge_review_due", "documents": mine[:20], "count": len(mine)}]
