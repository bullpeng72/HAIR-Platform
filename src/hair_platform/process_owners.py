"""프로세스 책임자·검토 주기(2026-11-29, AI Native 프로세스 혁신 분석 Phase A — 3번).

프로세스 성과(`process_metrics`)는 "먼저 손볼 곳"(실패·재작업·결재 병목·비용 초과)을 계산했지만 프로세스 화면에서만 보였다 —
파이프라인에 책임자가 없어 누가 고칠지 정해지지 않았고, 아무도 알림을 받지 않았다. 측정이 일하는 방식을 바꾸려면 책임자와
되돌아오는 고리가 있어야 한다.

- 파이프라인마다 **책임자**(`pipeline_templates.owner_id` — admin·manager 계정: 프로세스 성과 화면을 볼 수 있어야 고칠 수 있다)와 **마지막 검토**
  (`reviewed_at`·`reviewed_by`).
- 책임자의 **인박스**(`inbox_items`)에 그 프로세스의 "먼저 손볼 곳", 적용을 기다리는 개선 제안(배운 점 후보), **검토할 때**
  (마지막 검토가 없거나 30일이 지났고 그 뒤 실행이 3건 이상)를 띄운다. 인박스는 20초마다 불리므로 성과 계산은 10분 동안 재사용한다.
"""

from __future__ import annotations

import sqlite3
import threading
import time

REVIEW_EVERY_DAYS = 30
REVIEW_MIN_RUNS = 3
_CACHE_SECONDS = 600
_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()


def ensure_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    for col, decl in (("owner_id", "INTEGER"), ("reviewed_at", "TEXT"), ("reviewed_by", "INTEGER")):
        if col not in cols:
            conn.execute(f"ALTER TABLE pipeline_templates ADD COLUMN {col} {decl}")  # noqa: S608 — 내부 고정 이름


def _template(conn: sqlite3.Connection, template_id: int):
    row = conn.execute("SELECT * FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise LookupError("template_not_found")
    return row


def set_owner(conn: sqlite3.Connection, actor_id: int, template_id: int, owner_id: int | None) -> dict:
    from hair_platform import audit

    row = _template(conn, template_id)
    if owner_id is not None:
        user = conn.execute("SELECT role, is_active FROM users WHERE id = ?", (owner_id,)).fetchone()
        if user is None or not user["is_active"] or user["role"] not in ("admin", "manager"):
            raise ValueError("invalid_owner")
    conn.execute("UPDATE pipeline_templates SET owner_id = ? WHERE id = ?", (owner_id, template_id))
    audit.record(conn, actor_id, "process_owner_updated", "pipeline_template", template_id,
                 before={"owner_id": row["owner_id"]}, after={"owner_id": owner_id})
    conn.commit()
    clear_cache()
    return {"template_id": template_id, "owner_id": owner_id}


def mark_reviewed(conn: sqlite3.Connection, actor_id: int, template_id: int, note: str | None = None) -> dict:
    from hair_platform import audit

    _template(conn, template_id)
    conn.execute("UPDATE pipeline_templates SET reviewed_at = datetime('now'), reviewed_by = ? WHERE id = ?", (actor_id, template_id))
    audit.record(conn, actor_id, "process_reviewed", "pipeline_template", template_id, after={"note": (note or "")[:300]})
    conn.commit()
    clear_cache()
    row = conn.execute("SELECT reviewed_at FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    return {"template_id": template_id, "reviewed_at": row["reviewed_at"]}


def review_state(conn: sqlite3.Connection, template_id: int) -> dict:
    """마지막 검토와, 지금 검토할 때인지 — 검토 기록이 없거나 30일이 지났고, 그 뒤 끝난 실행이 3건 이상이면."""
    row = _template(conn, template_id)
    since = row["reviewed_at"]
    runs_since = conn.execute(
        "SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_template_id = ? AND finished_at IS NOT NULL AND (? IS NULL OR finished_at > ?)",
        (template_id, since, since)).fetchone()[0]
    stale = since is None or conn.execute("SELECT ? < datetime('now', ?)", (since, f"-{REVIEW_EVERY_DAYS} days")).fetchone()[0]
    owner = conn.execute("SELECT username FROM users WHERE id = ?", (row["owner_id"],)).fetchone() if row["owner_id"] else None
    reviewer = conn.execute("SELECT username FROM users WHERE id = ?", (row["reviewed_by"],)).fetchone() if row["reviewed_by"] else None
    return {"owner_id": row["owner_id"], "owner_name": owner[0] if owner else None, "reviewed_at": since,
            "reviewed_by_name": reviewer[0] if reviewer else None, "runs_since_review": runs_since,
            "review_due": bool(stale) and runs_since >= REVIEW_MIN_RUNS}


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def _overview(conn: sqlite3.Connection) -> dict:
    from hair_platform import process_metrics

    with _cache_lock:
        hit = _cache.get("overview")
        if hit and time.monotonic() - hit[0] < _CACHE_SECONDS:
            return hit[1]
    data = process_metrics.overview(conn, process_metrics.DEFAULT_PERIOD_DAYS)
    with _cache_lock:
        _cache["overview"] = (time.monotonic(), data)
    return data


def inbox_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """내가 책임자인 프로세스 중 조치할 것 — 먼저 손볼 곳·개선 제안·검토할 때. 없으면 빈 목록."""
    try:
        owned = conn.execute("SELECT id, name FROM pipeline_templates WHERE owner_id = ? AND is_active = 1", (user_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    if not owned:
        return []
    from hair_platform import process_learning

    by_id = {t["template_id"]: t for t in _overview(conn)["templates"]}
    counts = process_learning.candidate_counts(conn)  # 아직 결정하지 않은 개선 제안(배운 점 후보)
    out = []
    for t in owned:
        summary = by_id.get(t["id"]) or {}
        signals = [s["text"] for s in summary.get("signals") or []]
        from hair_platform import pipeline_examples

        worse = pipeline_examples.worse_count(conn, t["id"])  # 2026-12-10
        if worse:
            signals.append(f"예시 업무 {worse}건의 점수가 지난번보다 떨어졌습니다 — 최근에 바꾼 설정을 확인하세요")
        lessons = counts.get(t["id"], 0)
        review = review_state(conn, t["id"])
        if not signals and not lessons and not review["review_due"]:
            continue
        out.append({"type": "process_attention", "template_id": t["id"], "template_name": t["name"], "signals": signals,
                    "lesson_candidates": lessons, "review_due": review["review_due"],
                    "runs_since_review": review["runs_since_review"], "reviewed_at": review["reviewed_at"]})
    return out
