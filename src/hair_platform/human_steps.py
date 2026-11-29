"""사람 작업 단계(2026-11-29, AI Native 프로세스 혁신 분석 Phase B — 1번).

지금까지 파이프라인 단계는 모두 AI 단계였고(`single`·`sequential_relay`·`plan_merge`) 사람은 AI 단계 사이에서 승인·반려만 했다.
실제 업무는 "고객에게 전화해 확인", "현장 점검", "서명 받기", "ERP에 입력"처럼 사람이 하는 단계와 섞여 있다 — 그런 단계가
플랫폼 밖에 남아 프로세스가 끊기고, 사람 작업은 측정되지 않고, 다음 AI 단계가 사람이 만든 결과를 받지 못했다.

**사람 작업 단계**(`pipeline_stages.mode = 'human'`)
- 단계 설정: 맡을 사람 — 계정 하나(`human_assignee_user_id`) 또는 사람 인력의 역할(`human_assignee_role` — 그 역할의 로그인 계정이
  있는 사람 중 지금 맡은 사람 작업이 가장 적은 사람), 둘 다 없으면 실행을 시작한 사람. 기한(`human_due_hours`, 시간). 할 일
  설명은 단계의 지시문(`instructions`).
- 실행이 이 단계에 오면 **사람 작업**(`human_step_tasks`)을 열고 실행을 멈춘다(`paused_for_approval` — 서버가 다시 시작돼도
  그대로 기다린다). 맡은 사람의 **인박스**에 지시문·앞 단계 결과와 함께 뜬다.
- 맡은 사람(또는 admin·manager)이 결과를 적어 **완료**하면, 그 글이 이 단계의 산출물(사람이 쓴 결과물)이 되고 다음 단계로
  이어진다 — 두 실행 엔진 모두(기존 엔진: 다음 단계 작업, LangGraph: 멈춘 그래프 재개).
- 프로세스 성과에서는 AI 작업·결재 대기와 따로 **사람 작업** 시간으로 센다(`process_metrics`).
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS human_step_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_run_id INTEGER NOT NULL,
    stage_id INTEGER NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 1,
    assignee_user_id INTEGER,
    instructions TEXT NOT NULL DEFAULT '',
    input_text TEXT NOT NULL DEFAULT '',
    due_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'done', 'cancelled')),
    output TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    completed_at TEXT,
    completed_by INTEGER,
    UNIQUE (pipeline_run_id, stage_id, attempt)
);
CREATE INDEX IF NOT EXISTS idx_human_step_tasks_assignee ON human_step_tasks(assignee_user_id, status);
"""
STAGE_COLUMNS = (("human_assignee_user_id", "INTEGER"), ("human_assignee_role", "TEXT"), ("human_due_hours", "INTEGER"))
MAX_OUTPUT_CHARS = 20000


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_stages)")}
    for name, decl in STAGE_COLUMNS:
        if name not in cols:
            conn.execute(f"ALTER TABLE pipeline_stages ADD COLUMN {name} {decl}")  # noqa: S608 — 내부 고정 이름


def _value(stage, key: str):
    try:
        return stage[key]
    except (IndexError, KeyError):
        return None


def resolve_assignee(conn: sqlite3.Connection, stage, run) -> int:
    """맡을 사람 — 지정 계정(사용 중·보기 전용 아님) → 역할(맡은 사람 작업이 적은 사람) → 실행을 시작한 사람."""
    explicit = _value(stage, "human_assignee_user_id")
    if explicit:
        u = conn.execute("SELECT id FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'", (explicit,)).fetchone()
        if u is not None:
            return u[0]
    role = (_value(stage, "human_assignee_role") or "").strip()
    if role:
        rows = conn.execute(
            "SELECT h.user_id, (SELECT COUNT(*) FROM human_step_tasks t WHERE t.assignee_user_id = h.user_id AND t.status = 'pending') AS open "
            "FROM human_pool h JOIN users u ON u.id = h.user_id WHERE h.role = ? AND u.is_active = 1 AND u.role != 'viewer' "
            "ORDER BY open, h.id", (role,)).fetchall()
        if rows:
            return rows[0]["user_id"]
    return run["actor_id"]


def open_task(conn: sqlite3.Connection, run, stage, attempt: int, input_text: str) -> dict:
    """사람 작업을 연다(같은 실행·단계·시도면 이미 연 것을 돌려준다 — LangGraph 노드는 재개할 때 처음부터 다시 돈다)."""
    from hair_platform import audit

    existing = conn.execute("SELECT * FROM human_step_tasks WHERE pipeline_run_id = ? AND stage_id = ? AND attempt = ?",
                            (run["id"], stage["id"], attempt)).fetchone()
    if existing is not None:
        return dict(existing)
    assignee = resolve_assignee(conn, stage, run)
    due = _value(stage, "human_due_hours")
    cur = conn.execute(
        "INSERT INTO human_step_tasks (pipeline_run_id, stage_id, attempt, assignee_user_id, instructions, input_text, due_at) "
        "VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ? IS NULL THEN NULL ELSE datetime('now', ?) END)",
        (run["id"], stage["id"], attempt, assignee, stage["instructions"] or "", (input_text or "")[:MAX_OUTPUT_CHARS],
         due, f"+{int(due or 0)} hours"))
    conn.execute("UPDATE pipeline_runs SET status = 'paused_for_approval' WHERE id = ?", (run["id"],))
    audit.record(conn, run["actor_id"], "human_step_opened", "pipeline_run", run["id"],
                 after={"stage": stage["name"], "assignee_user_id": assignee, "task_id": cur.lastrowid})
    conn.commit()
    return dict(conn.execute("SELECT * FROM human_step_tasks WHERE id = ?", (cur.lastrowid,)).fetchone())


