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

**기한 지남·넘김**(2026-11-29, 진행 점검 다음 개선 1) — 기한이 지나도 인박스에 "기한 지남"만 떠서, 맡은 사람이 잊으면 프로세스
전체가 그대로 멈췄다.
- 자동화 루프(`check_overdue`)가 기한 지난 작업을 한 번 표시하고(`reminded_at`, 활동 기록 `human_step_overdue`) 팀 채널(웹훅·메일)
  알림 이벤트로 낸다(`integrations` "사람 작업 기한 지남"). 맡은 사람의 브라우저 알림도 "기한 지남"으로 다시 뜬다.
- 기한이 지나고 **N시간**(admin 설정, 기본 24시간 — 0이면 끔)이 더 지나면 맡은 사람의 상사(결재할 수 있는 사람), 없으면 그
  프로세스 책임자, 없으면 admin·manager 누구나에게 **넘김**(`escalated_to`, `human_step_escalated`) — 넘겨받은 사람 인박스에
  "기한 지난 사람 작업"으로 뜨고, 대신 완료하거나 **다른 사람에게 맡길** 수 있다. 맡은 사람을 바꾸지는 않는다(하던 일이 있을 수 있다).
- **다른 사람에게 맡기기**(`reassign` — 맡은 사람 본인·admin·manager): 새 사람에게 넘기고 기한을 단계 기한만큼 새로 잡는다
  (`human_step_reassigned`).

**첨부 파일**(2026-11-29, 진행 점검 다음 개선 3) — 실제 사람 단계는 글보다 서명한 문서·현장 사진·견적서 파일을 내는 일이 많다.
- 끝내기 전에 파일을 올린다(작업 하나에 5개, 파일마다 10MB — 문서 형식과 사진). 원본은 DB(`human_step_files`)에 그대로 남아
  백업에 함께 들어가고, 업무 화면에서 내려받는다(실행을 시작·요청한 사람, 맡은 사람, admin·manager).
- 끝낼 때 문서 파일에서 뽑은 글(파일마다 4,000자까지)을 결과 아래 "첨부 파일" 절로 붙여 다음 AI 단계와 결과물에 넘긴다 — 사진처럼
  글을 뽑을 수 없는 파일은 이름만. 파일만 올리고 글은 비워도 끝낼 수 있다.
"""

from __future__ import annotations

import json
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
STAGE_COLUMNS = (("human_assignee_user_id", "INTEGER"), ("human_assignee_role", "TEXT"), ("human_due_hours", "INTEGER"),
                 ("human_form", "TEXT"))  # 입력 칸(2026-11-30) — JSON 목록
MAX_OUTPUT_CHARS = 20000
MAX_FILES = 5
MAX_FILE_BYTES = 10 * 1024 * 1024
FILE_TEXT_CHARS = 4000
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
DOC_TYPES = {".pdf": "application/pdf", ".txt": "text/plain", ".md": "text/markdown", ".markdown": "text/markdown",
             ".csv": "text/csv", ".html": "text/html", ".htm": "text/html",
             ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
             ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
             ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}
FILES_SCHEMA = """
CREATE TABLE IF NOT EXISTS human_step_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    human_step_id INTEGER NOT NULL REFERENCES human_step_tasks(id),
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size INTEGER NOT NULL,
    data BLOB NOT NULL,
    extracted_text TEXT,
    uploaded_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_human_step_files_step ON human_step_files(human_step_id);
