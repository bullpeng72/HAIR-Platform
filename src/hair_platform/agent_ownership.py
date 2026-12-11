"""에이전트의 책임자·소속 부서·자율 등급(2026-12-11).

에이전트에게는 직급·상사·결재권이 없다. 대신 그 에이전트가 한 일에 책임지는 **사람**(책임자)과 비용·관리를 맡는 **소속 부서**(비우면 전사
공용)를 둔다. 책임자를 정하지 않은 에이전트(기본 에이전트)는 관리자가 책임진다.

자율 등급 — 바깥에 쓰거나 실행하는 도구(메일 보내기·파일 쓰기 등)를 어디까지 혼자 쓰나. `tool_requests.guard`가 실행 직전에 본다.
- draft(초안만): 쓰지 못한다. 글로 제안만 한다.
- review(검토 후 사용): 쓸 때마다 사람이 확인한다. 새로 만든 에이전트의 기본값.
- auto(자동 실행): 도구마다 정한 설정대로. 지금까지 쓰던 에이전트는 이 등급이라 달라지지 않는다.

올리는 것은 관리자만 하고, 성적이 모자라면 이유를 적어야 한다. 내리는 것은 매니저·책임자도 할 수 있다(안전한 쪽)."""

from __future__ import annotations

import sqlite3

from hair_platform import audit

LEVELS = {"draft": "초안만", "review": "검토 후 사용", "auto": "자동 실행"}
_RANK = {k: i for i, k in enumerate(LEVELS)}
MIN_RESULTS, MIN_PASS_RATE, MIN_DECIDED, MIN_APPROVAL_RATE = 10, 0.8, 5, 0.8


