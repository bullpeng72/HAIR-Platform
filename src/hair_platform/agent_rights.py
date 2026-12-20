"""세 권한이 한 에이전트에 모였나(2026-12-19, 운영 표준 SEC-02).

민감 자료 접근·믿을 수 없는 바깥 콘텐츠 처리·바깥으로 전송 — 이 셋이 한 에이전트에 모이면, 바깥 글에 숨은 지시가 사내 자료를
밖으로 빼낼 수 있다. 쓰기 도구는 바깥 자료를 읽은 실행에서 이미 막히고 사람 승인으로 넘어간다(`tool_requests.guard`). 남는 길은
**쓰기 도구로 치지 않는 전송**이다: 웹 검색어와 외부 MCP 서버에 보내는 질의에도 사내 자료가 실려 나갈 수 있다. 그래서 전송 도구가
모두 쓰기 도구이거나 '사람 확인'이면 `guarded`, 하나라도 아니면 알린다. 막지는 않는다.

도구의 쓰기 표시(`tool_pool.side_effects`)가 꺼진 사용자 Python 도구가 무엇을 보내는지는 알 수 없어 세지 않는다.
"""

from __future__ import annotations

import json
import sqlite3

_WEB = {"tavily_search", "tavily_news_search"}
_PRIVATE = {"database_query", "mail_inbox_read", "calendar_read"}
_KNOWLEDGE = "vectordb_search"  # 공개 범위를 좁혔거나 로컬 모델 전용인 문서가 있을 때만 민감 자료로 본다


def _restricted_knowledge(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM documents WHERE COALESCE(visibility, 'all') != 'all' OR local_only = 1 LIMIT 1").fetchone() is not None


def three_rights(conn: sqlite3.Connection, agent_id: int) -> dict:
    """{sensitive, untrusted, outbound: 도구 이름들, all: 셋이 다 있나, guarded: 전송이 모두 사람 확인을 거치나, open: 확인 없이 나가는 도구}."""
    a = conn.execute("SELECT skill_tags, mcp_servers FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    if a is None:
        raise LookupError("agent_not_found")
    skills = set(json.loads(a["skill_tags"] or "[]"))
    ids = {r[0] for r in conn.execute("SELECT tool_pool_id FROM agent_tool_links WHERE agent_id = ?", (agent_id,))}
    for s in conn.execute("SELECT name, default_tool_pool_ids FROM skill_pool"):
        if s["name"] in skills:
            ids.update(json.loads(s["default_tool_pool_ids"] or "[]"))
    sensitive, untrusted, outbound, unguarded = [], [], [], []
    for t in conn.execute("SELECT id, name, kind, config, side_effects, approval FROM tool_pool WHERE is_active = 1 ORDER BY id").fetchall():
        if t["id"] not in ids:
            continue
        native = (json.loads(t["config"] or "{}") or {}).get("native_id") if t["kind"] == "native" else None
        if native in _PRIVATE or (native == _KNOWLEDGE and _restricted_knowledge(conn)):
            sensitive.append(t["name"])
        if native in _WEB or native in _PRIVATE or t["kind"] in ("mcp_stdio", "mcp_remote"):
            untrusted.append(t["name"])
        if native in _WEB or t["kind"] == "mcp_remote" or t["side_effects"]:
            outbound.append(t["name"])
            if not t["side_effects"] and t["approval"] != "ask":
                unguarded.append(t["name"])
    if json.loads(a["mcp_servers"] or "[]"):  # 에이전트에 직접 붙인 MCP 서버 — 무엇을 하는지 몰라 쓰기 도구로 다룬다(늘 확인)
        untrusted.append("직접 붙인 MCP 서버")
        outbound.append("직접 붙인 MCP 서버")
    everything = bool(sensitive and untrusted and outbound)
    return {"sensitive": sensitive, "untrusted": untrusted, "outbound": outbound, "all": everything, "guarded": not unguarded,
            "open": unguarded}


def warning(conn: sqlite3.Connection, agent_id: int) -> str | None:
    """포트폴리오·개요의 위험 신호 한 줄 — 셋이 모였고 확인 없이 나가는 길이 있을 때만."""
    r = three_rights(conn, agent_id)
    return f"민감 자료·바깥 콘텐츠·외부 전송이 모임 — 확인 없이 나가는 도구: {', '.join(r['open'])}" if r["all"] and not r["guarded"] else None
