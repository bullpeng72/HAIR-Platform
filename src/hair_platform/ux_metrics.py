"""사용 경험 지표(2026-12-07, UX 개선 P2-13) — UX 개선이 실제로 효과가 있었는지, 어떤 화면을 정리해도 되는지 숫자로 본다.

- **첫 결과까지** — 업무 요청을 낸 뒤 첫 결과물이 나오기까지 걸린 시간(중앙값·75%)과 결과까지 간 요청의 비율.
- **결재 대기** — 결재가 기다리기 시작한 때(`approvals.pending_since`)부터 결정(활동 기록 `approval_approved/rejected`)까지.
  지금 이틀 넘게 기다리는 결재 수.
- **재작업률** — 사람이 결정한 결과물 중 반려된 비율.
- **화면 사용** — 화면을 연 횟수(날·화면·역할별 합계만 — 누가 열었는지는 남기지 않는다). 쓰이지 않는 화면을 찾는 근거.

개선 효과 기록(2026-12-18, UX 개선 "개선 효과를 재는 지표") — 같은 원칙(합계만)으로 `ui_events`에 더한다:

- **메뉴 찾기(Ctrl+K)로 간 화면** — 검색어는 남기지 않고(개인 정보가 섞일 수 있다) 골라서 간 화면만. 메뉴에서 못 찾아 검색으로
  가는 화면이 많으면 그 화면이 메뉴의 제자리에 없다는 신호(설정 메뉴 재편 P1-10의 근거).
- **맡기기 추천 수락** — 추천을 받은 횟수와, 고른 것이 몇 번째 추천이었는지(1번째·2번째 이하).
- **실패 뒤 다시 실행까지** — "이어서 실행"을 누른 때, 실패(또는 중단)부터 걸린 시간의 합과 횟수.
- 기록에서 바로 계산 — **결과 평가 응답률**(끝난 실행 중 "쓸 만했나"에 답한 비율), **첫 업무 요청까지**(계정을 만든 뒤 첫 업무
  요청까지 — 첫 로그인 시각은 남기지 않아 계정 생성 시각으로 잰다).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime

_SCREEN_RE = re.compile(r"^[a-z_]{1,40}$")
ROLES = ("admin", "manager", "member", "viewer")


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ui_screen_views ("
        " day TEXT NOT NULL, screen TEXT NOT NULL, role TEXT NOT NULL, views INTEGER NOT NULL DEFAULT 0,"
        " PRIMARY KEY (day, screen, role))"
    )


EVENT_KINDS = {"menu_search": _SCREEN_RE, "wizard_shown": re.compile(r"^(chat|agent|pipeline|brief|schedule|other)$"),
               "wizard_pick": re.compile(r"^(first|other)$"), "resume_after_failure": re.compile(r"^(failed|interrupted)$"),
               # 진입 마찰 완화(2027-01-01, 사용성 개선 제안 — Claude·Muse 같은 보편적 AI에 익숙한 직원 고려). 홈의
               # "AI에게 일 맡기기" 칸에서 추천(`/api/wizard/recommend`) 없이 바로 대화를 여는 지름길을 썼는지.
               "home_quick_chat": re.compile(r"^used$")}


def ensure_events_schema(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS ui_events ("
        " day TEXT NOT NULL, kind TEXT NOT NULL, key TEXT NOT NULL, role TEXT NOT NULL,"
        " n INTEGER NOT NULL DEFAULT 0, total REAL NOT NULL DEFAULT 0,"
        " PRIMARY KEY (day, kind, key, role))"
    )


def record_event(conn: sqlite3.Connection, kind: str, key: str, role: str, value: float = 0.0) -> bool:
    """개선 효과 기록 한 건 — 그날·종류·값·역할의 횟수와 합만 늘린다. 정해진 종류·모양이 아니면 버린다."""
    pattern = EVENT_KINDS.get(kind)
    if pattern is None or not pattern.match(key or "") or role not in ROLES:
        return False
    conn.execute(
        "INSERT INTO ui_events (day, kind, key, role, n, total) VALUES (date('now'), ?, ?, ?, 1, ?) "
        "ON CONFLICT(day, kind, key, role) DO UPDATE SET n = n + 1, total = total + excluded.total",
        (kind, key, role, float(value or 0)),
    )
    conn.commit()
    return True


def _events(conn: sqlite3.Connection, kind: str, since: str) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(
            "SELECT key, SUM(n) AS n, SUM(total) AS total FROM ui_events WHERE kind = ? AND day >= date('now', ?) "
            "GROUP BY key ORDER BY n DESC", (kind, since))]
    except sqlite3.OperationalError:
        return []


def _effect_report(conn: sqlite3.Connection, since: str) -> dict:
    searched = _events(conn, "menu_search", since)
    shown = sum(r["n"] for r in _events(conn, "wizard_shown", since))
    picks = {r["key"]: r["n"] for r in _events(conn, "wizard_pick", since)}
    quick_chat = sum(r["n"] for r in _events(conn, "home_quick_chat", since))
    resumed = _events(conn, "resume_after_failure", since)
    n_res = sum(r["n"] for r in resumed)
    runs = conn.execute("SELECT COUNT(*) FROM pipeline_runs WHERE status = 'completed' AND finished_at >= datetime('now', ?)",
                        (since,)).fetchone()[0]
    try:
        answered = conn.execute("SELECT COUNT(DISTINCT f.pipeline_run_id) FROM run_feedback f JOIN pipeline_runs r ON r.id = f.pipeline_run_id "
                                "WHERE r.status = 'completed' AND r.finished_at >= datetime('now', ?)", (since,)).fetchone()[0]
    except sqlite3.OperationalError:
        answered = 0
    # 가입 시각은 users에 없다 — 계정을 만든 감사 기록(`user_created`)의 시각을 쓴다(그 전에 만든 계정은 세지 않는다)
    joined = conn.execute(
        "SELECT a.subject_id AS uid, MIN(a.created_at) AS created_at FROM audit_log a WHERE a.action = 'user_created' "
        "AND a.subject_type = 'user' GROUP BY a.subject_id HAVING MIN(a.created_at) >= datetime('now', ?)", (since,)).fetchall()
    first = [h for h in (_hours(r["created_at"], conn.execute(
        "SELECT MIN(created_at) FROM briefs WHERE submitted_by = ?", (r["uid"],)).fetchone()[0]) for r in joined) if h is not None]
    new_users = len(joined)
    return {
        "menu_search": searched[:10],
        "wizard": {"shown": shown, "picked_first": picks.get("first", 0), "picked_other": picks.get("other", 0),
                   "accept_rate": round(picks.get("first", 0) / shown, 3) if shown else None,
                   "quick_chat": quick_chat},
        "resume": {"n": n_res, "mean_hours": round(sum(r["total"] for r in resumed) / n_res, 2) if n_res else None},
        "feedback": {"completed_runs": runs, "answered": answered, "rate": round(answered / runs, 3) if runs else None},
        "first_request": {**_quantiles(first), "new_users": new_users},
    }


def record_screen_view(conn: sqlite3.Connection, screen: str, role: str) -> bool:
    """화면을 한 번 열었다 — 그날·그 화면·그 역할의 합계만 1 늘린다. 이상한 이름은 버린다."""
    if not _SCREEN_RE.match(screen or "") or role not in ROLES:
        return False
    conn.execute(
        "INSERT INTO ui_screen_views (day, screen, role, views) VALUES (date('now'), ?, ?, 1) "
        "ON CONFLICT(day, screen, role) DO UPDATE SET views = views + 1",
        (screen, role),
    )
    conn.commit()
    return True


def _hours(a: str | None, b: str | None) -> float | None:
    if not a or not b:
        return None
    try:
        start = datetime.fromisoformat(str(a).replace("Z", "").replace("T", " ")[:19])
        end = datetime.fromisoformat(str(b).replace("Z", "").replace("T", " ")[:19])
    except ValueError:
        return None
    h = (end - start).total_seconds() / 3600
    return h if h >= 0 else None


def _quantiles(values: list[float]) -> dict:
    if not values:
        return {"n": 0, "median_hours": None, "p75_hours": None}
    v = sorted(values)

    def q(p: float) -> float:
        i = (len(v) - 1) * p
        lo, hi = int(i), min(int(i) + 1, len(v) - 1)
        return round(v[lo] + (v[hi] - v[lo]) * (i - lo), 2)

    return {"n": len(v), "median_hours": q(0.5), "p75_hours": q(0.75)}


def report(conn: sqlite3.Connection, days: int = 30) -> dict:
    days = max(1, min(int(days), 365))
    since = f"-{days} days"
    # 첫 결과까지
    rows = conn.execute(
        "SELECT b.id, b.created_at, (SELECT MIN(d.created_at) FROM deliverables d JOIN tasks t ON t.id = d.task_id "
        " WHERE t.brief_id = b.id) AS first_at FROM briefs b WHERE b.created_at >= datetime('now', ?)",
        (since,),
    ).fetchall()
    first = [h for h in (_hours(r["created_at"], r["first_at"]) for r in rows) if h is not None]
    first_result = {**_quantiles(first), "requests": len(rows),
                    "reached_ratio": round(len(first) / len(rows), 3) if rows else None}
    # 결재 대기
    decided = conn.execute(
        "SELECT a.pending_since, MIN(l.created_at) AS decided_at FROM approvals a JOIN audit_log l "
        "ON l.subject_type = 'approval' AND l.subject_id = a.id AND l.action IN ('approval_approved', 'approval_rejected') "
        "WHERE l.created_at >= datetime('now', ?) GROUP BY a.id",
        (since,),
    ).fetchall()
    waits = [h for h in (_hours(r["pending_since"], r["decided_at"]) for r in decided) if h is not None]
    waiting_long = conn.execute(
        "SELECT COUNT(*) FROM approvals WHERE status = 'pending' AND pending_since IS NOT NULL "
        "AND pending_since <= datetime('now', '-2 days')"
    ).fetchone()[0]
    approval = {**_quantiles(waits), "waiting_over_2_days": waiting_long}
    # 재작업률 — 사람이 결재로 결정한 결과물
    decided_d = conn.execute(
        "SELECT a.status FROM approvals a WHERE a.subject_type IN ('deliverable', 'pipeline_run_stage') "
        "AND a.status IN ('approved', 'rejected') AND EXISTS (SELECT 1 FROM audit_log l WHERE l.subject_type = 'approval' "
        "AND l.subject_id = a.id AND l.created_at >= datetime('now', ?))",
        (since,),
    ).fetchall()
    rejected = sum(1 for r in decided_d if r["status"] == "rejected")
    rework = {"decided": len(decided_d), "rejected": rejected,
              "rate": round(rejected / len(decided_d), 3) if decided_d else None}
    # 화면 사용
    try:
        screens = [dict(r) for r in conn.execute(
            "SELECT screen, SUM(views) AS views, "
            + ", ".join(f"SUM(CASE WHEN role = '{r}' THEN views ELSE 0 END) AS {r}" for r in ROLES)
            + " FROM ui_screen_views WHERE day >= date('now', ?) GROUP BY screen ORDER BY views DESC",
            (since,),
        )]
    except sqlite3.OperationalError:
        screens = []
    return {"days": days, "first_result": first_result, "approval": approval, "rework": rework, "screens": screens,
            "effect": _effect_report(conn, since)}
