"""프로세스 알림 — 비교 실행 판정·주간 요약·업무 안내서 바뀜(2026-11-29, 진행 점검 다음 개선 2).

Phase A~D로 책임자·비교 실행·업무 안내서가 생겼지만, 알아야 할 사람에게 먼저 알리지 않았다:
- 비교 실행 판정이 나와도 책임자가 자세히 화면을 열어야 알았다.
- 책임자 인박스는 "조치할 것"이 있을 때만 떴다 — 별일 없어도 "이번 주 이 프로세스가 어땠나"를 정기적으로 볼 곳이 없었다.
- 파이프라인 설정이 바뀌어도(단계 추가·지시문 변경·배운 점 적용 등) 그 프로세스로 일하는 사람은 몰랐다.

인박스 항목(모두 지금 기록에서 계산 — 따로 쌓는 알림 표 없음, 확인 표시만 `process_notice_acks`):
- `experiment_ready`: 진행 중인 비교 실행의 판정이 나왔다("아직 이르다"가 아님) — 책임자, 없으면 비교를 시작한 사람. 채택·중단하면 사라진다.
- `process_weekly`: 책임자에게 주마다(월~일, UTC) 한 번 — 맡은 프로세스별 지난 7일 vs 그 전 7일(실행·한 번에 완료·완료까지)·지금 결재
  대기·개선 제안·기한 지난 사람 작업. 최근 14일에 실행이 없으면 띄우지 않는다. "확인"하면 그 주에는 다시 안 뜬다.
- `guide_changed`: 최근 30일에 그 파이프라인을 실행했거나(시작한 사람·요청한 사람) 사람 작업 단계에 지정된 사람에게, 최근 14일 안에
  바뀐 설정이 내가 마지막으로 안내서를 본 뒤(그리고 내가 처음 실행한 뒤 — 처음 만들 때의 설정은 "바뀜"이 아니다)에 있으면 — 바뀐
  내용 요약 3개까지. 바꾼 사람 본인과 책임자에게는 띄우지 않는다.
  업무 안내서를 열거나 "확인"하면 사라진다.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

CACHE_SECONDS = 600  # 인박스는 20초마다 다시 읽는다 — 비교 실행 집계는 10분 캐시
GUIDE_RECENT_DAYS = 14
PARTICIPANT_DAYS = 30
_cache: dict[int, tuple[float, dict | None]] = {}
_lock = threading.Lock()
_seen_counter = 0  # 마지막으로 본 `process_experiments.change_counter()`

_SCHEMA = """
CREATE TABLE IF NOT EXISTS process_notice_acks (
    user_id INTEGER NOT NULL REFERENCES users(id),
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    acked_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (user_id, kind, key)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def ack(conn: sqlite3.Connection, user_id: int, kind: str, key: str) -> None:
    conn.execute("INSERT INTO process_notice_acks (user_id, kind, key) VALUES (?, ?, ?) ON CONFLICT(user_id, kind, key) "
                 "DO UPDATE SET acked_at = datetime('now')", (user_id, kind, str(key)))
    conn.commit()


def _acked_at(conn: sqlite3.Connection, user_id: int, kind: str, key: str) -> str | None:
    r = conn.execute("SELECT acked_at FROM process_notice_acks WHERE user_id = ? AND kind = ? AND key = ?",
                     (user_id, kind, str(key))).fetchone()
    return r[0] if r else None


def week_key(now: datetime | None = None) -> str:
    y, w, _ = (now or datetime.now(timezone.utc)).isocalendar()
    return f"{y}-W{w:02d}"


# ------------------------------------------------------------------ 비교 실행 판정


def _experiment(conn: sqlite3.Connection, experiment_id: int) -> dict | None:
    from hair_platform import process_experiments

    now = time.monotonic()
    global _seen_counter
    with _lock:
        if process_experiments.change_counter() != _seen_counter:  # 비교 실행을 끝냈으면 캐시를 버린다(2026-12-02)
            _cache.clear()
            _seen_counter = process_experiments.change_counter()
        hit = _cache.get(experiment_id)
        if hit and now - hit[0] < CACHE_SECONDS:
            return hit[1]
    e = process_experiments.get(conn, experiment_id)
    with _lock:
        _cache[experiment_id] = (now, e)
    return e


def _experiment_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    try:
        rows = conn.execute(
            "SELECT e.id, e.template_id, t.name FROM process_experiments e JOIN pipeline_templates t ON t.id = e.template_id "
            "WHERE e.status = 'running' AND COALESCE(t.owner_id, e.created_by) = ?", (user_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        e = _experiment(conn, r["id"])
        if not e or e["verdict"]["state"] == "too_early":
            continue
        out.append({"type": "experiment_ready", "template_id": r["template_id"], "template_name": r["name"], "experiment_id": r["id"],
                    "stage_name": e["stage_name"], "field_label": e["field_label"], "verdict_state": e["verdict"]["state"],
                    "verdict": e["verdict"]["text"]})
    return out


# ------------------------------------------------------------------ 주간 요약


def _fmt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def weekly_summary(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    from hair_platform import process_learning, process_metrics, run_outcomes

    owned = conn.execute("SELECT id, name FROM pipeline_templates WHERE owner_id = ? AND is_active = 1 ORDER BY name",
                         (user_id,)).fetchall()
    now = datetime.now(timezone.utc)
    w1, w2 = now - timedelta(days=7), now - timedelta(days=14)
    counts = process_learning.candidate_counts(conn)
    out = []
    for t in owned:
        cur = process_metrics.window_summary(conn, t["id"], _fmt(w1), _fmt(now + timedelta(seconds=1)))
        prev = process_metrics.window_summary(conn, t["id"], _fmt(w2), _fmt(w1))
        if not cur["runs"] and not prev["runs"]:
            continue
        waiting = conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'paused_for_approval'",
                               (t["id"],)).fetchone()[0]
        try:
            late = conn.execute(
                "SELECT COUNT(*) FROM human_step_tasks h JOIN pipeline_runs r ON r.id = h.pipeline_run_id WHERE r.pipeline_template_id = ? "
                "AND h.status = 'pending' AND r.status = 'paused_for_approval' AND h.due_at < datetime('now')", (t["id"],)).fetchone()[0]
        except sqlite3.OperationalError:
            late = 0
        out.append({"template_id": t["id"], "template_name": t["name"],
                    "runs": cur["runs"], "runs_prev": prev["runs"], "completed": cur["completed"],
                    "first_pass_rate": cur["first_pass_rate"], "first_pass_rate_prev": prev["first_pass_rate"],
                    "lead_median_seconds": cur["lead_median_seconds"], "lead_median_seconds_prev": prev["lead_median_seconds"],
                    "waiting": waiting, "lesson_candidates": counts.get(t["id"], 0), "overdue_human_steps": late,
                    "usable_rate": run_outcomes.summarize(conn, [r[0] for r in conn.execute(  # 쓸 만했나(2026-11-30)
                        "SELECT id FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'completed' AND finished_at >= ?",
                        (t["id"], _fmt(w1)))])["usable_rate"]})
    return out


def _weekly_item(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    key = week_key()
    if _acked_at(conn, user_id, "weekly", key):
        return []
    rows = weekly_summary(conn, user_id)
    return [{"type": "process_weekly", "week": key, "processes": rows}] if rows else []


# ------------------------------------------------------------------ 업무 안내서 바뀜


def _participant_templates(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT DISTINCT t.id, t.name, t.owner_id FROM pipeline_templates t WHERE t.is_active = 1 AND COALESCE(t.owner_id, 0) != ? AND ("
        "t.id IN (SELECT r.pipeline_template_id FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
        "WHERE (r.actor_id = ? OR b.submitted_by = ?) AND r.created_at >= datetime('now', ?)) "
        "OR t.id IN (SELECT s.pipeline_template_id FROM pipeline_stages s WHERE s.mode = 'human' AND s.human_assignee_user_id = ?))",
        (user_id, user_id, user_id, f"-{PARTICIPANT_DAYS} days", user_id)).fetchall()


def _guide_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    try:
        templates = _participant_templates(conn, user_id)
    except sqlite3.OperationalError:
        return []
    out = []
    for t in templates:
        seen = _acked_at(conn, user_id, "guide", str(t["id"])) or "0000"
        first = conn.execute(
            "SELECT MIN(r.created_at) FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
            "WHERE r.pipeline_template_id = ? AND (r.actor_id = ? OR b.submitted_by = ?)", (t["id"], user_id, user_id)).fetchone()[0]
        if first and first > seen:
            seen = first
        changes = conn.execute(
            "SELECT summary, created_at FROM process_changes WHERE template_id = ? AND reverted_by IS NULL AND kind != 'template_created' "
            "AND created_at >= datetime('now', ?) AND created_at > ? AND COALESCE(actor_id, 0) != ? ORDER BY id DESC",
            (t["id"], f"-{GUIDE_RECENT_DAYS} days", seen, user_id)).fetchall()
        if changes:
            out.append({"type": "guide_changed", "template_id": t["id"], "template_name": t["name"], "change_count": len(changes),
                        "changes": [c["summary"] for c in changes[:3]], "changed_at": changes[0]["created_at"]})
    return out


def inbox_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    try:
        return _experiment_items(conn, user_id) + _weekly_item(conn, user_id) + _guide_items(conn, user_id)
    except sqlite3.OperationalError:  # 마이그레이션 전
        return []
