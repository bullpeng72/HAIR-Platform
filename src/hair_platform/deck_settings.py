"""발표자료 생성 옵션 저장·적용(2026-12-08, 사용자 요청 "HTML 방식 발표자료 생성 시 테마 등 생성 옵션을 정하는 기능").

옵션 자체(선택지·검증·CSS 적용·생성 지시)는 `presentation_deck`에 있다 — 그 모듈은 DB·감사 기록을 모르는 순수 모듈로
두고(여러 저장 경로가 부른다), 저장과 권한은 여기서 한다.

- 할 일 옵션(`tasks.deck_options`) — 워크스페이스에서 "발표자료(HTML)"를 고르고 실행하면 저장된다. 그 할 일에서 만드는
  모든 결과물(단일 에이전트·팀·임시 팀·파이프라인)이 같은 옵션을 쓰고, 다음에 열면 그대로 채워진다.
- 회사 기본값(`org_policy.deck_defaults`, admin) — 할 일에 옵션이 없을 때와 대화에서 만든 발표자료에 쓴다.
- 테마 바꾸기(`restyle_deliverable`) — 이미 만든 발표자료의 겉모양만 바꾼다(AI 호출 없음). 이전 내용은 수정 이력에 남는다.
"""

from __future__ import annotations

import json
import sqlite3

from hair_platform import audit, presentation_deck
from hair_platform.deliverable_execution import execution_eligibility


def _can_use_task(conn: sqlite3.Connection, task_id: int, actor_id: int, role: str) -> bool:
    """이 할 일에서 AI 실행을 할 수 있는 사람(참가자 누구나, admin·manager는 감독) — 파이프라인 실행과 같은 기준."""
    elig = execution_eligibility(conn, task_id, actor_id, allow_supervisor_override=role in ("admin", "manager"))
    return bool(elig["pipeline"])


def task_options(conn: sqlite3.Connection, task_id: int, actor_id: int, role: str) -> dict:
    if not _can_use_task(conn, task_id, actor_id, role):
        raise PermissionError("not_a_participant")
    stored = presentation_deck.stored_task_options(conn, task_id)
    return {"options": presentation_deck.options_for_task(conn, task_id), "saved": stored is not None,
            "catalog": presentation_deck.option_catalog()}


def set_task_options(conn: sqlite3.Connection, task_id: int, actor_id: int, role: str, raw: dict | None) -> dict:
    """할 일의 발표자료 옵션을 저장한다. `raw`가 None이면 지운다(회사 기본값으로)."""
    if not _can_use_task(conn, task_id, actor_id, role):
        raise PermissionError("not_a_participant")
    if raw is None:
        conn.execute("UPDATE tasks SET deck_options = NULL WHERE id = ?", (task_id,))
        options = None
    else:
        options = presentation_deck.normalize_options(raw, base=presentation_deck.org_defaults(conn))
        conn.execute("UPDATE tasks SET deck_options = ? WHERE id = ?", (json.dumps(options, ensure_ascii=False), task_id))
    audit.record(conn, actor_id, "task_deck_options_set", "task", task_id, after={"deck_options": options})
    conn.commit()
    return task_options(conn, task_id, actor_id, role)


def set_org_defaults(conn: sqlite3.Connection, actor_id: int, raw: dict | None) -> dict:
    before = presentation_deck.org_defaults(conn)
    options = presentation_deck.normalize_options(raw) if raw is not None else dict(presentation_deck.DEFAULT_OPTIONS)
    conn.execute(
        "INSERT INTO org_policy (id, deck_defaults) VALUES (1, ?) "
        "ON CONFLICT(id) DO UPDATE SET deck_defaults = excluded.deck_defaults",
        (json.dumps(options, ensure_ascii=False),),
    )
    audit.record(conn, actor_id, "org_policy_deck_defaults_changed", "org_policy", 1,
                 before={"deck_defaults": before}, after={"deck_defaults": options})
    conn.commit()
    return presentation_deck.org_defaults(conn)


def restyle_message(conn: sqlite3.Connection, conversation_id: int, message_id: int, actor_id: int,
                    appearance: dict) -> dict:
    """대화에서 만든 발표자료의 겉모양만 바꾼다 — 저장·권한·활동 기록은 메시지 수정(`conversations.edit_message`)과 같다."""
    from hair_platform import conversations

    if not conversations.is_participant(conn, conversation_id, actor_id):
        raise PermissionError("not_a_participant")
    row = conn.execute("SELECT content FROM conversation_messages WHERE id = ? AND conversation_id = ?",
                       (message_id, conversation_id)).fetchone()
    if row is None:
        raise LookupError("message_not_found")
    if not presentation_deck.is_deck(row["content"]):
        raise ValueError("not_a_deck")
    wanted = {k: v for k, v in (appearance or {}).items() if k in presentation_deck.APPEARANCE_KEYS}
    presentation_deck.normalize_options(wanted)
    content = presentation_deck.restyle(row["content"], wanted)
    if content == row["content"]:
        return {"id": message_id, "content": content}
    try:
        return conversations.edit_message(conn, conversation_id, message_id, actor_id, content)
    except ValueError:
        raise LookupError("message_not_found") from None


def restyle_deliverable(conn: sqlite3.Connection, deliverable_id: int, actor_id: int, role: str, appearance: dict) -> dict:
    """발표자료 결과물의 겉모양(테마·강조색·글자 크기·꼬리말·쪽 번호)만 바꾼다 — 슬라이드 글은 그대로라 결재 상태는
    두고, 바꾸기 전 내용은 수정 이력(`deliverable_revisions`)에 남긴다(되돌리기·비교 가능)."""
    from hair_platform.deliverables import get_deliverable

    row = conn.execute("SELECT id, task_id, content, content_type FROM deliverables WHERE id = ?",
                       (deliverable_id,)).fetchone()
    if row is None:
        raise LookupError("deliverable_not_found")
    if not _can_use_task(conn, row["task_id"], actor_id, role):
        raise PermissionError("not_a_participant")
    if not presentation_deck.is_deck(row["content"]):
        raise ValueError("not_a_deck")
    wanted = {k: v for k, v in (appearance or {}).items() if k in presentation_deck.APPEARANCE_KEYS}
    presentation_deck.normalize_options(wanted)  # 알 수 없는 값은 여기서 ValueError
    before = presentation_deck.appearance_of(row["content"])
    content = presentation_deck.restyle(row["content"], wanted)
    if content != row["content"]:
        conn.execute("INSERT INTO deliverable_revisions (deliverable_id, content, edited_by) VALUES (?, ?, ?)",
                     (deliverable_id, row["content"], actor_id))
        conn.execute("UPDATE deliverables SET content = ?, content_type = 'html' WHERE id = ?", (content, deliverable_id))
        audit.record(conn, actor_id, "deliverable_deck_restyled", "deliverable", deliverable_id,
                     before={"appearance": before}, after={"appearance": presentation_deck.appearance_of(content)})
        conn.commit()
    updated = get_deliverable(conn, deliverable_id)
    assert updated is not None
    return updated
