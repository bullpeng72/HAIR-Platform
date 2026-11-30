"""실행이 기한 안에 끝날까(2026-11-30, AI Native 재분석 Phase D — 5번).

할 일에는 기한(`tasks.due_date`)이 있지만 파이프라인 실행은 그걸 보지 않았고, 프로세스에는 목표 시간이 없었다 — 기한을 넘길 실행을
끝나고 나서야 알았다.

- **목표 시간**(`pipeline_templates.target_minutes`, 책임자가 정함 — 선택): 이 프로세스가 한 건을 이 안에 끝내야 한다.
- **예상 완료**(2026-11-30 개선 — 지금 몇 번째 단계인지 본다): 지금 + 이 프로세스의 최근 90일 완료 실행의 **완료까지 중앙값** ×
  **남은 단계 비율**(지금 단계 포함). 사람 작업 단계에서 기다리는 중이고 그 작업에 기한이 있으면 그 기한부터 나머지 단계를 더한다.
  중앙값은 완료 3건 이상일 때만 — 없으면 예상하지 않는다. 단계별 평균을 더하지 않는 이유: 단계마다 지나간 실행 수가 달라 합이
  실제보다 크거나 작게 나온다 — 한 건 전체 중앙값을 단계 수로 나누는 쪽이 더 정직하다.
- **기한**: 할 일 기한(그날 끝, 서버 지역 시각)과 시작 + 목표 시간 중 이른 쪽. 예상 완료가 기한보다 늦거나 이미 기한이 지났으면
  **위험**(`at_risk`). 업무 화면 실행 카드에 보이고, 맡긴 사람과 그 프로세스 책임자의 인박스에 "⏳ 기한 안에 못 끝날 수 있음"으로 뜬다.
- 프로세스 성과: 목표 시간이 있으면 완료 실행 중 **목표 안에 끝난 비율**.
"""

from __future__ import annotations

import sqlite3
import statistics
from datetime import datetime, timedelta, timezone

MIN_HISTORY = 3
HISTORY_DAYS = 90
MAX_TARGET_MINUTES = 60 * 24 * 60  # 60일
ACTIVE = ("running", "paused_for_approval")
_FMT = "%Y-%m-%d %H:%M:%S"


def ensure_schema(conn: sqlite3.Connection) -> None:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    if "target_minutes" not in cols:
        conn.execute("ALTER TABLE pipeline_templates ADD COLUMN target_minutes INTEGER")