def pending_task(conn: sqlite3.Connection, run_id: int) -> dict | None:
    try:
        row = conn.execute("SELECT * FROM human_step_tasks WHERE pipeline_run_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                           (run_id,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return dict(row) if row else None


def _row(conn: sqlite3.Connection, task_id: int) -> dict:
    row = conn.execute(
        "SELECT t.*, s.name AS stage_name, s.seq_order, r.task_id, r.pipeline_template_id AS template_id, r.engine, r.status AS run_status, r.actor_id, "
        "p.name AS template_name, u.username AS assignee_name FROM human_step_tasks t "
        "JOIN pipeline_stages s ON s.id = t.stage_id JOIN pipeline_runs r ON r.id = t.pipeline_run_id "
        "JOIN pipeline_templates p ON p.id = r.pipeline_template_id LEFT JOIN users u ON u.id = t.assignee_user_id "
        "WHERE t.id = ?", (task_id,)).fetchone()
    if row is None:
        raise LookupError("human_step_not_found")
    return dict(row)


def can_complete(user, task: dict) -> bool:
    return user["role"] in ("admin", "manager") or task["assignee_user_id"] == user["id"]


def complete(conn: sqlite3.Connection, user_id: int, task_id: int, output: str) -> dict:
    """결과를 적어 끝낸다(한 번만). 다음 단계로 잇는 일은 호출자가 엔진에 맞게 한다(`continue_run`)."""
    from hair_platform import audit

    output = (output or "").strip()
    if not output:
        raise ValueError("empty_output")
    task = _row(conn, task_id)
    if task["status"] != "pending" or task["run_status"] != "paused_for_approval":
        raise ValueError("human_step_not_pending")
    claimed = conn.execute("UPDATE human_step_tasks SET status = 'done', output = ?, completed_at = datetime('now'), completed_by = ? "
                           "WHERE id = ? AND status = 'pending'", (output[:MAX_OUTPUT_CHARS], user_id, task_id))
    if not claimed.rowcount:
        raise ValueError("human_step_not_pending")
    audit.record(conn, user_id, "human_step_completed", "pipeline_run", task["pipeline_run_id"],
                 after={"stage": task["stage_name"], "task_id": task_id, "chars": len(output)})
    conn.commit()
    return _row(conn, task_id)


def record_stage_row(conn: sqlite3.Connection, task: dict) -> int:
    """끝낸 사람 작업을 단계 기록(통과)으로 — 산출물은 사람이 쓴 결과물. 시작 시각은 사람 작업을 연 시각(프로세스 성과의 사람 작업 시간)."""
    deliverable = conn.execute(
        "INSERT INTO deliverables (task_id, author_type, author_id, content, status) VALUES (?, 'human', ?, ?, 'approved')",
        (task["task_id"], task["completed_by"], task["output"])).lastrowid
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_run_stages)")}
    if "started_at" in cols:
        cur = conn.execute(
            "INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, deliverable_id, started_at) "
            "VALUES (?, ?, ?, 'passed', ?, ?, ?)",
            (task["pipeline_run_id"], task["stage_id"], task["attempt"], task["output"], deliverable, task["created_at"]))
    else:
        cur = conn.execute(
            "INSERT INTO pipeline_run_stages (pipeline_run_id, stage_id, attempt, status, output, deliverable_id) VALUES (?, ?, ?, 'passed', ?, ?)",
            (task["pipeline_run_id"], task["stage_id"], task["attempt"], task["output"], deliverable))
    return int(cur.lastrowid or 0)


def continue_legacy(conn: sqlite3.Connection, task: dict) -> None:
    """기존 엔진 — 단계 기록을 남기고 다음 단계로(없으면 완료). 다음 단계 실행은 호출자가 작업 큐에 넣는다."""
    record_stage_row(conn, task)
    run = conn.execute("SELECT pipeline_template_id, current_stage_seq FROM pipeline_runs WHERE id = ?",
                       (task["pipeline_run_id"],)).fetchone()
    nxt = conn.execute("SELECT MIN(seq_order) FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order > ?",
                       (run["pipeline_template_id"], task["seq_order"])).fetchone()[0]
    if nxt is None:
        conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (task["pipeline_run_id"],))
    else:
        conn.execute("UPDATE pipeline_runs SET status = 'running', current_stage_seq = ? WHERE id = ?", (nxt, task["pipeline_run_id"]))
    conn.commit()


def for_user(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """인박스 — 내가 맡은 열린 사람 작업(실행이 아직 이 작업을 기다리는 것만)."""
    try:
        ids = [r[0] for r in conn.execute(
            "SELECT t.id FROM human_step_tasks t JOIN pipeline_runs r ON r.id = t.pipeline_run_id WHERE t.assignee_user_id = ? "
            "AND t.status = 'pending' AND r.status = 'paused_for_approval' ORDER BY t.id", (user_id,))]
    except sqlite3.OperationalError:
        return []
    out = []
    for i in ids:
        t = _row(conn, i)
        overdue = bool(t["due_at"]) and conn.execute("SELECT ? < datetime('now')", (t["due_at"],)).fetchone()[0] == 1
        out.append({"type": "human_step", "human_step_id": t["id"], "run_id": t["pipeline_run_id"], "task_id": t["task_id"],
                    "template_name": t["template_name"], "template_id": t["template_id"], "stage_name": t["stage_name"], "instructions": t["instructions"],
                    "input_preview": (t["input_text"] or "")[:1500], "due_at": t["due_at"], "overdue": overdue,
                    "created_at": t["created_at"]})
    return out


def task_view(conn: sqlite3.Connection, task_id: int) -> dict:
    return _row(conn, task_id)
