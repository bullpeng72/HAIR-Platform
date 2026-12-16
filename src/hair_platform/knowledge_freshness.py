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


# ================================================================== 지식 3단 티어(1.3)·장기 승급 2인 확인(3.3, 2026-12-16)
# 백서 Ch08 — 단기(프로젝트 직후)→중기(2주 승급)→장기(분기 리뷰 승급). 계획서는 `knowledge_candidates`(등록 전 임시
# 후보, 결정되면 버려짐)를 지목했지만, 수명이 긴 건 `documents`라 그 테이블에 얹는다(schema_versions.py v24 참고).
# 단기→중기는 저위험이라 한 사람 확인으로 충분하지만, 장기 승급은 거짓 조직기억을 막기 위해(Ch08) 지식관리책임자 +
# 현업 전문가, 독립된 두 사람의 확인이 필요하다 — "자기요청승인금지"와 같은 자기 확인 금지도 그대로 적용한다.
TIER_LABELS = {"short": "단기", "medium": "중기", "long": "장기"}
TIER_MEDIUM_DAYS = 14
TIER_LONG_DAYS = 90


def tier_status(row) -> dict:
    keys = row.keys()
    tier = row["tier"] if "tier" in keys and row["tier"] else "short"
    at = (_parse(row["tier_promoted_at"]) if "tier_promoted_at" in keys else None) or _parse(row["created_at"])
    due_days = {"short": TIER_MEDIUM_DAYS, "medium": TIER_LONG_DAYS}.get(tier)
    due = at + timedelta(days=due_days) if at and due_days else None
    return {
        "tier": tier, "tier_label": TIER_LABELS.get(tier, tier),
        "promoted_at": at.strftime("%Y-%m-%d") if at else None,
        "next_tier": {"short": "medium", "medium": "long"}.get(tier),
        "due_on": due.strftime("%Y-%m-%d") if due else None,
        "promotion_due": bool(due and datetime.now(timezone.utc) >= due),
        "pending_confirm_by": row["tier_pending_confirm_by"] if "tier_pending_confirm_by" in keys else None,
    }


def tier_promotion_due(conn: sqlite3.Connection) -> list[dict]:
    try:
        rows = conn.execute("SELECT * FROM documents WHERE tier IN ('short', 'medium')").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        st = tier_status(r)
        if st["promotion_due"]:
            out.append({"document_id": r["id"], "filename": r["filename"], "owner_id": r["review_owner_id"] or r["uploaded_by"], **st})
    return out


def promote_to_medium(conn: sqlite3.Connection, actor_id: int, document_id: int) -> dict:
    """단기 → 중기(1.3) — 한 사람 확인으로 충분하다(저위험)."""
    from hair_platform import audit

    row = _doc(conn, document_id)
    if tier_status(row)["tier"] != "short":
        raise ValueError("already_past_short_tier")
    conn.execute("UPDATE documents SET tier = 'medium', tier_promoted_at = datetime('now') WHERE id = ?", (document_id,))
    audit.record(conn, actor_id, "document_tier_promoted", "documents", document_id, before={"tier": "short"}, after={"tier": "medium"})
    conn.commit()
    return tier_status(_doc(conn, document_id))


def confirm_long_tier(conn: sqlite3.Connection, actor_id: int, document_id: int) -> dict:
    """중기 → 장기(1.3) — 지식관리책임자 + 현업 전문가, 독립된 두 사람의 확인(3.3). 첫 확인은 대기만, 다른 사람이
    두 번째로 확인해야 승급된다. 같은 사람이 두 번 확인할 수 없다(자기요청승인금지와 같은 원칙).

    거짓 조직기억 방지(section 6, 2026-12-16) — 이 문서가 파이프라인 후보에서 왔다면(사람이 직접 쓴 문서는
    해당 없음), 서로 다른 프로젝트에서 같은 패턴이 최소 `knowledge_candidates.MIN_INDEPENDENT_PROJECTS`건
    확인돼야 한다. 사람 둘의 확인과는 별개 조건 — 사람 확인은 "믿을 만한 사람이 봤다"는 것이고, 이건 "우연히
    한 프로젝트에서만 통했던 게 아니다"는 것이다."""
    from hair_platform import audit, knowledge_candidates

    row = _doc(conn, document_id)
    if row["tier"] != "medium":
        raise ValueError("not_in_medium_tier")
    origins = knowledge_candidates.origin_template_ids(conn, document_id)
    if origins:
        projects = knowledge_candidates.independent_project_confirmations(conn, document_id)
        if len(projects) < knowledge_candidates.MIN_INDEPENDENT_PROJECTS:
            raise ValueError(f"needs_independent_project_confirmation:{len(projects)}/{knowledge_candidates.MIN_INDEPENDENT_PROJECTS}")
    pending = row["tier_pending_confirm_by"]
    if pending is None:
        conn.execute("UPDATE documents SET tier_pending_confirm_by = ? WHERE id = ?", (actor_id, document_id))
        audit.record(conn, actor_id, "document_tier_confirmed", "documents", document_id, after={"confirmed_by": actor_id})
        conn.commit()
        return {"document_id": document_id, "tier": "medium", "confirmed": 1, "need": 2}
    if pending == actor_id:
        raise ValueError("same_person_cannot_confirm_twice")
    conn.execute("UPDATE documents SET tier = 'long', tier_promoted_at = datetime('now'), tier_pending_confirm_by = NULL WHERE id = ?",
                 (document_id,))
    audit.record(conn, actor_id, "document_tier_promoted", "documents", document_id,
                 before={"tier": "medium"}, after={"tier": "long", "confirmed_by": [pending, actor_id]})
    conn.commit()
    return tier_status(_doc(conn, document_id))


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
    """책임자(없으면 올린 사람)에게 검토할 때가 된 문서·티어 승급 검토할 문서 묶음. admin은 책임자가 없거나
    비활성인 문서도 받는다."""
    if role not in ("admin", "manager"):
        return []
    active = {r[0] for r in conn.execute("SELECT id FROM users WHERE is_active = 1 AND role IN ('admin', 'manager')")}
    out = []
    stale = stale_documents(conn)
    mine = [d for d in stale if d["owner_id"] == user_id or (role == "admin" and d["owner_id"] not in active)]
    if mine:
        out.append({"type": "knowledge_review_due", "documents": mine[:20], "count": len(mine)})
    due = tier_promotion_due(conn)
    mine_tier = [d for d in due if d["owner_id"] == user_id or (role == "admin" and d["owner_id"] not in active)]
    if mine_tier:
        out.append({"type": "knowledge_tier_promotion_due", "documents": mine_tier[:20], "count": len(mine_tier)})
    return out