def _utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s[:19], _FMT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def set_target(conn: sqlite3.Connection, actor_id: int, template_id: int, minutes: int | None) -> dict:
    from hair_platform import audit

    if minutes is not None and not 1 <= int(minutes) <= MAX_TARGET_MINUTES:
        raise ValueError("target_out_of_range")
    row = conn.execute("SELECT target_minutes FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise LookupError("pipeline_template_not_found")
    conn.execute("UPDATE pipeline_templates SET target_minutes = ? WHERE id = ?", (int(minutes) if minutes else None, template_id))
    audit.record(conn, actor_id, "pipeline_target_set", "pipeline_template", template_id,
                 before={"target_minutes": row[0]}, after={"target_minutes": minutes})
    conn.commit()
    return {"template_id": template_id, "target_minutes": minutes}


def typical_seconds(conn: sqlite3.Connection, template_id: int) -> float | None:
    rows = conn.execute("SELECT created_at, finished_at FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'completed' "
                        "AND finished_at >= datetime('now', ?)", (template_id, f"-{HISTORY_DAYS} days")).fetchall()
    secs = [(f - s).total_seconds() for s, f in ((_utc(a), _utc(b)) for a, b in rows) if s and f and f >= s]
    return statistics.median(secs) if len(secs) >= MIN_HISTORY else None


def target_hit_rate(conn: sqlite3.Connection, template_id: int, days: int | None = HISTORY_DAYS) -> dict:
    t = conn.execute("SELECT target_minutes FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    target = t[0] if t else None
    if not target:
        return {"target_minutes": None, "completed": 0, "within": 0, "rate": None}
    q = "SELECT created_at, finished_at FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'completed'"
    params: list = [template_id]
    if days:
        q += " AND finished_at >= datetime('now', ?)"
        params.append(f"-{int(days)} days")
    pairs = [(_utc(a), _utc(b)) for a, b in conn.execute(q, params)]
    done = [(s, f) for s, f in pairs if s and f]
    within = sum(1 for s, f in done if (f - s).total_seconds() <= target * 60)
    return {"target_minutes": target, "completed": len(done), "within": within, "rate": round(within / len(done), 3) if done else None}


def assess(conn: sqlite3.Connection, run_id: int, now: datetime | None = None) -> dict | None:
    """진행 중인 실행 하나 — 예상 완료·기한·위험. 진행 중이 아니면 None."""
    r = conn.execute("SELECT r.id, r.status, r.created_at, r.pipeline_template_id, r.current_stage_seq, k.due_date, t.target_minutes, t.name "
                     "FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN pipeline_templates t ON t.id = r.pipeline_template_id "
                     "WHERE r.id = ?", (run_id,)).fetchone()
    if r is None or r["status"] not in ACTIVE:
        return None
    now = now or datetime.now(timezone.utc)
    start = _utc(r["created_at"])
    if start is None:
        return None
    deadlines: list[tuple[datetime, str]] = []
    if r["due_date"]:
        try:  # 할 일 기한은 달력 날짜 — 서버 지역 시각으로 그날 끝
            local_end = datetime.fromisoformat(r["due_date"][:10]).replace(hour=23, minute=59, second=59).astimezone()
            deadlines.append((local_end.astimezone(timezone.utc), "할 일 기한"))
        except ValueError:
            pass
    if r["target_minutes"]:
        deadlines.append((start + timedelta(minutes=r["target_minutes"]), "프로세스 목표 시간"))
    typical = typical_seconds(conn, r["pipeline_template_id"])
    expected = None
    if typical:
        seqs = [x[0] for x in conn.execute("SELECT seq_order FROM pipeline_stages WHERE pipeline_template_id = ? ORDER BY seq_order",
                                           (r["pipeline_template_id"],))]
        total = len(seqs) or 1
        idx = seqs.index(r["current_stage_seq"]) if r["current_stage_seq"] in seqs else 0
        per_stage = typical / total
        expected = now + timedelta(seconds=per_stage * (total - idx))  # 지금 단계부터 끝까지
        try:  # 사람 작업에서 기다리는 중이면 그 기한 + 나머지 단계
            hs = conn.execute("SELECT due_at FROM human_step_tasks WHERE pipeline_run_id = ? AND status = 'pending' AND due_at IS NOT NULL "
                              "ORDER BY id DESC LIMIT 1", (run_id,)).fetchone()
        except sqlite3.OperationalError:
            hs = None
        hs_due = _utc(hs[0]) if hs else None
        if hs_due and hs_due > now:
            expected = max(expected, hs_due + timedelta(seconds=per_stage * (total - idx - 1)))
    deadline, kind = min(deadlines) if deadlines else (None, None)
    overdue = bool(deadline and now > deadline)
    late = bool(deadline and expected and expected > deadline)
    slow = bool(typical and (now - start).total_seconds() > typical)
    return {"run_id": run_id, "template_id": r["pipeline_template_id"], "template_name": r["name"],
            "expected_finish": expected.strftime(_FMT) if expected else None, "typical_seconds": typical,
            "deadline": deadline.strftime(_FMT) if deadline else None, "deadline_kind": kind,
            "overdue": overdue, "at_risk": overdue or late, "slower_than_usual": slow}


def inbox_items(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """맡긴 사람(시작·요청)과 그 프로세스 책임자에게 — 기한 안에 못 끝날 수 있는 진행 중 실행."""
    try:
        rows = conn.execute(
            "SELECT DISTINCT r.id, k.role_name, k.id AS task_id FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id "
            "JOIN briefs b ON b.id = k.brief_id JOIN pipeline_templates t ON t.id = r.pipeline_template_id "
            "WHERE r.status IN ('running', 'paused_for_approval') AND (k.due_date IS NOT NULL OR t.target_minutes IS NOT NULL) "
            "AND (r.actor_id = ? OR b.submitted_by = ? OR t.owner_id = ?) ORDER BY r.id", (user_id, user_id, user_id)).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        a = assess(conn, r["id"])
        if a and a["at_risk"]:
            out.append({"type": "run_deadline_risk", "task_id": r["task_id"], "role_name": r["role_name"], **a})
    return out
