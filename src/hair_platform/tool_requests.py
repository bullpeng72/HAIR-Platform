"""도구별 사람 확인(2026-11-29, AI Agent 관점 Phase D — 도구 승인 단계).

지금까지 도구 안전은 "전부 아니면 없음"이었다 — 외부 데이터를 읽은 실행에서만 쓰기 도구를 막았고(`tool_audit.is_tainted`),
그렇지 않은 실행에서는 메일 보내기 같은 도구도 Agent가 부르는 즉시 실행됐다. 막힌 호출은 나중에 실행할 방법도 없었다.

도구 Pool 항목마다 `approval`을 둔다.
- `auto`(기본): 지금처럼 바로 실행(외부 데이터 규칙은 그대로).
- `ask`: 바로 실행하지 않고 **실행 요청**으로 보관한다(도구 이름·입력·어느 실행/대화에서 나왔는지). 모델에는 "사람 확인 대기"라고
  알려 실행했다고 가정하지 않게 한다.
  - 파이프라인 단계에서 나온 요청은 그 단계를 사람 결재로 넘기고(Gate 참고 항목 `tool_requests`), 결재자가 **"승인하고 실행"**을
    고르면 그때 실행한다. "승인"만 하거나 반려하면 실행하지 않는다.
  - 그 밖(대화·Agent 실행)의 요청은 결재 화면의 "도구 실행 요청"에서 admin·manager나 그 요청을 만든 사람이 실행·거절한다.
- 실행은 한 번만 — 요청 상태가 `pending`일 때만.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import ExitStack
from typing import Any
from hair_platform import diagnostics  # 삼킨 오류 기록(2026-12-02)
from hair_platform import run_context
from hair_platform import tool_audit  # 한 방향 의존(2026-12-02, #4 — `guard`를 이리로 옮겨 순환 제거)

APPROVAL_MODES = ("auto", "ask")
STATUS_LABELS = {"pending": "대기", "executed": "실행함", "failed": "실행 실패", "rejected": "실행 안 함", "expired": "다시 시도로 대체됨"}
DRAFT_MESSAGE = ("[실행하지 않음 — 이 에이전트는 '초안만' 등급이라 '{label}'처럼 외부로 쓰거나 실행하는 도구를 쓸 수 없습니다. "
                 "실행했다고 적지 말고, 무엇을 하면 좋을지 결과물에 제안으로 적으세요]")
SHADOW_MESSAGE = ("[실행하지 않음 — 이 에이전트는 '관찰만(섀도)' 등급이라 '{label}'처럼 외부로 쓰거나 실행하는 도구를 쓸 수 없습니다. "
                  "이 실행의 결과는 실제로 쓰이지 않고 비교용으로만 남습니다]")
HELD_MESSAGE = ("[사람 확인 대기 — '{label}' 실행 요청을 기록했습니다. 사람이 승인하면 실행됩니다. 아직 실행되지 않았으니 실행했다고 "
                "적지 말고, 무엇을 요청했는지 결과물에 적으세요]")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tool_call_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool_pool_id INTEGER,
    tool_name TEXT NOT NULL,
    tool_label TEXT NOT NULL,
    arguments TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT,
    task_id INTEGER, agent_id INTEGER, pipeline_run_id INTEGER, stage_id INTEGER, stage_attempt INTEGER,
    conversation_id INTEGER, job_table TEXT, job_id INTEGER, user_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    decided_by INTEGER,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tool_call_requests_status ON tool_call_requests(status, id);
CREATE INDEX IF NOT EXISTS idx_tool_call_requests_run ON tool_call_requests(pipeline_run_id, stage_id, stage_attempt);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(tool_pool)")}
    if "approval" not in cols:
        conn.execute("ALTER TABLE tool_pool ADD COLUMN approval TEXT NOT NULL DEFAULT 'auto'")


def hold(name: str, label: str, arguments: Any, ctx: dict | None = None) -> str:
    """실행하지 않고 요청으로 보관한다 — 모델에게 돌려줄 글을 돌려준다. 기록 실패도 실행하지 않는다(안전 쪽)."""
    from hair_platform import llm_usage, pool_registry

    conn = llm_usage._CONN
    message = HELD_MESSAGE.format(label=label)
    if conn is None:
        return message
    cap = ctx or tool_audit.capture()
    scope, st, job = cap["scope"], cap["stage"], cap["job"]
    meta = pool_registry.TOOL_META.get(name, {})
    try:
        pool_id = meta.get("pool_id")
        if pool_id is None and meta.get("pool"):  # 나중에 실행할 때 도구를 다시 만들 수 있게 Pool 행을 찾아 둔다
            found = conn.execute("SELECT id FROM tool_pool WHERE name = ?", (meta["pool"],)).fetchone()
            pool_id = found[0] if found else None
        args = arguments if isinstance(arguments, dict) else {"query": str(arguments)}
        with llm_usage._LOCK:
            conn.execute(
                "INSERT INTO tool_call_requests (tool_pool_id, tool_name, tool_label, arguments, task_id, agent_id, pipeline_run_id, "
                "stage_id, stage_attempt, conversation_id, job_table, job_id, user_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (pool_id, name, label, json.dumps(args, ensure_ascii=False, default=str), scope.get("task_id"),
                 scope.get("agent_id"), scope.get("pipeline_run_id"), st.get("stage_id"), st.get("attempt"),
                 scope.get("conversation_id"), job[0], job[1], cap["user_id"]),
            )
            conn.commit()
    except Exception as _exc:  # noqa: BLE001, S110 — 보관 실패여도 실행하지 않는다
        diagnostics.swallowed("tool_requests.hold", _exc)
    tool_audit.record(name, label, arguments, message, 0, ok=False, blocked=True, ctx=cap)
    return message


def _row(r) -> dict:
    d = dict(r)
    d["arguments"] = json.loads(r["arguments"] or "{}")
    d["status_label"] = STATUS_LABELS.get(r["status"], r["status"])
    return d


def for_stage_attempt(conn: sqlite3.Connection, run_id: int, stage_id: int, attempt: int | None) -> list[dict]:
    try:
        return [_row(r) for r in conn.execute(
            "SELECT * FROM tool_call_requests WHERE pipeline_run_id = ? AND stage_id = ? AND stage_attempt IS ? ORDER BY id",
            (run_id, stage_id, attempt))]
    except sqlite3.OperationalError:
        return []


def stage_gate(conn: sqlite3.Connection, run_id: int, stage_id: int, attempt: int | None) -> dict | None:
    """단계 채점 참고 항목 `tool_requests` — 이 시도에서 사람 확인을 기다리는 도구 실행 요청(없으면 None)."""
    pending = [r for r in for_stage_attempt(conn, run_id, stage_id, attempt) if r["status"] == "pending"]
    if not pending:
        return None
    return {"advisory": True, "not_measured": False, "passed": True, "status": "warn",
            "pending": [r["tool_label"] for r in pending], "count": len(pending)}


def for_run_stage(conn: sqlite3.Connection, run_stage_id: int) -> list[dict]:
    rs = conn.execute("SELECT pipeline_run_id, stage_id, attempt FROM pipeline_run_stages WHERE id = ?", (run_stage_id,)).fetchone()
    return [] if rs is None else for_stage_attempt(conn, rs["pipeline_run_id"], rs["stage_id"], rs["attempt"])


def list_open(conn: sqlite3.Connection, user) -> list[dict]:
    """결재 화면 "도구 실행 요청" — 파이프라인 밖(대화·Agent 실행)에서 나온 대기 요청. admin·manager는 전부, 그 밖은 자기 것만."""
    try:
        sql = "SELECT * FROM tool_call_requests WHERE status = 'pending' AND pipeline_run_id IS NULL"
        params: tuple = ()
        if user["role"] not in ("admin", "manager"):
            sql += " AND user_id = ?"
            params = (user["id"],)
        return [_row(r) for r in conn.execute(sql + " ORDER BY id DESC LIMIT 100", params)]
    except sqlite3.OperationalError:
        return []


def can_decide(user, req: dict) -> bool:
    if req["pipeline_run_id"] is not None:
        return False  # 파이프라인 단계의 요청은 그 단계 결재로만
    return user["role"] in ("admin", "manager") or (req["user_id"] is not None and req["user_id"] == user["id"])


def _build_tool(conn: sqlite3.Connection, stack: ExitStack, req: dict):
    from hair_platform import pool_registry

    row = None
    if req["tool_pool_id"] is not None:
        row = conn.execute("SELECT * FROM tool_pool WHERE id = ? AND is_active = 1", (req["tool_pool_id"],)).fetchone()
    if row is None:
        row = conn.execute("SELECT * FROM tool_pool WHERE name = ? AND is_active = 1", (req["tool_label"],)).fetchone()
    if row is None:
        raise LookupError("도구가 삭제됐거나 꺼져 있습니다")
    for t in pool_registry.build_tools(conn, stack, row):
        if getattr(t, "name", None) == req["tool_name"]:
            return t
    raise LookupError("도구 안에서 요청한 기능을 찾을 수 없습니다")


def execute(conn: sqlite3.Connection, actor_id: int, request_id: int) -> dict:
    """대기 요청을 실제로 실행한다(한 번만). 실행 기록은 원래 실행의 맥락(업무·실행·대화)으로 남긴다."""
    from hair_platform import audit, tool_audit

    r = conn.execute("SELECT * FROM tool_call_requests WHERE id = ?", (request_id,)).fetchone()
    if r is None:
        raise LookupError("request_not_found")
    req = _row(r)
    if req["status"] != "pending":
        raise ValueError("request_not_pending")
    claimed = conn.execute("UPDATE tool_call_requests SET status = 'running' WHERE id = ? AND status = 'pending'", (request_id,))
    conn.commit()
    if not claimed.rowcount:
        raise ValueError("request_not_pending")
    started = time.monotonic()
    try:
        with ExitStack() as stack:
            tool = _build_tool(conn, stack, req)
            result = str(tool.run(**req["arguments"]))
        status = "executed" if not result.startswith(tool_audit.FAILURE_PREFIXES) else "failed"
    except Exception as exc:  # noqa: BLE001 — 실패 사유를 남긴다
        result, status = f"도구 실행 중 오류가 발생했습니다: {exc}", "failed"
    conn.execute("UPDATE tool_call_requests SET status = ?, result = ?, decided_by = ?, decided_at = datetime('now') WHERE id = ?",
                 (status, result[:4000], actor_id, request_id))
    ctx = {"scope": {k: req[k] for k in ("task_id", "agent_id", "pipeline_run_id", "conversation_id")},
           "stage": {"stage_id": req["stage_id"], "attempt": req["stage_attempt"]} if req["stage_id"] else {},
           "job": (req["job_table"], req["job_id"]), "user_id": req["user_id"]}
    tool_audit.record(req["tool_name"], req["tool_label"], req["arguments"], result, int((time.monotonic() - started) * 1000),
                      ok=status == "executed", ctx=ctx)
    audit.record(conn, actor_id, f"tool_request_{status}", "tool_call_request", request_id,
                 after={"tool": req["tool_label"], "result": result[:200]})
    conn.commit()
    return {"id": request_id, "status": status, "result": result[:1000]}


def reject(conn: sqlite3.Connection, actor_id: int, request_id: int) -> dict:
    from hair_platform import audit

    r = conn.execute("SELECT status, tool_label FROM tool_call_requests WHERE id = ?", (request_id,)).fetchone()
    if r is None:
        raise LookupError("request_not_found")
    if r["status"] != "pending":
        raise ValueError("request_not_pending")
    conn.execute("UPDATE tool_call_requests SET status = 'rejected', decided_by = ?, decided_at = datetime('now') WHERE id = ?",
                 (actor_id, request_id))
    audit.record(conn, actor_id, "tool_request_rejected", "tool_call_request", request_id, after={"tool": r["tool_label"]})
    conn.commit()
    return {"id": request_id, "status": "rejected"}


def decide_for_run_stage(conn: sqlite3.Connection, actor_id: int, run_stage_id: int, run: bool) -> list[dict]:
    """파이프라인 단계 결재 직후(커밋 뒤) — 이 시도의 대기 요청을 "승인하고 실행"이면 실행, 아니면 실행하지 않음으로.
    같은 단계의 예전 시도에 남은 대기 요청은 '다시 시도로 대체됨'."""
    rs = conn.execute("SELECT pipeline_run_id, stage_id, attempt FROM pipeline_run_stages WHERE id = ?", (run_stage_id,)).fetchone()
    if rs is None:
        return []
    try:
        conn.execute("UPDATE tool_call_requests SET status = 'expired' WHERE status = 'pending' AND pipeline_run_id = ? AND stage_id = ? "
                     "AND stage_attempt IS NOT ?", (rs["pipeline_run_id"], rs["stage_id"], rs["attempt"]))
        conn.commit()
    except sqlite3.OperationalError:
        return []
    out = []
    for req in for_stage_attempt(conn, rs["pipeline_run_id"], rs["stage_id"], rs["attempt"]):
        if req["status"] != "pending":
            continue
        out.append(execute(conn, actor_id, req["id"]) if run else reject(conn, actor_id, req["id"]))
    return out


def set_approval(conn: sqlite3.Connection, actor_id: int, tool_id: int, mode: str) -> dict:
    from hair_platform import audit

    if mode not in APPROVAL_MODES:
        raise ValueError("invalid_approval_mode")
    row = conn.execute("SELECT approval FROM tool_pool WHERE id = ?", (tool_id,)).fetchone()
    if row is None:
        raise LookupError("tool_not_found")
    if mode != "ask":  # 금지선(GOV-04, 2026-12-17) — 사람 승인 필수로 정한 도구는 금지선을 먼저 내려야 푼다
        from hair_platform import governance

        governance.ensure_unlocked(conn, "tool", tool_id)
    conn.execute("UPDATE tool_pool SET approval = ? WHERE id = ?", (mode, tool_id))
    audit.record(conn, actor_id, "tool_approval_updated", "tool_pool", tool_id, before={"approval": row["approval"]},
                 after={"approval": mode})
    conn.commit()  # 도구 메타(`TOOL_META`)는 도구를 만들 때마다 행에서 다시 읽는다
    return {"id": tool_id, "approval": mode}


def needs_person(conn: sqlite3.Connection, meta: dict, agent_ids: list[int]) -> bool:
    """자동 실행이어도 사람이 확인해야 하는 쓰기인가(2026-12-19, EVD-05) — 영향이 크거나 되돌리기 어려운 결과는 건별 승인으로 둔다.
    고위험 에이전트(위임한 쪽 포함), 고위험 도구, 출처를 검토하지 않은 외부 도구(MCP·직접 만든 Python)가 여기에 든다."""
    from hair_platform.governance import EXTERNAL_TOOL_KINDS

    ids = [i for i in agent_ids if i is not None]
    if ids and conn.execute(f"SELECT 1 FROM agent_pool WHERE risk_tier = 'high' AND id IN ({','.join('?' * len(ids))})", ids).fetchone():  # noqa: S608
        return True
    col, key = ("t.id", meta["pool_id"]) if meta.get("pool_id") is not None else ("t.name", meta.get("pool"))
    row = conn.execute("SELECT t.kind, t.risk_tier, p.source_ref FROM tool_pool t LEFT JOIN tool_provenance p ON p.tool_id = t.id "  # noqa: S608
                       f"WHERE {col} = ?", (key,)).fetchone()
    if row is None:  # Pool에 없는 도구 — 에이전트에 직접 붙인 MCP 서버는 검토 기록을 남길 곳이 없어 검토하지 않은 것으로 본다
        return bool(meta.get("external"))
    return row["risk_tier"] == "high" or (row["kind"] in EXTERNAL_TOOL_KINDS and row["source_ref"] is None)


def guard(name: str, label: str, arguments: Any, ctx: dict | None = None) -> str | None:
    """도구를 실행하기 전 안전 판단(2026-11-29 공통화 — 2026-12-02 `tool_audit`에서 옮김, #4 순환 제거). 실행하면 안 되면 모델에게 돌려줄 글을
    돌려주고 그 사실을 기록한다, 실행해도 되면 None.
    1) 테스트 중 쓰기·실행 도구 → 실행 안 함  2) 외부 데이터를 읽은 실행의 쓰기·실행 도구 → 막음(사람 승인으로)
    3) 사람 확인('ask')으로 정한 도구, 자율 등급이 '검토 후 사용'인 에이전트의 쓰기·실행 도구, 자동 실행이어도 고위험이거나
       검토하지 않은 외부 도구의 쓰기(`needs_person`) → 실행 요청으로 보관(`tool_requests`)
    4) 자율 등급이 '초안만'·'관찰만(섀도, 2026-12-16)'인 에이전트의 쓰기·실행 도구 → 막음."""
    from hair_platform import tool_meta

    meta = tool_meta.TOOL_META.get(name, {})
    cap = ctx or tool_audit.capture()
    autonomy = "auto"
    if meta.get("side_effects") and run_context.CONN is not None:  # 에이전트의 자율 등급(2026-12-11)
        from hair_platform import agent_ownership

        autonomy = agent_ownership.level_of(run_context.CONN, cap["scope"].get("agent_id"))
        # 위임받은 쪽은 위임한 쪽의 등급을 넘지 않는다(2026-12-17, SEC-06). 다른 에이전트의 글을 받은 참여자는 자동 실행이어도
        # 쓰기·실행 도구를 확인 후 실행으로 — 에이전트 사이 메시지는 신뢰할 수 없는 입력이다.
        for d in run_context.DELEGATORS.get():
            other = agent_ownership.level_of(run_context.CONN, d)
            if agent_ownership._RANK.get(other, 0) < agent_ownership._RANK.get(autonomy, 0):
                autonomy = other
        if run_context.AGENT_INPUT.get() and autonomy == "auto":
            autonomy = "review"
    if meta.get("side_effects") and (cap.get("test") or tool_audit._TEST_MODE.get()):
        result = tool_audit.TEST_BLOCKED_MESSAGE.format(label=label)
    elif meta.get("side_effects") and tool_audit.is_tainted(cap):
        result = tool_audit.BLOCKED_MESSAGE.format(label=label)
    elif meta.get("approval") == "ask" or (meta.get("side_effects") and (autonomy == "review" or (
            autonomy == "auto" and run_context.CONN is not None
            and needs_person(run_context.CONN, meta, [cap["scope"].get("agent_id"), *run_context.DELEGATORS.get()])))):
        return hold(name, label, arguments, cap)
    elif meta.get("side_effects") and autonomy == "draft":
        result = DRAFT_MESSAGE.format(label=label)
    elif meta.get("side_effects") and autonomy == "shadow":
        result = SHADOW_MESSAGE.format(label=label)
    else:
        return None
    tool_audit.record(name, label, arguments, result, 0, ok=False, blocked=True, ctx=cap)
    return result
