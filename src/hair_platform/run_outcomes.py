"""결과가 실제로 쓸 만했나·잰 시간으로 본 가치(2026-11-30, AI Native 재분석 Phase C — 3번·4번).

3번 — 프로세스 성과는 빠르기·한 번에 완료·결재만 쟀다. 결재자는 내보내기 전에 품질을 보지만, **맡긴 사람이 그 결과를 실제로 썼는지**는
어디에도 없었다(평점·피드백 없음).
- 끝난 실행마다 맡긴 사람(실행을 시작한 사람·업무를 요청한 사람)이 한 번 누른다: **그대로 씀**(`as_is`) · **고쳐 씀**(`edited`) ·
  **못 씀**(`unused`) + 이유(선택). 다시 누르면 바꾼다. 업무 화면 실행 카드와 인박스 "실행 완료" 카드에서.
- 프로세스 성과에 **쓸 만한 결과 비율**(그대로+고쳐 씀 / 답한 실행)·그대로 쓴 비율, 자세히 화면에 고쳐 씀·못 씀 이유 — 이유 하나를
  골라 단계의 **배운 점 후보**로 만들 수 있다(책임자가 적용하면 다음 실행부터 지시문에). 주간 요약·비교 실행 양쪽에도 같은 비율.

4번 — "AI가 맡은 작업량"은 책임자가 짐작해 넣은 기준 시간 하나 × 완료 건수였다. 기록된 작업 시간(`task_time_entries`)은 쓰지 않았다.
- **이 프로세스 실행의 기록된 작업 시간**(그 업무에 사람이 적은 시간 — 실행당 평균).
- **기준 시간 제안**: 파이프라인 없이 처리된 업무 요청 중 이 프로세스로 들어온 요청과 글이 비슷한 것(글자 겹침 0.3 이상 — 자동화 후보와
  같은 기준)의 기록된 작업 시간 중앙값. 3건 이상일 때만 제안하고, 적용하면 기준 시간의 출처가 **기록 기반**(`baseline_source =
  measured`)으로 남는다(직접 넣으면 `manual`). 화면은 가치를 "추정(직접 입력)"·"기록 기반(비슷한 요청 N건)"으로 구분해 보여 준다.
"""

from __future__ import annotations

import sqlite3
import statistics

