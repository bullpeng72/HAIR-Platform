"""사용 경험 지표(2026-12-07, UX 개선 P2-13) — UX 개선이 실제로 효과가 있었는지, 어떤 화면을 정리해도 되는지 숫자로 본다.

- **첫 결과까지** — 업무 요청을 낸 뒤 첫 결과물이 나오기까지 걸린 시간(중앙값·75%)과 결과까지 간 요청의 비율.
- **결재 대기** — 결재가 기다리기 시작한 때(`approvals.pending_since`)부터 결정(활동 기록 `approval_approved/rejected`)까지.
  지금 이틀 넘게 기다리는 결재 수.
- **재작업률** — 사람이 결정한 결과물 중 반려된 비율.
- **화면 사용** — 화면을 연 횟수(날·화면·역할별 합계만 — 누가 열었는지는 남기지 않는다). 쓰이지 않는 화면을 찾는 근거.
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
    return {"days": days, "first_result": first_result, "approval": approval, "rework": rework, "screens": screens}
