"""회사 지식의 검토 주기(2026-12-01, AI Native Phase O — 1번).

지식 베이스 문서에 책임자도 검토일도 없어, 바뀐 규정·지난 가격표가 언제까지나 AI 답의 근거로 쓰였다. 문서마다 검토 주기(기본
180일)와 책임자(기본 올린 사람)를 두고:

- 검토 기한이 지나면 책임자 인박스에 "검토할 때가 된 지식"이 뜬다 → **검토함**을 누르면 다음 기한이 새로 시작된다.
- AI가 그 문서를 근거로 쓸 때 출처 옆에 "⚠️ 검토 기한 지남(마지막 검토 날짜)"를 붙이고, 그 내용이 지금도 맞는지 확인하라고
  답에 밝히게 한다. 검색에서 빼지는 않는다(지난 문서라도 없는 것보다 낫고, 빼면 왜 못 찾는지 알 수 없다).
- 주기 0 = 검토하지 않는 문서(예: 변하지 않는 역사 자료).
"""

from __future__ import annotations

import json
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
    conn.execute("UPDATE documents SET reviewed_at = ?, last_verified_by = ? WHERE id = ?", (now, actor_id, document_id))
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


def set_source(conn: sqlite3.Connection, actor_id: int, document_id: int, source_ref: str) -> dict:
    """원문 출처(2026-12-17, KNW-01) — URL·문서 번호·담당 부서 등. 500자까지, 비우면 지운다."""
    from hair_platform import audit

    row = _doc(conn, document_id)
    value = (source_ref or "").strip()[:500] or None
    conn.execute("UPDATE documents SET source_ref = ? WHERE id = ?", (value, document_id))
    audit.record(conn, actor_id, "document_source_set", "documents", document_id,
                 before={"source_ref": row["source_ref"] if "source_ref" in row.keys() else None}, after={"source_ref": value})
    conn.commit()
    return {"document_id": document_id, "source_ref": value}