VERDICTS = {"as_is": "그대로 씀", "edited": "고쳐 씀", "unused": "못 씀"}
MIN_SUGGEST = 3
SIMILAR = 0.3
MAX_REASON = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS run_feedback (
    pipeline_run_id INTEGER NOT NULL REFERENCES pipeline_runs(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    verdict TEXT NOT NULL CHECK (verdict IN ('as_is', 'edited', 'unused')),
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (pipeline_run_id, user_id)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    if "baseline_source" not in cols:
        conn.execute("ALTER TABLE pipeline_templates ADD COLUMN baseline_source TEXT")


# ------------------------------------------------------------------ 3번 — 쓸 만했나


def raters(conn: sqlite3.Connection, run_id: int) -> tuple[int | None, int | None, str | None]:
    """(실행을 시작한 사람, 업무를 요청한 사람, 실행 상태)."""
    r = conn.execute("SELECT r.actor_id, b.submitted_by, r.status FROM pipeline_runs r LEFT JOIN tasks k ON k.id = r.task_id "
                     "LEFT JOIN briefs b ON b.id = k.brief_id WHERE r.id = ?", (run_id,)).fetchone()
    return (r[0], r[1], r[2]) if r else (None, None, None)


def set_feedback(conn: sqlite3.Connection, user_id: int, run_id: int, verdict: str, reason: str | None) -> dict:
    from hair_platform import audit

    actor, requester, status = raters(conn, run_id)
    if status is None:
        raise LookupError("run_not_found")
    if user_id not in (actor, requester):
        raise PermissionError("not_requester")
    if status != "completed":
        raise ValueError("run_not_completed")
    if verdict not in VERDICTS:
        raise ValueError("invalid_verdict")
    reason = (reason or "").strip()[:MAX_REASON] or None
    conn.execute("INSERT INTO run_feedback (pipeline_run_id, user_id, verdict, reason) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(pipeline_run_id, user_id) DO UPDATE SET verdict = excluded.verdict, reason = excluded.reason, "
                 "updated_at = datetime('now')", (run_id, user_id, verdict, reason))
    audit.record(conn, user_id, "run_feedback_set", "pipeline_run", run_id, after={"verdict": verdict, "has_reason": bool(reason)})
    conn.commit()
    return {"run_id": run_id, "verdict": verdict, "reason": reason}


PENDING_DAYS = 7
PENDING_MAX = 5


def pending_item(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """인박스 — 최근 7일에 끝난 내 실행(시작·요청) 중 아직 답하지 않은 것(5건까지). 끝난 지 24시간 안의 것은 "실행 완료" 카드에 이미 있다."""
    try:
        rows = conn.execute(
            "SELECT DISTINCT r.id AS run_id, t.name AS template_name, k.role_name, r.finished_at FROM pipeline_runs r "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
            "WHERE r.status = 'completed' AND (r.actor_id = ? OR b.submitted_by = ?) AND r.finished_at >= datetime('now', ?) "
            "AND r.finished_at < datetime('now', '-1 day') "
            "AND NOT EXISTS (SELECT 1 FROM run_feedback f WHERE f.pipeline_run_id = r.id AND f.user_id = ?) "
            "ORDER BY r.finished_at DESC LIMIT ?", (user_id, user_id, f"-{PENDING_DAYS} days", user_id, PENDING_MAX)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [{"type": "feedback_pending", "runs": [dict(r) for r in rows]}] if rows else []


def feedback_for_run(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute("SELECT user_id, verdict, reason, updated_at FROM run_feedback WHERE pipeline_run_id = ?",
                                              (run_id,))]
    except sqlite3.OperationalError:
        return []


def summarize(conn: sqlite3.Connection, run_ids: list[int]) -> dict:
    """실행마다 한 표(맡긴 사람이 둘이면 더 나쁜 쪽) — 답한 실행·그대로·고쳐·못 씀·쓸 만한 비율."""
    out = {"rated": 0, "as_is": 0, "edited": 0, "unused": 0, "usable_rate": None, "as_is_rate": None}
    if not run_ids:
        return out
    rank = {"unused": 0, "edited": 1, "as_is": 2}
    marks = ",".join("?" * len(run_ids))
    try:
        rows = conn.execute(f"SELECT pipeline_run_id, verdict FROM run_feedback WHERE pipeline_run_id IN ({marks})", run_ids).fetchall()  # noqa: S608
    except sqlite3.OperationalError:
        return out
    per_run: dict[int, str] = {}
    for rid, v in rows:
        if rid not in per_run or rank[v] < rank[per_run[rid]]:
            per_run[rid] = v
    for v in per_run.values():
        out[v] += 1
    out["rated"] = len(per_run)
    if out["rated"]:
        out["usable_rate"] = round((out["as_is"] + out["edited"]) / out["rated"], 3)
        out["as_is_rate"] = round(out["as_is"] / out["rated"], 3)
    return out


def _template_run_ids(conn: sqlite3.Connection, template_id: int, days: int | None) -> list[int]:
    q = "SELECT id FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'completed'"
    params: list = [template_id]
    if days:
        q += " AND finished_at >= datetime('now', ?)"
        params.append(f"-{int(days)} days")
    return [r[0] for r in conn.execute(q, params)]


def usable_by_template(conn: sqlite3.Connection, days: int | None) -> dict[int, dict]:
    out = {}
    for (tid,) in conn.execute("SELECT id FROM pipeline_templates"):
        out[tid] = summarize(conn, _template_run_ids(conn, tid, days))
    return out


def template_feedback(conn: sqlite3.Connection, template_id: int, days: int | None) -> dict:
    ids = _template_run_ids(conn, template_id, days)
    s = summarize(conn, ids)
    reasons = []
    if ids:
        marks = ",".join("?" * len(ids))
        reasons = [dict(r) for r in conn.execute(
            f"SELECT f.pipeline_run_id AS run_id, f.verdict, f.reason, f.updated_at FROM run_feedback f WHERE f.pipeline_run_id IN ({marks}) "  # noqa: S608
            "AND f.verdict != 'as_is' AND f.reason IS NOT NULL ORDER BY f.updated_at DESC LIMIT 10", ids)]
    return {**s, "completed": len(ids), "reasons": reasons}


def reason_to_lesson(conn: sqlite3.Connection, actor_id: int, template_id: int, run_id: int, stage_id: int) -> int:
    """고쳐 씀·못 씀 이유 하나를 그 단계의 배운 점 후보로 — 책임자가 "개선 제안"에서 적용해야 지시문에 들어간다."""
    from hair_platform import audit

    stage = conn.execute("SELECT id FROM pipeline_stages WHERE id = ? AND pipeline_template_id = ?", (stage_id, template_id)).fetchone()
    if stage is None:
        raise LookupError("stage_not_found")
    fb = conn.execute("SELECT reason FROM run_feedback f JOIN pipeline_runs r ON r.id = f.pipeline_run_id WHERE f.pipeline_run_id = ? "
                      "AND r.pipeline_template_id = ? AND f.reason IS NOT NULL AND f.verdict != 'as_is' ORDER BY f.updated_at DESC LIMIT 1",
                      (run_id, template_id)).fetchone()
    if fb is None:
        raise LookupError("feedback_not_found")
    lid = conn.execute("INSERT INTO stage_lessons (stage_id, text, source, evidence, status) VALUES (?, ?, 'manual', ?, 'candidate')",
                       (stage_id, f"맡긴 사람이 결과를 그대로 쓰지 못한 이유: {fb[0]}", f"run_feedback:{run_id}")).lastrowid
    audit.record(conn, actor_id, "run_feedback_to_lesson", "pipeline_template", template_id, after={"run_id": run_id, "lesson_id": lid})
    conn.commit()
    return int(lid or 0)


# ------------------------------------------------------------------ 4번 — 잰 시간


def logged_hours(conn: sqlite3.Connection, template_id: int, days: int | None) -> dict:
    """이 프로세스로 끝난 실행의 업무에 사람이 적은 작업 시간 — 실행당 평균(기록이 있는 실행만)."""
    ids = _template_run_ids(conn, template_id, days)
    if not ids:
        return {"runs_with_entries": 0, "mean_hours": None, "total_hours": 0.0}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT r.id, SUM(e.hours) FROM pipeline_runs r JOIN task_time_entries e ON e.task_id = r.task_id "  # noqa: S608
                        f"WHERE r.id IN ({marks}) GROUP BY r.id", ids).fetchall()
    hours = [float(h or 0) for _, h in rows if h]
    return {"runs_with_entries": len(hours), "mean_hours": round(sum(hours) / len(hours), 2) if hours else None,
            "total_hours": round(sum(hours), 1)}


def baseline_suggestion(conn: sqlite3.Connection, template_id: int) -> dict:
    """파이프라인 없이 처리된 비슷한 요청의 기록된 작업 시간 중앙값(분) — 3건 이상일 때만."""
    from hair_platform import automation_candidates as ac

    mine = [ac._bigrams(ac._normalize(r[0] or "")) for r in conn.execute(
        "SELECT b.raw_text FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
        "WHERE r.pipeline_template_id = ? ORDER BY r.id DESC LIMIT 50", (template_id,))]
    mine = [g for g in mine if len(g) >= 6]
    if not mine:
        return {"minutes": None, "similar": 0, "reason": "이 프로세스로 들어온 요청이 아직 없습니다"}
    hours = []
    for text, h in conn.execute(
            "SELECT b.raw_text, SUM(e.hours) FROM briefs b JOIN tasks k ON k.brief_id = b.id JOIN task_time_entries e ON e.task_id = k.id "
            "WHERE NOT EXISTS (SELECT 1 FROM tasks t2 JOIN pipeline_runs r2 ON r2.task_id = t2.id WHERE t2.brief_id = b.id) "
            "GROUP BY b.id HAVING SUM(e.hours) > 0"):
        g = ac._bigrams(ac._normalize(text or ""))
        if len(g) >= 6 and max(ac._jaccard(g, m) for m in mine) >= SIMILAR:
            hours.append(float(h))
    if len(hours) < MIN_SUGGEST:
        return {"minutes": None, "similar": len(hours),
                "reason": f"비슷한 요청 중 작업 시간이 기록된 것이 {len(hours)}건 — {MIN_SUGGEST}건 이상이면 제안합니다"}
    return {"minutes": max(1, round(statistics.median(hours) * 60)), "similar": len(hours), "reason": None}


def apply_suggestion(conn: sqlite3.Connection, actor_id: int, template_id: int) -> dict:
    from hair_platform import process_metrics

    s = baseline_suggestion(conn, template_id)
    if not s["minutes"]:
        raise ValueError("no_suggestion")
    out = process_metrics.set_baseline(conn, actor_id, template_id, s["minutes"], source="measured")
    return {**out, "similar": s["similar"]}
