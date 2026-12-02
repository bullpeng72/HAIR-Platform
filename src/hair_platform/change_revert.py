"""변경 되돌리기 — Agent 설정·스킬·프로세스(파이프라인 단계) 변경을 바꾸기 전 값으로(2026-12-02, 아키텍처 점검 #4 — 순환 제거).

변경 기록(`agent_changes`·`process_learning`)은 설정을 바꾸는 모듈(`agent_runtime`·`pool_registry`·`pipeline_runtime`·
`approval_assist`)이 쓰고, 되돌리기는 거꾸로 그 모듈들의 설정 함수를 다시 부른다. 두 일을 한 모듈에 두면 서로를 import하는
순환(4쌍)이 생겨 함수 안 지연 import로 피해 왔다. 되돌리기만 이 모듈로 옮겨 의존이 한 방향(설정 모듈 → 변경 기록, 되돌리기 →
둘 다)이 됐다.
"""

from __future__ import annotations

import json
import sqlite3

from hair_platform import (
    agent_changes,
    agent_runtime,
    approval_assist,
    audit,
    pipeline_runtime,
    pool_registry,
    process_learning,
)


def revert_agent_change(conn: sqlite3.Connection, actor_id: int, change_id: int) -> dict:
    """바꾸기 전 값으로 되돌린다. 그 뒤 같은 항목이 다시 바뀌었으면 `ValueError("change_superseded")`."""
    ch = conn.execute("SELECT * FROM agent_changes WHERE id = ?", (change_id,)).fetchone()
    if ch is None:
        raise LookupError("change_not_found")
    if ch["reverted_by"] is not None:
        raise ValueError("change_already_reverted")
    if ch["kind"] == "revert":
        raise ValueError("change_not_revertible")
    agent_id = ch["agent_id"]
    before = json.loads(ch["before_value"] or "{}")
    after = json.loads(ch["after_value"] or "{}")
    if ch["kind"] in ("tool_link", "tool_unlink"):
        tool_id = after.get("tool_pool_id") or before.get("tool_pool_id")
        linked = conn.execute("SELECT 1 FROM agent_tool_links WHERE agent_id = ? AND tool_pool_id = ?",
                              (agent_id, tool_id)).fetchone() is not None
        if linked != (ch["kind"] == "tool_link"):
            raise ValueError("change_superseded")
        if ch["kind"] == "tool_link":
            pool_registry.unlink_agent_tool(conn, actor_id, agent_id, tool_id)
        else:
            pool_registry.link_agent_tool(conn, actor_id, agent_id, tool_id)
    else:
        current = agent_changes._current(conn, agent_id)
        if any(current.get(k) != v for k, v in after.items()):
            raise ValueError("change_superseded")
        if ch["kind"] == "persona":
            agent_runtime.set_persona(conn, agent_id, actor_id, **{k: before.get(k) or "" for k in after})
        elif ch["kind"] == "tuning":
            agent_runtime.set_tuning_config(conn, agent_id, actor_id, before.get("tuning_config") or {})
        elif ch["kind"] == "model":
            agent_runtime.set_model_config(conn, agent_id, actor_id, before.get("llm_provider", current["llm_provider"]),
                                           before.get("llm_model", current["llm_model"]),
                                           before.get("mcp_servers") if "mcp_servers" in after else None,
                                           exact=True)
        else:
            raise ValueError("change_not_revertible")
    new_id = conn.execute("SELECT MAX(id) FROM agent_changes WHERE agent_id = ?", (agent_id,)).fetchone()[0]
    if new_id is not None and new_id != change_id:
        conn.execute("UPDATE agent_changes SET kind = 'revert', summary = ? WHERE id = ?", ("되돌리기 — " + ch["summary"], new_id))
        conn.execute("UPDATE agent_changes SET reverted_by = ? WHERE id = ?", (new_id, change_id))
        agent_changes._worse_cache.clear()  # 되돌린 변경은 인박스에서 바로 빠지게
    conn.commit()
    return {"reverted": change_id, "revert_change_id": new_id}