def _agent(conn: sqlite3.Connection, agent_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if row is None:
        raise LookupError("에이전트를 찾을 수 없습니다")
    return row


def can_own(conn: sqlite3.Connection, user_id: int | None) -> bool:
    return conn.execute("SELECT 1 FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'", (user_id,)).fetchone() is not None


def new_agent(conn: sqlite3.Connection, agent_id: int, owner_user_id: int) -> None:
    """새로 만든 에이전트 — 만든 사람이 책임자, 등급은 '검토 후 사용'. 커밋하지 않는다."""
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, autonomy = 'review' WHERE id = ?", (owner_user_id, agent_id))


def set_ownership(conn: sqlite3.Connection, actor_id: int, agent_id: int, owner_user_id: int | None, org_unit_id: int | None) -> dict:
    a = _agent(conn, agent_id)
    if owner_user_id is not None and owner_user_id != a["owner_user_id"] and not can_own(conn, owner_user_id):
        raise ValueError("책임자는 쓰는 중인 계정이어야 합니다(열람자는 안 됩니다)")
    if org_unit_id is not None and conn.execute("SELECT 1 FROM org_units WHERE id = ? AND is_active = 1", (org_unit_id,)).fetchone() is None:
        raise ValueError("부서를 찾을 수 없습니다")
    new = {"owner_user_id": owner_user_id, "org_unit_id": org_unit_id}
    conn.execute("UPDATE agent_pool SET owner_user_id = ?, org_unit_id = ? WHERE id = ?", (owner_user_id, org_unit_id, agent_id))
    audit.record(conn, actor_id, "agent_owner_changed", "agent_pool", agent_id, before={k: a[k] for k in new}, after=new)
    conn.commit()
    return {"id": agent_id, **new}


# ---------------------------------------------------------------- 책임자가 자리를 옮기거나 나갈 때

def owned(conn: sqlite3.Connection, user_id: int | None, unit_id: int | None = None) -> list[dict]:
    """그 사람이 책임지는 쓰는 중인 에이전트. `unit_id`를 주면 그 부서 소속만."""
    if user_id is None:
        return []
    return [dict(r) for r in conn.execute(
        "SELECT id, COALESCE(name, role_name) AS name FROM agent_pool WHERE owner_user_id = ? AND status != 'deprecated' "
        "AND (? IS NULL OR org_unit_id = ?) ORDER BY id", (user_id, unit_id, unit_id))]


def hand_over(conn: sqlite3.Connection, actor_id: int, agents: list[dict], to_user: int | None) -> None:
    """책임자를 넘긴다(커밋하지 않는다). 넘길 것이 있는데 받을 사람이 없으면 ValueError."""
    if not agents:
        return
    names = ", ".join(a["name"] for a in agents[:3]) + (f" 외 {len(agents) - 3}개" if len(agents) > 3 else "")
    if to_user is None:
        raise ValueError(f"이 사람이 책임지는 에이전트 {len(agents)}개({names})가 있습니다 — 인사 발령에서 새 책임자를 고르세요")
    if not can_own(conn, to_user):
        raise ValueError("에이전트의 새 책임자는 쓰는 중인 계정이어야 합니다(열람자는 안 됩니다)")
    for a in agents:
        before = _agent(conn, a["id"])["owner_user_id"]
        conn.execute("UPDATE agent_pool SET owner_user_id = ? WHERE id = ?", (to_user, a["id"]))
        audit.record(conn, actor_id, "agent_owner_changed", "agent_pool", a["id"], before={"owner_user_id": before}, after={"owner_user_id": to_user})


def inbox_items(conn: sqlite3.Connection, role: str) -> list[dict]:
    """책임자의 계정이 꺼졌거나 열람자가 된 에이전트 — 관리자에게."""
    if role != "admin":
        return []
    rows = conn.execute("SELECT a.id, COALESCE(a.name, a.role_name) AS name FROM agent_pool a LEFT JOIN users u ON u.id = a.owner_user_id "
                        "WHERE a.owner_user_id IS NOT NULL AND a.status != 'deprecated' AND (u.id IS NULL OR u.is_active = 0 OR u.role = 'viewer')").fetchall()
    return [{"type": "agent_without_owner", "agents": [r["name"] for r in rows], "ids": [r["id"] for r in rows]}] if rows else []


# ---------------------------------------------------------------- 자율 등급

def level_of(conn: sqlite3.Connection, agent_id: int | None) -> str:
    """이 에이전트의 등급. 모르면 'auto'(에이전트가 하는 일이 아니다 — 도구 설정대로), 읽지 못하면 'review'(안전한 쪽)."""
    if agent_id is None:
        return "auto"
    try:
        row = conn.execute("SELECT autonomy FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    except sqlite3.Error:
        return "review"
    return row[0] if row is not None and row[0] in LEVELS else "auto" if row is None else "review"


def evidence(conn: sqlite3.Connection, agent_id: int) -> dict:
    """자동 실행으로 올려도 되나 — 책임자·자동 평가 통과율·사람의 승인률(최근 180일)."""
    from hair_platform import agent_changes, agent_evaluation

    a = _agent(conn, agent_id)
    score = agent_evaluation.aggregate_agent_score(conn, agent_id) or {}
    start, end = (r for r in conn.execute("SELECT datetime('now', '-180 days'), datetime('now', '+1 minute')").fetchone())
    recent = agent_changes.window_summary(conn, agent_id, start, end)
    n, rate = score.get("sample_count") or 0, score.get("pass_rate")
    checks = [
        {"label": "책임자", "ok": can_own(conn, a["owner_user_id"]), "now": "정함" if a["owner_user_id"] else "정하지 않음", "need": "쓰는 중인 계정"},
        {"label": "자동 평가 결과물", "ok": n >= MIN_RESULTS, "now": f"{n}건", "need": f"{MIN_RESULTS}건 이상"},
        {"label": "자동 평가 통과율", "ok": rate is not None and rate >= MIN_PASS_RATE, "now": "없음" if rate is None else f"{rate:.0%}", "need": f"{MIN_PASS_RATE:.0%} 이상"},
        {"label": "사람의 승인률(결재 " + f"{recent['decided']}건)", "ok": recent["decided"] >= MIN_DECIDED and (recent["approval_rate"] or 0) >= MIN_APPROVAL_RATE,
         "now": "없음" if recent["approval_rate"] is None else f"{recent['approval_rate']:.0%}", "need": f"{MIN_DECIDED}건 이상, {MIN_APPROVAL_RATE:.0%} 이상"},
    ]
    return {"level": a["autonomy"], "checks": checks, "ready": all(c["ok"] for c in checks)}


def set_level(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int, level: str, reason: str = "") -> dict:
    a = _agent(conn, agent_id)
    if level not in LEVELS:
        raise ValueError("없는 등급입니다")
    up = _RANK[level] > _RANK.get(a["autonomy"], 0)
    if up and user["role"] != "admin":
        raise PermissionError("자율 등급은 관리자만 올릴 수 있습니다")
    if not up and user["role"] not in ("admin", "manager") and a["owner_user_id"] != user["id"]:
        raise PermissionError("관리자·매니저나 책임자만 등급을 내릴 수 있습니다")
    if up and level == "auto":
        short = [c["label"] for c in evidence(conn, agent_id)["checks"] if not c["ok"]]
        if short and not reason.strip():
            raise ValueError("아직 기준에 못 미칩니다(" + ", ".join(short) + ") — 그래도 올리려면 이유를 적으세요")
    conn.execute("UPDATE agent_pool SET autonomy = ? WHERE id = ?", (level, agent_id))
    audit.record(conn, user["id"], "agent_autonomy_changed", "agent_pool", agent_id, before={"autonomy": a["autonomy"]}, after={"autonomy": level, "reason": reason.strip()[:300]})
    conn.commit()
    return {"id": agent_id, "autonomy": level}
