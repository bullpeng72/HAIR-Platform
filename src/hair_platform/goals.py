"""업무를 목표에 잇기(2026-12-01, AI Native Phase N — 6번).

업무 요청·파이프라인을 회사 목표(예: "고객 응대 시간 30% 단축")에 이을 방법이 없어, AI를 쓴 가치(아낀 시간·비용)를 목표별로 볼 수
없었다. 목표를 만들고(admin·manager), 업무 요청과 파이프라인을 목표에 이으면 목표마다 요청·끝난 일·아낀 시간·비용·순가치를 모은다.

- 값은 새로 계산하지 않는다: 아낀 시간·순가치는 프로세스 성과(`process_metrics.overview`의 파이프라인별 값), 비용은 자원 운용
  (`resource_lifecycle.task_costs` — 인건비 추정·기록, AI 실측)을 그대로 더한다.
- 목표·연결은 운영 데이터라 초기화(`hair reset-data`) 때 지운다. 표는 외래 키 없이 번호만 둔다(사람·요청을 지워도 막히지 않게).
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    target_note TEXT NOT NULL DEFAULT '',
    is_active INTEGER NOT NULL DEFAULT 1,
    created_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    for table in ("briefs", "pipeline_templates"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}  # noqa: S608 — 고정 이름
        if "goal_id" not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN goal_id INTEGER")  # noqa: S608 — 고정 이름


def list_goals(conn: sqlite3.Connection, include_inactive: bool = False) -> list[dict]:
    rows = conn.execute("SELECT * FROM goals" + ("" if include_inactive else " WHERE is_active = 1") + " ORDER BY is_active DESC, id").fetchall()
    return [dict(r) for r in rows]


def _clean_name(name: str) -> str:
    name = (name or "").strip()[:80]
    if not name:
        raise ValueError("empty_goal_name")
    return name


def create_goal(conn: sqlite3.Connection, actor_id: int, name: str, description: str = "", target_note: str = "") -> dict:
    from hair_platform import audit

    name = _clean_name(name)
    if conn.execute("SELECT 1 FROM goals WHERE name = ? AND is_active = 1", (name,)).fetchone():
        raise ValueError("goal_name_taken")
    gid = conn.execute("INSERT INTO goals (name, description, target_note, created_by) VALUES (?, ?, ?, ?)",
                       (name, (description or "")[:500], (target_note or "")[:200], actor_id)).lastrowid
    audit.record(conn, actor_id, "goal_created", "goal", gid, after={"name": name})
    conn.commit()
    return dict(conn.execute("SELECT * FROM goals WHERE id = ?", (gid,)).fetchone())


def update_goal(conn: sqlite3.Connection, actor_id: int, goal_id: int, **fields) -> dict:
    from hair_platform import audit

    row = conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone()
    if row is None:
        raise LookupError("goal_not_found")
    new = {"name": row["name"], "description": row["description"], "target_note": row["target_note"], "is_active": row["is_active"]}
    if "name" in fields and fields["name"] is not None:
        new["name"] = _clean_name(fields["name"])
    for key, limit in (("description", 500), ("target_note", 200)):
        if fields.get(key) is not None:
            new[key] = str(fields[key])[:limit]
    if fields.get("is_active") is not None:
        new["is_active"] = 1 if fields["is_active"] else 0
    conn.execute("UPDATE goals SET name = ?, description = ?, target_note = ?, is_active = ? WHERE id = ?",
                 (new["name"], new["description"], new["target_note"], new["is_active"], goal_id))
    audit.record(conn, actor_id, "goal_updated", "goal", goal_id, before=dict(row), after=new)
    conn.commit()
    return dict(conn.execute("SELECT * FROM goals WHERE id = ?", (goal_id,)).fetchone())


def _check_goal(conn: sqlite3.Connection, goal_id: int | None) -> None:
    if goal_id is not None and not conn.execute("SELECT 1 FROM goals WHERE id = ? AND is_active = 1", (goal_id,)).fetchone():
        raise LookupError("goal_not_found")


def set_brief_goal(conn: sqlite3.Connection, actor_id: int, brief_id: int, goal_id: int | None) -> None:
    from hair_platform import audit

    if conn.execute("SELECT 1 FROM briefs WHERE id = ?", (brief_id,)).fetchone() is None:
        raise LookupError("brief_not_found")
    _check_goal(conn, goal_id)
    conn.execute("UPDATE briefs SET goal_id = ? WHERE id = ?", (goal_id, brief_id))
    audit.record(conn, actor_id, "goal_linked", "brief", brief_id, after={"goal_id": goal_id})
    conn.commit()


def set_template_goal(conn: sqlite3.Connection, actor_id: int, template_id: int, goal_id: int | None) -> list[str]:
    """파이프라인을 목표에 잇는다. 가치 가설 카드에 빈칸이 있으면 막지 않고 그 이름을 돌려준다(화면이 알리고 월간 포트폴리오에
    표시된다 — 2026-12-19, VAL-01·03. 예전엔 막았다). 낮은 위험 자동 승인 켜기는 지금도 카드를 다 채워야 한다."""
    from hair_platform import audit, value_hypothesis

    if conn.execute("SELECT 1 FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone() is None:
        raise LookupError("pipeline_template_not_found")
    _check_goal(conn, goal_id)
    conn.execute("UPDATE pipeline_templates SET goal_id = ? WHERE id = ?", (goal_id, template_id))
    audit.record(conn, actor_id, "goal_linked", "pipeline_template", template_id, after={"goal_id": goal_id})
    conn.commit()
    return value_hypothesis.get(conn, template_id)["missing"] if goal_id is not None else []


def report(conn: sqlite3.Connection, days: int = 90) -> dict:
    """목표마다 — 이은 업무 요청·할 일(끝남/진행), 이은 파이프라인의 끝난 실행·아낀 시간·순가치(프로세스 성과), 비용(자원 운용)."""
    from hair_platform import process_metrics, resource_lifecycle

    ov = process_metrics.overview(conn, days)
    by_tpl = {t["template_id"]: t for t in ov["templates"]}
    costs = resource_lifecycle.task_costs(conn)
    out = []
    for g in list_goals(conn, include_inactive=True):
        briefs = [r[0] for r in conn.execute("SELECT id FROM briefs WHERE goal_id = ?", (g["id"],))]
        tasks = conn.execute(
            "SELECT id, status FROM tasks WHERE brief_id IN (SELECT id FROM briefs WHERE goal_id = ?)", (g["id"],)).fetchall()
        tpls = [r[0] for r in conn.execute("SELECT id FROM pipeline_templates WHERE goal_id = ?", (g["id"],))]
        tstats = [by_tpl[t] for t in tpls if t in by_tpl]
        hours = [t["baseline_hours_covered"] for t in tstats if t.get("baseline_hours_covered")]
        nets = [t["net_value"] for t in tstats if t.get("net_value") is not None]
        net_hours = [t["net_hours"] for t in tstats if t.get("net_hours") is not None]  # 순효과(EVD-07)
        task_cost = [costs[t["id"]] for t in tasks if t["id"] in costs]
        out.append({
            **g,
            "briefs": len(briefs), "tasks_done": sum(1 for t in tasks if t["status"] == "done"),
            "tasks_open": sum(1 for t in tasks if t["status"] != "done"),
            "pipelines": len(tpls), "pipeline_runs": sum(t.get("runs", 0) for t in tstats),
            "hours_saved": round(sum(hours), 1) if hours else None,
            "net_value": round(sum(nets), 2) if nets else None,
            "net_hours": round(sum(net_hours), 1) if net_hours else None,
            "ai_cost": round(sum(c["ai_cost"] for c in task_cost), 2),
            "labor_cost": round(sum(c["labor_estimated"] + c["labor_logged"] for c in task_cost), 2),
        })
    return {"period_days": days, "goals": out, "hourly_cost": ov["total"].get("hourly_cost")}
