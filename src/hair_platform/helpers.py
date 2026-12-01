"""내 도우미(2026-12-01, AI Native Phase N — 5번).

에이전트·스킬은 admin·manager만 만들어, 일을 가장 잘 아는 구성원이 자기 일에 맞춘 AI를 쓸 수 없었다. 구성원은 **내 도우미**
(이름 + 일하는 방식 지시 + 고른 스킬 하나)를 만들어 **자기 대화에서만** 쓴다 — 대화창에서 도우미를 고르면 그 메시지에 대한 기본
AI 응답에 지시가 붙고, 화면이 스킬을 그 도우미의 스킬로 맞춘다.

- 다른 사람에게는 보이지 않는다: 에이전트 표(`agent_pool`)에 넣지 않아 매칭·팀·파이프라인·멘션 후보에 섞이지 않는다(그 표를 읽는
  곳이 80곳이 넘어 "남의 비공개 에이전트"를 빠짐없이 가리기가 위험했다).
- 함께 쓰고 싶으면 **공유 요청** → admin 인박스 → admin이 **에이전트로 만들기**(기존 직접 생성 경로, 온보딩 승인 대기로 시작).
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS personal_helpers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    instructions TEXT NOT NULL,
    skill TEXT,
    share_status TEXT NOT NULL DEFAULT 'private' CHECK (share_status IN ('private', 'requested', 'shared')),
    agent_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""
MAX_HELPERS = 20


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(conversation_messages)")}
    if "helper_id" not in cols:
        conn.execute("ALTER TABLE conversation_messages ADD COLUMN helper_id INTEGER")


def list_mine(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM personal_helpers WHERE user_id = ? ORDER BY id", (user_id,))]


def _check(conn: sqlite3.Connection, name: str, instructions: str, skill: str | None) -> tuple[str, str, str | None]:
    name, instructions = (name or "").strip()[:60], (instructions or "").strip()[:4000]
    if not name:
        raise ValueError("empty_helper_name")
    if not instructions:
        raise ValueError("empty_helper_instructions")
    skill = (skill or "").strip() or None
    if skill and not conn.execute("SELECT 1 FROM skill_pool WHERE name = ?", (skill,)).fetchone():
        raise ValueError("skill_not_found")
    return name, instructions, skill


def create(conn: sqlite3.Connection, user_id: int, name: str, instructions: str, skill: str | None = None) -> dict:
    name, instructions, skill = _check(conn, name, instructions, skill)
    if conn.execute("SELECT COUNT(*) FROM personal_helpers WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_HELPERS:
        raise ValueError("too_many_helpers")
    hid = conn.execute("INSERT INTO personal_helpers (user_id, name, instructions, skill) VALUES (?, ?, ?, ?)",
                       (user_id, name, instructions, skill)).lastrowid
    conn.commit()
    return dict(conn.execute("SELECT * FROM personal_helpers WHERE id = ?", (hid,)).fetchone())


def _own(conn: sqlite3.Connection, user_id: int, helper_id: int):
    row = conn.execute("SELECT * FROM personal_helpers WHERE id = ? AND user_id = ?", (helper_id, user_id)).fetchone()
    if row is None:
        raise LookupError("helper_not_found")  # 남의 도우미도 "없음"으로(있는지조차 알리지 않는다)
    return row


def update(conn: sqlite3.Connection, user_id: int, helper_id: int, name: str, instructions: str, skill: str | None) -> dict:
    _own(conn, user_id, helper_id)
    name, instructions, skill = _check(conn, name, instructions, skill)
    conn.execute("UPDATE personal_helpers SET name = ?, instructions = ?, skill = ?, updated_at = datetime('now') WHERE id = ?",
                 (name, instructions, skill, helper_id))
    conn.commit()
    return dict(conn.execute("SELECT * FROM personal_helpers WHERE id = ?", (helper_id,)).fetchone())


def delete(conn: sqlite3.Connection, user_id: int, helper_id: int) -> None:
    _own(conn, user_id, helper_id)
    conn.execute("UPDATE conversation_messages SET helper_id = NULL WHERE helper_id = ?", (helper_id,))
    conn.execute("DELETE FROM personal_helpers WHERE id = ?", (helper_id,))
    conn.commit()


def helper_for_message(conn: sqlite3.Connection, message_row) -> dict | None:
    """그 메시지에 고른 도우미 — 메시지를 쓴 사람의 것일 때만(남의 도우미 번호를 보내도 쓰이지 않는다)."""
    keys = message_row.keys() if hasattr(message_row, "keys") else []
    hid = message_row["helper_id"] if "helper_id" in keys else None
    if not hid or message_row["author_type"] != "human":
        return None
    row = conn.execute("SELECT * FROM personal_helpers WHERE id = ? AND user_id = ?", (hid, message_row["author_id"])).fetchone()
    return dict(row) if row else None


def instructions_block(helper: dict) -> str:
    return ("[내 도우미 「" + helper["name"] + "」 — 이 사람이 정한 일하는 방식입니다. 아래 지시를 따르되, 회사 규정·사실과 다르면 "
            "그 점을 말하세요.]\n" + helper["instructions"])


def request_share(conn: sqlite3.Connection, user_id: int, helper_id: int) -> None:
    row = _own(conn, user_id, helper_id)
    if row["share_status"] == "shared":
        raise ValueError("helper_already_shared")
    conn.execute("UPDATE personal_helpers SET share_status = 'requested' WHERE id = ?", (helper_id,))
    conn.commit()


def promote(conn: sqlite3.Connection, actor_id: int, helper_id: int) -> dict:
    """admin — 공유 요청된 도우미를 에이전트로(온보딩 승인 대기). 도우미는 그대로 두고 'shared'·agent_id만 표시한다."""
    from hair_platform import agent_runtime, audit

    row = conn.execute("SELECT * FROM personal_helpers WHERE id = ?", (helper_id,)).fetchone()
    if row is None:
        raise LookupError("helper_not_found")
    if row["share_status"] != "requested":
        raise ValueError("helper_not_requested")
    agent_id = agent_runtime.create_agent_directly(conn, actor_id, row["name"], [row["skill"]] if row["skill"] else [],
                                                   goal=row["instructions"][:500], backstory=row["instructions"])
    conn.execute("UPDATE personal_helpers SET share_status = 'shared', agent_id = ? WHERE id = ?", (agent_id, helper_id))
    audit.record(conn, actor_id, "helper_promoted", "personal_helpers", helper_id, after={"agent_id": agent_id})
    conn.commit()
    return {"helper_id": helper_id, "agent_id": agent_id}


def share_requests(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT h.id, h.name, h.skill, h.instructions, h.created_at, u.username AS owner_name FROM personal_helpers h "
        "LEFT JOIN users u ON u.id = h.user_id WHERE h.share_status = 'requested' ORDER BY h.id")]


def inbox_items(conn: sqlite3.Connection, role: str) -> list[dict]:
    if role != "admin":
        return []
    try:
        return [{"type": "helper_share_request", "helper_id": r["id"], "name": r["name"], "skill": r["skill"],
                 "owner_name": r["owner_name"], "summary": r["instructions"][:120]} for r in share_requests(conn)]
    except sqlite3.OperationalError:
        return []