"""


ESCALATION_SETTING = "human_step_escalation_hours"
ESCALATION_DEFAULT_HOURS = 24
TASK_COLUMNS = (("reminded_at", "TEXT"), ("escalated_at", "TEXT"), ("escalated_to", "INTEGER REFERENCES users(id)"),
                ("form_spec", "TEXT"), ("form_values", "TEXT"))  # 연 때의 입력 칸·적은 값(2026-11-30)


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.executescript(FILES_SCHEMA)
    tcols = {r[1] for r in conn.execute("PRAGMA table_info(human_step_tasks)")}
    for name, decl in TASK_COLUMNS:  # 기한 지남·넘김(2026-11-29)
        if name not in tcols:
            conn.execute(f"ALTER TABLE human_step_tasks ADD COLUMN {name} {decl}")  # noqa: S608 — 내부 고정 이름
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
        "INSERT INTO human_step_tasks (pipeline_run_id, stage_id, attempt, assignee_user_id, instructions, input_text, due_at, form_spec) "
        "VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ? IS NULL THEN NULL ELSE datetime('now', ?) END, ?)",
        (run["id"], stage["id"], attempt, assignee, stage["instructions"] or "", (input_text or "")[:MAX_OUTPUT_CHARS],
         due, f"+{int(due or 0)} hours", _value(stage, "human_form")))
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


def complete(conn: sqlite3.Connection, user_id: int, task_id: int, output: str, values: dict | None = None) -> dict:
    """결과를 적어 끝낸다(한 번만). 다음 단계로 잇는 일은 호출자가 엔진에 맞게 한다(`continue_run`)."""
    from hair_platform import audit

    output = (output or "").strip()
    task = _row(conn, task_id)
    if task["status"] != "pending" or task["run_status"] != "paused_for_approval":
        raise ValueError("human_step_not_pending")
    files = list_files(conn, task_id, with_text=True)
    spec = form_fields(task.get("form_spec"))
    clean = check_values(spec, values or {}) if spec else {}  # 입력 칸(2026-11-30) — 틀리면 FormError
    if not output and not files and not clean:
        raise ValueError("empty_output")
    if clean:
        output = form_section(spec, clean) + (("\n\n" + output) if output else "")
    if files:  # 첨부 파일(2026-11-29) — 문서에서 뽑은 글을 붙여 다음 AI 단계·결과물에 넘긴다
        output = ((output + "\n\n") if output else "") + _files_section(files)
    claimed = conn.execute("UPDATE human_step_tasks SET status = 'done', output = ?, completed_at = datetime('now'), completed_by = ?, "
                           "form_values = ? WHERE id = ? AND status = 'pending'",
                           (output[:MAX_OUTPUT_CHARS], user_id, json.dumps(clean, ensure_ascii=False) if clean else None, task_id))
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


def ask_final_approval(conn: sqlite3.Connection, task: dict, stage_row_id: int) -> bool:
    """중요한 업무의 마지막 단계면 사람이 쓴 최종본도 결재에 올린다(2026-12-11). 올렸으면 True."""
    from hair_platform import approvals, audit

    last = conn.execute("SELECT MAX(seq_order) FROM pipeline_stages WHERE pipeline_template_id = ?", (task["template_id"],)).fetchone()[0]
    important = conn.execute("SELECT full_approval_line FROM tasks WHERE id = ?", (task["task_id"],)).fetchone()
    if task["seq_order"] != last or important is None or not important[0]:
        return False
    conn.execute("UPDATE deliverables SET status = 'pending_review' WHERE id = (SELECT deliverable_id FROM pipeline_run_stages WHERE id = ?)",
                 (stage_row_id,))
    approvals.create_approval_chain(conn, task["actor_id"], "pipeline_run_stage", stage_row_id)
    audit.record(conn, task["actor_id"], "pipeline_stage_awaiting_approval", "pipeline_run_stage", stage_row_id, after={"human_step": task["id"]})
    return True


def continue_legacy(conn: sqlite3.Connection, task: dict) -> None:
    """기존 엔진 — 단계 기록을 남기고 다음 단계로(없으면 완료). 다음 단계 실행은 호출자가 작업 큐에 넣는다."""
    if ask_final_approval(conn, task, record_stage_row(conn, task)):
        conn.commit()
        return  # 실행은 승인 대기(paused_for_approval) 그대로
    run = conn.execute("SELECT pipeline_template_id, current_stage_seq FROM pipeline_runs WHERE id = ?",
                       (task["pipeline_run_id"],)).fetchone()
    nxt = conn.execute("SELECT MIN(seq_order) FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order > ?",
                       (run["pipeline_template_id"], task["seq_order"])).fetchone()[0]
    if nxt is None:
        conn.execute("UPDATE pipeline_runs SET status = 'completed', finished_at = datetime('now') WHERE id = ?", (task["pipeline_run_id"],))
    else:
        conn.execute("UPDATE pipeline_runs SET status = 'running', current_stage_seq = ? WHERE id = ?", (nxt, task["pipeline_run_id"]))
    conn.commit()


def _item(conn: sqlite3.Connection, t: dict, kind: str) -> dict:
    overdue = bool(t["due_at"]) and conn.execute("SELECT ? < datetime('now')", (t["due_at"],)).fetchone()[0] == 1
    return {"type": kind, "human_step_id": t["id"], "run_id": t["pipeline_run_id"], "task_id": t["task_id"],
            "template_name": t["template_name"], "template_id": t["template_id"], "stage_name": t["stage_name"],
            "instructions": t["instructions"], "input_preview": (t["input_text"] or "")[:1500], "due_at": t["due_at"],
            "overdue": overdue, "created_at": t["created_at"], "assignee_name": t["assignee_name"],
            "escalated_at": t.get("escalated_at"), "files": list_files(conn, t["id"]), "form": form_fields(t.get("form_spec"))}


def for_user(conn: sqlite3.Connection, user_id: int, role: str | None = None) -> list[dict]:
    """인박스 — 내가 맡은 열린 사람 작업(실행이 아직 이 작업을 기다리는 것만), 그리고 기한이 지나 내게 넘어온 작업."""
    waiting = "t.status = 'pending' AND r.status = 'paused_for_approval'"
    try:
        ids = [r[0] for r in conn.execute(
            f"SELECT t.id FROM human_step_tasks t JOIN pipeline_runs r ON r.id = t.pipeline_run_id WHERE t.assignee_user_id = ? "  # noqa: S608
            f"AND {waiting} ORDER BY t.id", (user_id,))]
        esc = [r[0] for r in conn.execute(
            f"SELECT t.id FROM human_step_tasks t JOIN pipeline_runs r ON r.id = t.pipeline_run_id WHERE {waiting} "  # noqa: S608
            "AND t.escalated_at IS NOT NULL AND t.assignee_user_id != ? AND (t.escalated_to = ? OR (t.escalated_to IS NULL AND ? IN "
            "('admin', 'manager'))) ORDER BY t.id", (user_id, user_id, role or ""))]
    except sqlite3.OperationalError:
        return []
    return [_item(conn, _row(conn, i), "human_step") for i in ids] + [_item(conn, _row(conn, i), "human_step_escalated") for i in esc]


def task_view(conn: sqlite3.Connection, task_id: int) -> dict:
    return _row(conn, task_id)


# ================================================================== 기한 지남·넘김(2026-11-29)


def escalation_hours(conn: sqlite3.Connection) -> int | None:
    """기한이 지나고 몇 시간 뒤에 넘길지 — 설정이 없으면 기본 24시간, 0이면 끔(None)."""
    from hair_platform import resource_lifecycle

    v = resource_lifecycle.get_setting(conn, ESCALATION_SETTING)
    if v is None:
        return ESCALATION_DEFAULT_HOURS
    return int(v) or None


def set_escalation_hours(conn: sqlite3.Connection, actor_id: int, hours: int | None) -> dict:
    from hair_platform import audit

    if hours is not None and not 1 <= int(hours) <= 336:
        raise ValueError("escalation_hours_out_of_range")
    before = escalation_hours(conn)
    conn.execute("INSERT INTO resource_settings (key, value, updated_by) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                 "value = excluded.value, updated_by = excluded.updated_by, updated_at = datetime('now')",
                 (ESCALATION_SETTING, str(int(hours)) if hours else "0", actor_id))
    audit.record(conn, actor_id, "human_step_escalation_policy_set", "resource_settings", None,
                 before={"hours": before}, after={"hours": hours})
    conn.commit()
    return {"human_step_escalation_hours": hours}


def _escalation_target(conn: sqlite3.Connection, t: dict) -> int | None:
    """맡은 사람의 상사(결재할 수 있는 사람) → 그 프로세스 책임자 → 없음(admin·manager 누구나)."""
    from hair_platform import approvals

    mgr = conn.execute("SELECT manager_id FROM users WHERE id = ?", (t["assignee_user_id"],)).fetchone()
    for cand in ((mgr[0] if mgr else None),
                 conn.execute("SELECT owner_id FROM pipeline_templates WHERE id = ?", (t["template_id"],)).fetchone()[0]):
        if cand and cand != t["assignee_user_id"] and approvals.can_decide(conn, cand):
            return cand
    return None


def check_overdue(conn: sqlite3.Connection) -> dict:
    """자동화 루프 — 기한 지난 작업을 한 번 표시하고, 기한 + N시간이 지나면 넘긴다. 표시·넘긴 수."""
    from hair_platform import audit

    try:
        rows = conn.execute(
            "SELECT t.id FROM human_step_tasks t JOIN pipeline_runs r ON r.id = t.pipeline_run_id WHERE t.status = 'pending' "
            "AND r.status = 'paused_for_approval' AND t.due_at IS NOT NULL AND t.due_at < datetime('now') "
            "AND (t.reminded_at IS NULL OR t.escalated_at IS NULL)").fetchall()
    except sqlite3.OperationalError:
        return {"reminded": 0, "escalated": 0}
    hours = escalation_hours(conn)
    reminded = escalated = 0
    for (tid,) in rows:
        t = _row(conn, tid)
        if t["reminded_at"] is None:
            conn.execute("UPDATE human_step_tasks SET reminded_at = datetime('now') WHERE id = ?", (tid,))
            audit.record(conn, t["actor_id"], "human_step_overdue", "pipeline_run", t["pipeline_run_id"],
                         after={"human_step_id": tid, "assignee_user_id": t["assignee_user_id"], "due_at": t["due_at"]})
            reminded += 1
        late = hours and conn.execute("SELECT ? <= datetime('now', ?)", (t["due_at"], f"-{int(hours)} hours")).fetchone()[0] == 1
        if late and t["escalated_at"] is None:
            target = _escalation_target(conn, t)
            conn.execute("UPDATE human_step_tasks SET escalated_at = datetime('now'), escalated_to = ? WHERE id = ?", (target, tid))
            audit.record(conn, t["actor_id"], "human_step_escalated", "pipeline_run", t["pipeline_run_id"],
                         after={"human_step_id": tid, "escalated_to": target, "after_hours": hours})
            escalated += 1
    if reminded or escalated:
        conn.commit()
    return {"reminded": reminded, "escalated": escalated}


def can_reassign(user, task: dict) -> bool:
    return user["role"] in ("admin", "manager") or task["assignee_user_id"] == user["id"]


def reassign(conn: sqlite3.Connection, actor_id: int, task_id: int, new_user_id: int) -> dict:
    """다른 사람에게 맡긴다 — 기한은 단계 기한만큼 새로 잡고, 기한 지남·넘김 표시는 지운다."""
    from hair_platform import audit

    t = _row(conn, task_id)
    if t["status"] != "pending" or t["run_status"] != "paused_for_approval":
        raise ValueError("human_step_not_pending")
    u = conn.execute("SELECT id FROM users WHERE id = ? AND is_active = 1 AND role != 'viewer'", (new_user_id,)).fetchone()
    if u is None:
        raise ValueError("invalid_human_assignee")
    if new_user_id == t["assignee_user_id"]:
        raise ValueError("same_assignee")
    due = conn.execute("SELECT human_due_hours FROM pipeline_stages WHERE id = ?", (t["stage_id"],)).fetchone()
    hours = due[0] if due else None
    conn.execute("UPDATE human_step_tasks SET assignee_user_id = ?, reminded_at = NULL, escalated_at = NULL, escalated_to = NULL, "
                 "due_at = CASE WHEN ? IS NULL THEN due_at ELSE datetime('now', ?) END WHERE id = ?",
                 (new_user_id, hours, f"+{int(hours or 0)} hours", task_id))
    audit.record(conn, actor_id, "human_step_reassigned", "pipeline_run", t["pipeline_run_id"],
                 before={"assignee_user_id": t["assignee_user_id"]}, after={"assignee_user_id": new_user_id, "human_step_id": task_id})
    conn.commit()
    return task_view(conn, task_id)


def overdue_events(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """팀 채널 알림(`integrations.collect_events`) — 표시된 기한 지난 작업과 넘긴 작업. 다시 맡기면 표시가 지워진다."""
    try:
        rows = conn.execute(
            "SELECT t.id FROM human_step_tasks t JOIN pipeline_runs r ON r.id = t.pipeline_run_id "
            "WHERE t.status = 'pending' AND r.status = 'paused_for_approval' AND t.reminded_at IS NOT NULL").fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for (tid,) in rows:
        t = _row(conn, tid)
        out.append((f"human_step:{tid}:overdue:{t['assignee_user_id']}", "human_step_overdue",
                    f"[HAIR] 사람 작업 기한 지남: 「{t['template_name']}」 {t['stage_name']} — 맡은 사람 {t['assignee_name']}(기한 {t['due_at']})"))
        if t["escalated_at"]:
            to = conn.execute("SELECT username FROM users WHERE id = ?", (t["escalated_to"],)).fetchone() if t["escalated_to"] else None
            out.append((f"human_step:{tid}:escalated:{t['escalated_to']}", "human_step_overdue",
                        f"[HAIR] 사람 작업 넘김: 「{t['template_name']}」 {t['stage_name']} — {t['assignee_name']}님의 작업이 오래 멈춰 "
                        f"{to[0] if to else 'admin·manager 누구나'}에게 넘겼습니다"))
    return out


# ================================================================== 첨부 파일(2026-11-29)


def _ext(filename: str) -> str:
    i = filename.rfind(".")
    return filename[i:].lower() if i >= 0 else ""


def add_file(conn: sqlite3.Connection, user_id: int, task_id: int, filename: str, data: bytes) -> dict:
    from hair_platform import audit, documents

    t = _row(conn, task_id)
    if t["status"] != "pending" or t["run_status"] != "paused_for_approval":
        raise ValueError("human_step_not_pending")
    name = (filename or "").replace("/", "_").replace("\\", "_").strip()[:200] or "첨부 파일"
    ext = _ext(name)
    ctype = IMAGE_TYPES.get(ext) or DOC_TYPES.get(ext)
    if ctype is None:
        raise ValueError("unsupported_file_type")
    if not data:
        raise ValueError("empty_file")
    if len(data) > MAX_FILE_BYTES:
        raise ValueError("file_too_large")
    if conn.execute("SELECT COUNT(*) FROM human_step_files WHERE human_step_id = ?", (task_id,)).fetchone()[0] >= MAX_FILES:
        raise ValueError("too_many_files")
    text = None
    if ext in DOC_TYPES:
        try:
            text = documents.extract_text(name, data)[:FILE_TEXT_CHARS * 2]
        except ValueError:
            text = None  # 글을 뽑을 수 없으면 이름만 넘긴다
    fid = conn.execute("INSERT INTO human_step_files (human_step_id, filename, content_type, size, data, extracted_text, uploaded_by) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)", (task_id, name, ctype, len(data), data, text, user_id)).lastrowid
    audit.record(conn, user_id, "human_step_file_added", "pipeline_run", t["pipeline_run_id"],
                 after={"human_step_id": task_id, "file_id": fid, "filename": name, "size": len(data)})
    conn.commit()
    return {"id": fid, "filename": name, "content_type": ctype, "size": len(data), "has_text": bool(text)}


def list_files(conn: sqlite3.Connection, task_id: int, with_text: bool = False) -> list[dict]:
    try:
        rows = conn.execute("SELECT id, filename, content_type, size, extracted_text, created_at FROM human_step_files "
                            "WHERE human_step_id = ? ORDER BY id", (task_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    out = []
    for r in rows:
        d = {"id": r["id"], "filename": r["filename"], "content_type": r["content_type"], "size": r["size"],
             "has_text": bool(r["extracted_text"]), "created_at": r["created_at"]}
        if with_text:
            d["text"] = r["extracted_text"]
        out.append(d)
    return out


def _files_section(files: list[dict]) -> str:
    lines = ["## 첨부 파일"]
    for f in files:
        kb = max(1, round(f["size"] / 1024))
        lines.append(f"### {f['filename']} ({kb}KB)")
        text = (f.get("text") or "").strip()
        if text:
            lines.append(text[:FILE_TEXT_CHARS] + ("\n…(이하 생략)" if len(text) > FILE_TEXT_CHARS else ""))
        else:
            lines.append("(글을 뽑을 수 없는 파일 — 사진 등. 원본은 업무 화면에서 내려받을 수 있습니다.)")
    return "\n".join(lines)


def get_file(conn: sqlite3.Connection, file_id: int) -> dict:
    r = conn.execute("SELECT f.*, t.pipeline_run_id, t.assignee_user_id, t.status AS step_status FROM human_step_files f "
                     "JOIN human_step_tasks t ON t.id = f.human_step_id WHERE f.id = ?", (file_id,)).fetchone()
    if r is None:
        raise LookupError("file_not_found")
    return dict(r)


def can_view_file(conn: sqlite3.Connection, user, f: dict) -> bool:
    """실행을 시작·요청한 사람, 맡은 사람, admin·manager."""
    if user["role"] in ("admin", "manager") or f["assignee_user_id"] == user["id"] or f["uploaded_by"] == user["id"]:
        return True
    r = conn.execute("SELECT r.actor_id, b.submitted_by FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id "
                     "JOIN briefs b ON b.id = k.brief_id WHERE r.id = ?", (f["pipeline_run_id"],)).fetchone()
    return bool(r) and user["id"] in (r["actor_id"], r["submitted_by"])


def delete_file(conn: sqlite3.Connection, user_id: int, file_id: int) -> None:
    from hair_platform import audit

    f = get_file(conn, file_id)
    if f["step_status"] != "pending":
        raise ValueError("human_step_not_pending")  # 끝낸 뒤에는 결과물의 근거라 지우지 않는다
    conn.execute("DE" "LETE FROM human_step_files WHERE id = ?", (file_id,))
    audit.record(conn, user_id, "human_step_file_removed", "pipeline_run", f["pipeline_run_id"],
                 before={"file_id": file_id, "filename": f["filename"]})
    conn.commit()


def files_for_run(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    """업무 화면 — 이 실행의 사람 작업 단계에 올린 파일(내려받기 목록)."""
    try:
        rows = conn.execute("SELECT f.id, f.filename, f.size, s.name AS stage_name FROM human_step_files f "
                            "JOIN human_step_tasks t ON t.id = f.human_step_id JOIN pipeline_stages s ON s.id = t.stage_id "
                            "WHERE t.pipeline_run_id = ? ORDER BY f.id", (run_id,)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in rows]


# ================================================================== 입력 칸(2026-11-30, AI Native 재분석 Phase D — 6번)
# 사람 작업의 결과는 글과 파일뿐이었다 — 금액·날짜·승인 여부처럼 다음 단계나 다른 시스템이 그대로 써야 하는 값도 글 속에 섞였다.
# 단계마다 입력 칸을 한 줄에 하나씩 적는다: `라벨 | 종류 | 필수 | 선택지1, 선택지2`(종류: 글·숫자·날짜·예/아니오·선택 — 뒤 둘은 생략 가능).
# 끝낼 때 값을 검사하고(필수·숫자·날짜 YYYY-MM-DD·선택지 안), 결과 맨 앞 "## 입력한 값"으로 다음 단계에 넘기며, 구조 그대로
# `human_step_tasks.form_values`(JSON)에 남는다. 작업을 연 때의 칸으로 검사한다(`form_spec` — 실행마다 시작할 때 설정과 같은 원칙).

FORM_TYPES = {"글": "text", "텍스트": "text", "text": "text", "숫자": "number", "number": "number", "날짜": "date", "date": "date",
              "예/아니오": "yesno", "예아니오": "yesno", "yesno": "yesno", "선택": "choice", "choice": "choice"}
FORM_TYPE_LABEL = {"text": "글", "number": "숫자", "date": "날짜", "yesno": "예/아니오", "choice": "선택"}
MAX_FORM_FIELDS = 10


class FormError(ValueError):
    def __init__(self, errors: dict[str, str]):
        super().__init__("form_invalid")
        self.errors = errors


def parse_form_spec(text: str | None) -> list[dict]:
    """`라벨 | 종류 | 필수 | 선택지` 줄들 → 칸 목록. 틀리면 ValueError("invalid_human_form:<이유>")."""
    fields: list[dict] = []
    for n, line in enumerate((text or "").splitlines(), start=1):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split("|")]
        label = parts[0][:60]
        kind = FORM_TYPES.get((parts[1] if len(parts) > 1 and parts[1] else "글").lower())
        if not label:
            raise ValueError(f"invalid_human_form:{n}번째 줄 — 라벨이 비었습니다")
        if kind is None:
            raise ValueError(f"invalid_human_form:{n}번째 줄 — 종류는 글·숫자·날짜·예/아니오·선택 중 하나입니다")
        required = len(parts) > 2 and parts[2] in ("필수", "required", "y", "예")
        options = [o.strip() for o in (parts[3] if len(parts) > 3 else "").split(",") if o.strip()][:20]
        if kind == "choice" and len(options) < 2:
            raise ValueError(f"invalid_human_form:{n}번째 줄 — 선택은 선택지를 2개 이상 적으세요(쉼표로 구분)")
        if any(f["label"] == label for f in fields):
            raise ValueError(f"invalid_human_form:{n}번째 줄 — 같은 라벨이 이미 있습니다")
        fields.append({"key": f"f{len(fields) + 1}", "label": label, "type": kind, "required": required, "options": options})
    if len(fields) > MAX_FORM_FIELDS:
        raise ValueError(f"invalid_human_form:입력 칸은 {MAX_FORM_FIELDS}개까지입니다")
    return fields


def form_spec_text(fields: list[dict]) -> str:
    return "\n".join(" | ".join([f["label"], FORM_TYPE_LABEL[f["type"]]] + (["필수"] if f["required"] else ([""] if f["options"] else []))
                                 + ([", ".join(f["options"])] if f["options"] else [])) for f in fields)


def form_fields(raw) -> list[dict]:
    if not raw:
        return []
    try:
        return json.loads(raw) if isinstance(raw, str) else list(raw)
    except (TypeError, ValueError):
        return []


def check_values(fields: list[dict], values: dict) -> dict:
    """적은 값 검사 — 맞으면 {라벨: 값}(숫자는 숫자, 예/아니오는 True/False), 틀리면 FormError({key: 이유})."""
    import re
    from datetime import date

    errors: dict[str, str] = {}
    out: dict = {}
    for f in fields:
        raw = values.get(f["key"])
        text = "" if raw is None else str(raw).strip()
        if f["type"] == "yesno":
            if text in ("", "None"):
                if f["required"]:
                    errors[f["key"]] = "예·아니오를 고르세요"
                continue
            out[f["label"]] = text in ("true", "True", "1", "예", "yes")
            continue
        if not text:
            if f["required"]:
                errors[f["key"]] = "꼭 적어야 합니다"
            continue
        if f["type"] == "number":
            try:
                num = float(text.replace(",", ""))
            except ValueError:
                errors[f["key"]] = "숫자로 적으세요"
                continue
            out[f["label"]] = int(num) if num.is_integer() else num
        elif f["type"] == "date":
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
                errors[f["key"]] = "날짜는 YYYY-MM-DD로 적으세요"
                continue
            try:
                date.fromisoformat(text)
            except ValueError:
                errors[f["key"]] = "없는 날짜입니다"
                continue
            out[f["label"]] = text
        elif f["type"] == "choice":
            if text not in f["options"]:
                errors[f["key"]] = "선택지 중에서 고르세요"
                continue
            out[f["label"]] = text
        else:
            out[f["label"]] = text[:2000]
    if errors:
        raise FormError(errors)
    return out


def form_section(fields: list[dict], clean: dict) -> str:
    lines = ["## 입력한 값"]
    for f in fields:
        if f["label"] in clean:
            v = clean[f["label"]]
            lines.append(f"- {f['label']}: " + (("예" if v else "아니오") if f["type"] == "yesno" else str(v)))
    return "\n".join(lines)
