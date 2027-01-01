"""쓰는 중인 에이전트의 도구·MCP 서버 추가는 관리자가 확인한다(2026-12-11).

에이전트를 쓰기 시작할 때(온보딩)는 관리자 승인을 받는데, 그 뒤에는 매니저가 도구와 외부 서버를 바로 붙일 수 있었다 — 승인받은 것과
다른 일을 하는 에이전트가 될 수 있다. 관리자가 아닌 사람이 붙이면 요청으로 남고, 승인 전까지는 지금 설정대로 일한다. 떼는 것과 이름·
모델·지침 변경은 예전처럼 바로 된다(변경 기록에 남는다)."""

from __future__ import annotations

import json
import sqlite3

from hair_platform import audit, db

TOOL, MCP, SKILL, AGENT_SKILL = "tool_link", "mcp", "skill_tools", "agent_skill_link"


def needs_approval(conn: sqlite3.Connection, user: sqlite3.Row, agent_id: int) -> bool:
    row = conn.execute("SELECT status FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    return row is not None and row["status"] == "active" and user["role"] != "admin"


def adds_servers(conn: sqlite3.Connection, agent_id: int, servers: list[dict]) -> bool:
    """지금 없는 MCP 서버가 들어 있나(주소·인증 등 하나라도 다르면 새 서버)."""
    row = conn.execute("SELECT mcp_servers FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    now = json.loads(row["mcp_servers"] or "[]") if row else []

    def key(s: dict) -> str:
        return json.dumps({k: v for k, v in s.items() if v is not None}, sort_keys=True, ensure_ascii=False)

    return bool({key(s) for s in servers} - {key(s) for s in now})


def skill_adds_tools(conn: sqlite3.Connection, user: sqlite3.Row, skill_id: int, fields: dict) -> tuple[dict, int] | None:
    """관리자가 아닌 사람이 쓰는 중인 에이전트의 스킬에 도구나 다른 스킬을 더하나 → (요청할 내용, 그 스킬을 쓰는 에이전트 하나). 아니면 None."""
    if user["role"] == "admin":
        return None
    row = conn.execute("SELECT * FROM skill_pool WHERE id = ?", (skill_id,)).fetchone()
    if row is None:
        return None
    adds = {k: fields[k] for k in ("default_tool_pool_ids", "includes") if fields.get(k) and set(fields[k]) - set(json.loads(row[k] or "[]"))}
    if not adds:
        return None
    for a in conn.execute("SELECT id, skill_tags FROM agent_pool WHERE status = 'active' ORDER BY id"):
        if row["name"] in json.loads(a["skill_tags"] or "[]"):
            return {"skill_id": skill_id, **adds}, a["id"]
    return None


def request(conn: sqlite3.Connection, user_id: int, agent_id: int, kind: str, payload: dict) -> int:
    """요청을 남긴다(같은 요청이 기다리고 있으면 그것). 커밋한다."""
    body = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    row = conn.execute("SELECT id FROM agent_change_requests WHERE agent_id = ? AND kind = ? AND payload = ? AND status = 'pending'",
                       (agent_id, kind, body)).fetchone()
    if row is not None:
        return row[0]
    new_id = conn.execute("INSERT INTO agent_change_requests (agent_id, kind, payload, requested_by) VALUES (?, ?, ?, ?)",
                          (agent_id, kind, body, user_id)).lastrowid
    assert new_id is not None
    audit.record(conn, user_id, "agent_change_requested", "agent_pool", agent_id, after={"request_id": new_id, "kind": kind, **payload})
    conn.commit()
    return new_id


def _summary(conn: sqlite3.Connection, kind: str, payload: dict) -> str:
    if kind == TOOL:
        row = conn.execute("SELECT name FROM tool_pool WHERE id = ?", (payload["tool_pool_id"],)).fetchone()
        return f"도구 연결: {row[0] if row else '삭제된 도구'}"
    if kind == SKILL:
        row = conn.execute("SELECT name FROM skill_pool WHERE id = ?", (payload["skill_id"],)).fetchone()
        ids = payload.get("default_tool_pool_ids") or []
        tools = [r[0] for r in conn.execute(f"SELECT name FROM tool_pool WHERE id IN ({','.join('?' * len(ids))})", ids)]  # noqa: S608 — 물음표만
        return f"스킬 '{row[0] if row else '삭제된 스킬'}'에 연결(이 스킬을 쓰는 에이전트 모두): " + ", ".join([*tools, *(payload.get("includes") or [])])
    if kind == AGENT_SKILL:
        row = conn.execute("SELECT name FROM skill_pool WHERE id = ?", (payload["skill_id"],)).fetchone()
        return f"이 에이전트에 스킬 연결: {row[0] if row else '삭제된 스킬'}"
    return "MCP 서버: " + (", ".join(str(s.get("url") or s.get("command") or "?") for s in payload["mcp_servers"]) or "없음")


def pending(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in conn.execute(
            "SELECT q.*, COALESCE(a.name, a.role_name) AS agent_name, u.username AS requester FROM agent_change_requests q "
            "JOIN agent_pool a ON a.id = q.agent_id LEFT JOIN users u ON u.id = q.requested_by WHERE q.status = 'pending' ORDER BY q.id"):
        out.append({"id": r["id"], "agent_id": r["agent_id"], "agent_name": r["agent_name"], "requester": r["requester"],
                    "created_at": r["created_at"], "summary": _summary(conn, r["kind"], json.loads(r["payload"]))})
    return out


def decide(conn: sqlite3.Connection, user_id: int, request_id: int, approve: bool) -> dict:
    """승인하면 그때 붙인다. LookupError — 없는 요청, ValueError — 이미 처리됨 또는 붙일 수 없음."""
    row = conn.execute("SELECT * FROM agent_change_requests WHERE id = ?", (request_id,)).fetchone()
    if row is None:
        raise LookupError("요청을 찾을 수 없습니다")
    with db.transaction(conn):  # 붙이지 못하면 처리 표시도 되돌린다
        # 먼저 표시해 두 사람이 동시에 눌러도 한 번만 처리한다
        done = conn.execute("UPDATE agent_change_requests SET status = ?, decided_by = ?, decided_at = datetime('now') "
                            "WHERE id = ? AND status = 'pending'", ("approved" if approve else "rejected", user_id, request_id))
        if not done.rowcount:
            raise ValueError("이미 처리한 요청입니다")
        if approve:
            from hair_platform import agent_runtime, pool_registry

            payload = json.loads(row["payload"])
            if row["kind"] == TOOL:
                pool_registry.link_agent_tool(conn, user_id, row["agent_id"], payload["tool_pool_id"])
            elif row["kind"] == SKILL:
                pool_registry.update_skill(conn, user_id, payload.pop("skill_id"), **payload)
            elif row["kind"] == AGENT_SKILL:
                pool_registry.link_agent_skill(conn, user_id, row["agent_id"], payload["skill_id"])
            else:
                a = conn.execute("SELECT llm_provider, llm_model FROM agent_pool WHERE id = ?", (row["agent_id"],)).fetchone()
                agent_runtime.set_model_config(conn, row["agent_id"], user_id, a["llm_provider"], a["llm_model"], payload["mcp_servers"], exact=True)
        audit.record(conn, user_id, "agent_change_approved" if approve else "agent_change_rejected", "agent_pool", row["agent_id"],
                     after={"request_id": request_id})
    return {"id": request_id, "status": "approved" if approve else "rejected"}