# ---------------------------------------------------------------- 티어별 보존기한(2026-12-17, 운영 표준 KNW-06)
# 단기·중기 지식은 정한 기한이 지나면 지운다(만료 처리 — 지식 조각까지). 장기 지식은 지우지 않고 재검토만 요청한다(조직의
# 기억이라 사람이 판단한다). 기한을 정하지 않은 티어(기본값 — 아무것도 정하지 않은 상태)는 아무것도 하지 않는다. 사업장 법역의
# 보존 기준(개인정보 보존기간 등)을 확인했다는 메모를 함께 남긴다 — 기한은 그 기준에 맞춰 정한다.
RETENTION_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_retention (
    tier TEXT PRIMARY KEY,
    days INTEGER,
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS knowledge_retention_note (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    jurisdiction_note TEXT NOT NULL DEFAULT '',
    leaver_policy TEXT NOT NULL DEFAULT 'review',
    updated_by INTEGER,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def retention_policy(conn: sqlite3.Connection) -> dict:
    conn.executescript(RETENTION_SCHEMA)
    days = {r[0]: r[1] for r in conn.execute("SELECT tier, days FROM knowledge_retention")}
    note = conn.execute("SELECT jurisdiction_note, leaver_policy FROM knowledge_retention_note WHERE id = 1").fetchone()
    return {"days": {t: days.get(t) for t in ("short", "medium", "long")}, "jurisdiction_note": note[0] if note else "",
            "leaver_policy": note[1] if note else "review"}


def set_retention_policy(conn: sqlite3.Connection, actor_id: int, days: dict, jurisdiction_note: str,
                         leaver_policy: str | None = None) -> dict:
    from hair_platform import audit

    before = retention_policy(conn)
    leaver = leaver_policy or before["leaver_policy"]
    if leaver not in LEAVER_POLICIES:
        raise ValueError("bad_leaver_policy")
    clean = {}
    for tier in ("short", "medium", "long"):
        v = days.get(tier, before["days"][tier])
        if v in (None, ""):
            clean[tier] = None
            continue
        v = int(v)
        if not 7 <= v <= 3650 * 2:
            raise ValueError("보존기한은 7일~20년 사이로 정하세요")
        clean[tier] = v
    if any(v for t, v in clean.items() if v != before["days"][t]) and not (jurisdiction_note or "").strip():
        raise ValueError("보존기한을 정하려면 사업장 법역의 보존 기준을 확인한 내용을 적으세요(KNW-06)")
    for tier, v in clean.items():
        conn.execute("INSERT INTO knowledge_retention (tier, days, updated_by) VALUES (?, ?, ?) ON CONFLICT(tier) DO UPDATE SET "
                     "days = excluded.days, updated_by = excluded.updated_by, updated_at = datetime('now')", (tier, v, actor_id))
    conn.execute("INSERT INTO knowledge_retention_note (id, jurisdiction_note, leaver_policy, updated_by) VALUES (1, ?, ?, ?) "
                 "ON CONFLICT(id) DO UPDATE SET jurisdiction_note = excluded.jurisdiction_note, leaver_policy = excluded.leaver_policy, "
                 "updated_by = excluded.updated_by, updated_at = datetime('now')",
                 ((jurisdiction_note or "").strip()[:1000], leaver, actor_id))
    after = retention_policy(conn)
    audit.record(conn, actor_id, "knowledge_retention_set", "knowledge_retention", None, before=before, after=after)
    conn.commit()
    return after


def retention_due(conn: sqlite3.Connection) -> list[dict]:
    """보존기한이 지난 지식 — 티어에 머문 시점(승급 시각, 없으면 등록 시각)부터 센다."""
    policy = retention_policy(conn)["days"]
    if not any(policy.values()):
        return []
    out = []
    for r in conn.execute("SELECT * FROM documents").fetchall():
        tier = r["tier"] if "tier" in r.keys() and r["tier"] else "short"
        days = policy.get(tier)
        if not days:
            continue
        since = (_parse(r["tier_promoted_at"]) if "tier_promoted_at" in r.keys() else None) or _parse(r["created_at"])
        if tier == "long":  # 장기는 지우지 않고 재검토 — "검토함"을 누르면 그때부터 다시 센다
            reviewed = _parse(r["reviewed_at"])
            since = max(x for x in (since, reviewed) if x) if (since or reviewed) else None
        if since and datetime.now(timezone.utc) >= since + timedelta(days=days):
            out.append({"document_id": r["id"], "filename": r["filename"], "tier": tier, "since": since.strftime("%Y-%m-%d"),
                        "days": days, "owner_id": r["review_owner_id"] or r["uploaded_by"],
                        "action": "review" if tier == "long" else "expire"})
    return out


def apply_retention(conn: sqlite3.Connection) -> dict:
    """기한이 지난 단기·중기 지식은 지우고(지식 조각까지), 장기 지식은 재검토 요청만 남긴다(인박스 — `retention_due`)."""
    due = retention_due(conn)
    admin = conn.execute("SELECT id FROM users WHERE role = 'admin' AND is_active = 1 ORDER BY id LIMIT 1").fetchone()
    expired = []
    for d in due:
        if d["action"] == "expire" and admin is not None:
            _remove_document(conn, admin[0], d["document_id"])
            expired.append(d["document_id"])
    if expired and admin is not None:
        from hair_platform import audit

        audit.record(conn, admin[0], "knowledge_retention_expired", "documents", None, after={"document_ids": expired})
        conn.commit()
    return {"expired": expired, "review": [d["document_id"] for d in due if d["action"] == "review"]}


def _remove_document(conn: sqlite3.Connection, actor_id: int, document_id: int) -> None:
    """`documents.delete_document`와 같은 정리(제출 건 끊기·조각·문서) — 그 모듈이 이 모듈을 불러 순환을 피해 여기 둔다."""
    from hair_platform import audit

    conn.execute("UPDATE knowledge_submissions SET status = 'removed', document_id = NULL WHERE document_id = ?", (document_id,))
    conn.execute("DELETE FROM knowledge_chunks WHERE source_document_id = ?", (document_id,))
    conn.execute("DELETE FROM documents WHERE id = ?", (document_id,))

    from hair_platform import ontology  # 지연 import(선택 설치) — 지식 라이프사이클 연동(2026-12-20)

    ontology.purge_document(conn, document_id)

    audit.record(conn, actor_id, "document_deleted", "documents", document_id)


# ---------------------------------------------------------------- 제출자 퇴사 시 지식 처리(2026-12-17, 운영 표준 KNW-07)
# 사람이 남긴 지식은 그 사람이 떠나도 남을 수 있다 — 조직이 미리 정한 기준대로 처리한다: keep(그대로 둠)·review(책임자를 비우고
# 바로 검토 대상으로 — admin 인박스에 뜬다, 기본)·delete(지운다). 계정 비활성화·퇴사 발령 때 돈다.
LEAVER_POLICIES = {"keep": "그대로 유지", "review": "재검토 요청", "delete": "삭제"}


def apply_leaver_policy(conn: sqlite3.Connection, actor_id: int, user_id: int) -> dict:
    from hair_platform import audit

    try:
        policy = retention_policy(conn)["leaver_policy"]
    except sqlite3.OperationalError:
        return {"policy": None, "documents": []}
    ids = [r[0] for r in conn.execute(
        "SELECT d.id FROM documents d LEFT JOIN knowledge_submissions s ON s.id = d.submission_id "
        "WHERE d.uploaded_by = ? OR s.submitted_by = ?", (user_id, user_id))]
    if not ids or policy == "keep":
        return {"policy": policy, "documents": ids if policy == "keep" else []}
    for did in ids:
        if policy == "delete":
            _remove_document(conn, actor_id, did)
        else:
            conn.execute("UPDATE documents SET review_owner_id = NULL, reviewed_at = '1970-01-01 00:00:00', "
                         "review_every_days = CASE WHEN review_every_days = 0 THEN ? ELSE review_every_days END WHERE id = ?",
                         (DEFAULT_DAYS, did))
    audit.record(conn, actor_id, "knowledge_leaver_policy_applied", "user", user_id, after={"policy": policy, "documents": ids})
    return {"policy": policy, "documents": ids}


# ---------------------------------------------------------------- 지식 네 지표(2026-12-17, 운영 표준 KNW-04)
METRIC_DAYS = 90


def metrics(conn: sqlite3.Connection, days: int = METRIC_DAYS) -> dict:
    """지식 관리가 실제로 효과를 내는지 보는 네 지표. 모두 모델을 부르지 않는 셈이다.

    - 반복률: 최근 대화 첫 요청·업무 요청 가운데 비슷한 요청이 3건 이상 모인 묶음에 든 비율(`automation_candidates` 셈법) — 같은
      질문이 되풀이되면 지식이 그 답을 담고 있지 못하다는 신호.
    - 인용 정확도: 결과물 평가의 근거 대조(인용 문장·숫자)에서 근거로 확인된 비율.
    - 만료 지식 비율: 검토 기한이 지난 문서 / 검토하는 문서.
    - 인수인계 리드타임: 떠난 사람의 지식이 재검토 대상이 된 때부터 실제로 다시 검토될 때까지(일, 중앙값)와 아직 남은 건수.
    """
    import json
    import statistics

    from hair_platform import automation_candidates

    # 반복률
    try:
        items = automation_candidates._items(conn)
        clusters = automation_candidates._cluster(items)
        repeated = sum(len(c) for c in clusters if len(c) >= 3)
        repeat = {"requests": len(items), "repeated": repeated,
                  "rate": round(repeated / len(items), 3) if items else None}
    except sqlite3.OperationalError:
        repeat = {"requests": 0, "repeated": 0, "rate": None}
    # 인용 정확도
    checked = supported = 0
    for (raw,) in conn.execute("SELECT gate_scores FROM agent_evaluations WHERE evaluated_at >= datetime('now', ?)", (f"-{int(days)} days",)):
        try:
            scores = json.loads(raw or "{}")
        except ValueError:
            continue
        for key in ("quote_grounding", "numeric_grounding"):
            g = scores.get(key) if isinstance(scores, dict) else None
            if isinstance(g, dict) and not g.get("not_measured") and isinstance(g.get("checked"), int):
                checked += g["checked"]
                supported += max(0, g["checked"] - len(g.get("unsupported") or []))
    citation = {"checked": checked, "supported": supported, "rate": round(supported / checked, 3) if checked else None}
    # 만료 지식 비율
    rows = conn.execute("SELECT * FROM documents").fetchall()
    reviewed = [r for r in rows if status(r)["every_days"]]
    stale = sum(1 for r in reviewed if status(r)["stale"])
    expiry = {"documents": len(reviewed), "stale": stale, "rate": round(stale / len(reviewed), 3) if reviewed else None}
    # 인수인계 리드타임
    leads: list[float] = []
    pending = 0
    for a in conn.execute("SELECT created_at, after_value FROM audit_log WHERE action = 'knowledge_leaver_policy_applied' "
                          "AND created_at >= datetime('now', ?)", (f"-{int(days)} days",)):
        try:
            after = json.loads(a["after_value"] or "{}")
        except ValueError:
            continue
        if after.get("policy") != "review":
            continue
        start = _parse(a["created_at"])
        for did in after.get("documents") or []:
            d = conn.execute("SELECT reviewed_at FROM documents WHERE id = ?", (did,)).fetchone()
            if d is None:
                continue
            done = _parse(d["reviewed_at"])
            if done and start and done >= start:
                leads.append((done - start).total_seconds() / 86400)
            else:
                pending += 1
    handover = {"done": len(leads), "pending": pending,
                "median_days": round(statistics.median(leads), 1) if leads else None}
    return {"days": days, "repeat": repeat, "citation": citation, "expiry": expiry, "handover": handover}


# ================================================================== 지식 3단 티어(1.3)·장기 승급 2인 확인(3.3, 2026-12-16)
# 백서 Ch08 — 단기(프로젝트 직후)→중기(2주 승급)→장기(분기 리뷰 승급). 계획서는 `knowledge_candidates`(등록 전 임시
# 후보, 결정되면 버려짐)를 지목했지만, 수명이 긴 건 `documents`라 그 테이블에 얹는다(schema_versions.py v24 참고).
# 단기→중기는 저위험이라 한 사람 확인으로 충분하지만, 장기 승급은 거짓 조직기억을 막기 위해(Ch08) 지식관리책임자 +
# 현업 전문가, 독립된 두 사람의 확인이 필요하다 — "자기요청승인금지"와 같은 자기 확인 금지도 그대로 적용한다.
#
# 1인·2인 조직 예외(2026-12-28, `agent_ownership.py`의 ACC-07과 같은 원칙) — 확인할 수 있는 admin·manager가
# 본인뿐이면 영구히 승급을 못 하게 막지 않는다. 이유를 적고 `SELF_RECHECK_HOURS`시간 뒤 본인이 근거를 다시 읽고
# 확인하면 승급된다(그사이 다른 admin·manager가 생기면 그 사람이 바로 두 번째 확인을 할 수 있다). 거짓 조직기억
# 방지가 목적이라 "두 사람이 봤다"는 보장은 약해지지만, "아무도 다시 안 본 채 그대로 굳는다"보다는 낫다 — 그리고
# `tier_self_recheck_exceptions()`로 사후에 다시 볼 수 있게 남긴다(ACC-07의 "분기 리뷰"와 같은 원칙).
TIER_LABELS = {"short": "단기", "medium": "중기", "long": "장기"}
TIER_MEDIUM_DAYS = 14
TIER_LONG_DAYS = 90
SELF_RECHECK_HOURS = 24
TIER_SELF_RECHECK = "document_tier_self_recheck_requested"


def _other_tier_confirmers(conn: sqlite3.Connection, *exclude: int | None) -> list[int]:
    """장기 승급 두 번째 확인을 할 수 있는, 제외 대상이 아닌 활성 admin·manager."""
    skip = {e for e in exclude if e is not None}
    return [r[0] for r in conn.execute(
        "SELECT id FROM users WHERE is_active = 1 AND role IN ('admin', 'manager') ORDER BY id"
    ) if r[0] not in skip]


def tier_self_recheck_state(conn: sqlite3.Connection, document_id: int) -> dict:
    """혼자 확인해 둔 장기 승급 요청의 재확인 상태 — {'ready', 'ready_at', 'reason'}(ACC-07의 `self_recheck_state`와 같은 방식)."""
    row = conn.execute(
        "SELECT after_value, datetime(created_at, ?) AS ready_at, datetime(created_at, ?) <= datetime('now') AS ready FROM audit_log "
        "WHERE subject_type = 'documents' AND subject_id = ? AND action = ? ORDER BY id DESC LIMIT 1",
        (f"+{SELF_RECHECK_HOURS} hours", f"+{SELF_RECHECK_HOURS} hours", document_id, TIER_SELF_RECHECK)).fetchone()
    if row is None:
        return {"ready": False, "ready_at": None, "reason": ""}
    v = json.loads(row["after_value"] or "{}")
    return {"ready": bool(row["ready"]), "ready_at": row["ready_at"], "reason": v.get("reason") or ""}


def tier_self_recheck_exceptions(conn: sqlite3.Connection, days: int = 90) -> list[dict]:
    """혼자 결정으로 끝난 장기 승급(2026-12-28) — 최근 N일, 분기 리뷰에서 다시 볼 목록(`agent_ownership.self_signed_exceptions`와 같은 자리)."""
    out = []
    for r in conn.execute(
        "SELECT l.created_at AS at, l.subject_id AS document_id, l.after_value, u.username AS confirmed_by, d.filename "
        "FROM audit_log l JOIN documents d ON d.id = l.subject_id LEFT JOIN users u ON u.id = l.actor_id "
        "WHERE l.subject_type = 'documents' AND l.action = 'document_tier_promoted' "
        "AND l.created_at >= datetime('now', ?)", (f"-{int(days)} days",)):
        after = json.loads(r["after_value"] or "{}")
        if after.get("self_recheck"):
            out.append({"document_id": r["document_id"], "filename": r["filename"], "at": r["at"],
                       "confirmed_by": r["confirmed_by"], "reason": after.get("reason") or ""})
    return out


def tier_status(row, conn: sqlite3.Connection | None = None) -> dict:
    keys = row.keys()
    tier = row["tier"] if "tier" in keys and row["tier"] else "short"
    at = (_parse(row["tier_promoted_at"]) if "tier_promoted_at" in keys else None) or _parse(row["created_at"])
    due_days = {"short": TIER_MEDIUM_DAYS, "medium": TIER_LONG_DAYS}.get(tier)
    due = at + timedelta(days=due_days) if at and due_days else None
    pending_confirm_by = row["tier_pending_confirm_by"] if "tier_pending_confirm_by" in keys else None
    return {
        "tier": tier, "tier_label": TIER_LABELS.get(tier, tier),
        "promoted_at": at.strftime("%Y-%m-%d") if at else None,
        "next_tier": {"short": "medium", "medium": "long"}.get(tier),
        "due_on": due.strftime("%Y-%m-%d") if due else None,
        "promotion_due": bool(due and datetime.now(timezone.utc) >= due),
        "pending_confirm_by": pending_confirm_by,
        "self_recheck": tier_self_recheck_state(conn, row["id"]) if conn is not None and pending_confirm_by else None,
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


def confirm_long_tier(conn: sqlite3.Connection, actor_id: int, document_id: int, reason: str = "") -> dict:
    """중기 → 장기(1.3) — 지식관리책임자 + 현업 전문가, 독립된 두 사람의 확인(3.3). 첫 확인은 대기만, 다른 사람이
    두 번째로 확인해야 승급된다. 같은 사람이 두 번 확인할 수 없다(자기요청승인금지와 같은 원칙) — 단, 확인할 수
    있는 admin·manager가 본인뿐인 1인·2인 조직이면 `reason`을 받아 `SELF_RECHECK_HOURS`시간 뒤 본인 재확인으로
    대신한다(ACC-07과 같은 원칙, 2026-12-28 — 위 상수 블록 주석 참고).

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
        others = _other_tier_confirmers(conn, actor_id)
        st = tier_self_recheck_state(conn, document_id)
        if st["ready_at"] is not None:  # 이미 재확인을 요청해 둔 상태
            if others:  # 그사이 다른 admin·manager가 생겼으면 그 사람이 확인해야 한다
                raise ValueError("same_person_cannot_confirm_twice")
            if not st["ready"]:
                raise ValueError(f"self_recheck_not_ready:{st['ready_at']}")
            conn.execute("UPDATE documents SET tier = 'long', tier_promoted_at = datetime('now'), tier_pending_confirm_by = NULL WHERE id = ?",
                         (document_id,))
            audit.record(conn, actor_id, "document_tier_promoted", "documents", document_id,
                         before={"tier": "medium"}, after={"tier": "long", "confirmed_by": [actor_id], "self_recheck": True, "reason": st["reason"]})
            conn.commit()
            return tier_status(_doc(conn, document_id))
        if others:
            raise ValueError("same_person_cannot_confirm_twice")
        if not reason.strip():
            raise ValueError(f"self_recheck_reason_required:{SELF_RECHECK_HOURS}")
        audit.record(conn, actor_id, TIER_SELF_RECHECK, "documents", document_id, after={"reason": reason.strip()[:300]})
        conn.commit()
        return {"document_id": document_id, "tier": "medium", "confirmed": 1, "need": 2,
                "needs": "self_recheck", **tier_self_recheck_state(conn, document_id)}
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
    try:  # 보존기한이 지난 장기 지식은 재검토 대상으로 함께 띄운다(KNW-06, 2026-12-17)
        long_due = {d["document_id"]: d for d in retention_due(conn) if d["action"] == "review"}
    except sqlite3.OperationalError:
        long_due = {}
    for d in stale:
        if d["document_id"] in long_due:
            d["retention_days"] = long_due.pop(d["document_id"])["days"]
    stale += [{**d, "last_reviewed": d["since"], "retention_days": d["days"]} for d in long_due.values()]
    mine = [d for d in stale if d["owner_id"] == user_id or (role == "admin" and d["owner_id"] not in active)]
    if mine:
        out.append({"type": "knowledge_review_due", "documents": mine[:20], "count": len(mine)})
    due = tier_promotion_due(conn)
    mine_tier = [d for d in due if d["owner_id"] == user_id or (role == "admin" and d["owner_id"] not in active)]
    if mine_tier:
        out.append({"type": "knowledge_tier_promotion_due", "documents": mine_tier[:20], "count": len(mine_tier)})
    return out
