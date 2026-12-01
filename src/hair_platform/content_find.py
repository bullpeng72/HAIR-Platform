"""내용으로 찾기(2026-11-30, 사용성 — 메뉴 찾기 Ctrl+K).

메뉴 찾기는 화면 이름과 이용 가이드만 찾아, 지난 대화·업무 요청·결과물은 화면마다 표 필터로 하나씩 열어 찾아야 했다.
여기서는 **새 권한 판정을 만들지 않는다** — 각 목록이 이미 쓰는 함수(대화 목록, 업무 요청 목록의 관계 판정, 갤러리)를
그대로 불러 그 결과 안에서만 글자를 찾는다. 그래서 목록에서 못 보는 것은 여기서도 나오지 않는다.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from hair_platform import conversations, deliverables

_MAX_Q = 100
_SNIPPET = 80


def _like(q: str) -> str:
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _snippet(text: str | None, q: str) -> str:
    """찾은 글자 둘레 한 줄(줄바꿈·연속 공백은 한 칸으로)."""
    flat = re.sub(r"\s+", " ", text or "").strip()
    i = flat.lower().find(q.lower())
    if i < 0:
        return flat[:_SNIPPET]
    start = max(0, i - 25)
    return ("…" if start else "") + flat[start:start + _SNIPPET] + ("…" if start + _SNIPPET < len(flat) else "")


def find(conn: sqlite3.Connection, user: sqlite3.Row, q: str, limit: int = 5) -> dict[str, Any]:
    q = (q or "").strip()[:_MAX_Q]
    if len(q) < 2:
        return {"q": q, "conversations": [], "briefs": [], "deliverables": []}
    like = _like(q)
    uid, role = user["id"], user["role"]

    # 대화 — 내가 볼 수 있는 대화(목록과 같은 함수) 안에서 제목·메시지
    visible = {c["id"]: c for c in conversations.list_conversations_for_user(conn, uid)}
    conv_hits: list[dict] = []
    if visible:
        marks = ",".join("?" * len(visible))
        rows = conn.execute(
            f"""SELECT c.id, c.title,
                       (SELECT m.content FROM conversation_messages m WHERE m.conversation_id = c.id
                          AND m.content LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT 1) AS hit
                FROM conversations c WHERE c.id IN ({marks})
                  AND (c.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM conversation_messages m2
                       WHERE m2.conversation_id = c.id AND m2.content LIKE ? ESCAPE '\\'))
                ORDER BY c.id DESC LIMIT ?""",
            (like, *visible.keys(), like, like, limit),
        ).fetchall()
        conv_hits = [{"id": r["id"], "title": r["title"] or "대화 #" + str(r["id"]),
                      "snippet": _snippet(r["hit"] or r["title"], q)} for r in rows]

    # 업무 요청 — admin·manager는 전체, 그 밖은 내가 낸 것 + 확정 배정으로 이어진 것(/api/briefs와 같은 기준 — list_my_work)
    if role in ("admin", "manager"):
        brief_rows = conn.execute(
            "SELECT id, raw_text FROM briefs WHERE raw_text LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT ?", (like, limit)).fetchall()
    else:
        related = {w["brief_id"] for w in deliverables.list_my_work(conn, uid, 500, 0)}
        brief_rows = conn.execute(
            "SELECT id, raw_text, submitted_by FROM briefs WHERE raw_text LIKE ? ESCAPE '\\' ORDER BY id DESC LIMIT 200",
            (like,)).fetchall()
        brief_rows = [r for r in brief_rows if r["submitted_by"] == uid or r["id"] in related][:limit]
    brief_hits = [{"id": r["id"], "title": _snippet(r["raw_text"], "")[:40], "snippet": _snippet(r["raw_text"], q)}
                  for r in brief_rows]

    # 결과물 — 갤러리와 같은 함수·같은 권한 조건에 글자 포함만 더함
    gal = deliverables.list_deliverables_gallery(conn, uid, role, limit=limit, q=q)
    deliv_hits = []
    for d in gal["items"]:
        full = conn.execute("SELECT content FROM deliverables WHERE id = ?", (d["id"],)).fetchone()
        deliv_hits.append({"id": d["id"], "task_id": d["task_id"], "title": d.get("task_role_name") or "결과물 #" + str(d["id"]),
                           "snippet": _snippet(full["content"] if full else d.get("preview"), q)})
    return {"q": q, "conversations": conv_hits, "briefs": brief_hits, "deliverables": deliv_hits}