def revert_skill_change(conn: sqlite3.Connection, actor_id: int, change_id: int) -> dict:
    ch = conn.execute("SELECT * FROM skill_changes WHERE id = ?", (change_id,)).fetchone()
    if ch is None:
        raise LookupError("change_not_found")
    if ch["reverted_by"] is not None:
        raise ValueError("change_already_reverted")
    if ch["summary"].startswith("되돌리기 — "):
        raise ValueError("change_not_revertible")
    row = conn.execute("SELECT * FROM skill_pool WHERE id = ?", (ch["skill_id"],)).fetchone()
    if row is None:
        raise ValueError("change_superseded")
    after = json.loads(ch["after_value"] or "{}")
    if any(agent_changes._skill_value(k, row[k]) != v for k, v in after.items()):
        raise ValueError("change_superseded")
    pool_registry.update_skill(conn, actor_id, ch["skill_id"], **json.loads(ch["before_value"] or "{}"))
    new_id = conn.execute("SELECT MAX(id) FROM skill_changes WHERE skill_id = ?", (ch["skill_id"],)).fetchone()[0]
    if new_id is not None and new_id != change_id:
        conn.execute("UPDATE skill_changes SET summary = ? WHERE id = ?", ("되돌리기 — " + ch["summary"], new_id))
        conn.execute("UPDATE skill_changes SET reverted_by = ? WHERE id = ?", (new_id, change_id))
    conn.commit()
    return {"reverted": change_id, "revert_change_id": new_id}


def revert_process_change(conn: sqlite3.Connection, actor_id: int, change_id: int) -> dict:
    """단계 설정 변경 → 바꾸기 전 값으로, 배운 점 적용 → 끄기. 그 뒤 같은 값이 다시 바뀌었으면 거절한다."""
    ch = conn.execute("SELECT * FROM process_changes WHERE id = ?", (change_id,)).fetchone()
    if ch is None:
        raise LookupError("change_not_found")
    if ch["reverted_by"] is not None:
        raise ValueError("change_already_reverted")
    if ch["kind"] == "example_on":
        ex = conn.execute("SELECT status FROM stage_examples WHERE id = ?", (ch["lesson_id"],)).fetchone()
        if ex is None or ex["status"] != "active":
            raise ValueError("change_superseded")
        process_learning.set_example_status(conn, actor_id, ch["lesson_id"], "retired")
    elif ch["kind"] == "lesson_on":
        lesson = conn.execute("SELECT status FROM stage_lessons WHERE id = ?", (ch["lesson_id"],)).fetchone()
        if lesson is None or lesson["status"] != "active":
            raise ValueError("change_superseded")
        process_learning.set_lesson_status(conn, actor_id, ch["lesson_id"], "retired")
    elif ch["kind"] == "approval_policy":
        before = json.loads(ch["before_value"] or "{}").get("auto_approve_low_risk", False)
        cur = conn.execute("SELECT auto_approve_low_risk FROM pipeline_templates WHERE id = ?",
                           (ch["template_id"],)).fetchone()
        if cur is None or bool(cur[0]) == bool(before):
            raise ValueError("change_superseded")
        approval_assist.set_policy(conn, actor_id, ch["template_id"], bool(before))
    elif ch["kind"] == "stage_update":
        row = conn.execute("SELECT * FROM pipeline_stages WHERE id = ?", (ch["stage_id"],)).fetchone()
        if row is None:
            raise ValueError("change_superseded")
        current = process_learning.stage_values(row)
        after = json.loads(ch["after_value"] or "{}")
        if any(current.get(k) != v for k, v in after.items()):
            raise ValueError("change_superseded")
        pipeline_runtime.update_stage(conn, actor_id, ch["stage_id"], **json.loads(ch["before_value"] or "{}"))
    else:
        raise ValueError("change_not_revertible")
    new_id = conn.execute("SELECT MAX(id) FROM process_changes WHERE template_id = ?", (ch["template_id"],)).fetchone()[0]
    if new_id is not None and new_id != change_id:
        conn.execute("UPDATE process_changes SET kind = 'revert', summary = ? WHERE id = ?",
                     ("되돌리기 — " + ch["summary"], new_id))
    conn.execute("UPDATE process_changes SET reverted_by = ? WHERE id = ?", (new_id, change_id))
    audit.record(conn, actor_id, "process_change_reverted", "process_change", change_id)
    conn.commit()
    return {"id": change_id, "reverted_by": new_id}
