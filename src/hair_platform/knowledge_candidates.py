"""끝난 결과를 지식 후보로(2026-12-01, AI Native Phase P — 3번).

승인까지 끝난 좋은 결과가 지식 베이스로 가려면 누군가 결과물마다 "지식베이스로 보내기"를 눌러야 했고, 대개 아무도 누르지 않아
다음 일에서 다시 쓰이지 않았다. 파이프라인마다 **"끝난 결과를 지식 후보로"**를 켜면:

- 그 뒤에 끝난 실행의 마지막 단계 결과(승인된 것)가 후보로 쌓인다(자동화 루프·인박스를 열 때 훑는다).
- 프로세스 책임자(없으면 옵션을 켠 사람, 그 계정도 없으면 admin)의 인박스에 "지식 후보" 카드 → **지식으로 보내기**는 지금의
  "지식베이스로 보내기"와 같은 길이다(admin이면 바로 등록, 아니면 admin 결재). **넘기기**는 후보에서 뺀다.

자동으로 등록하지 않는다 — 지식 베이스는 모든 AI 답의 근거가 되므로 사람이 한 번 본다(HITL). 결재 대신 후보로 두는 까닭:
자동 제출은 요청한 사람이 admin이면 본인 결재 금지에 걸려 아무도 결정하지 못하는 경우가 생긴다.
"""

from __future__ import annotations

import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    template_id INTEGER NOT NULL,
    run_id INTEGER NOT NULL UNIQUE,
    deliverable_id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'sent', 'dismissed')),
    submission_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    decided_by INTEGER,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_knowledge_candidates_status ON knowledge_candidates(status, template_id);
"""
MAX_PER_SWEEP = 50
CARD_LIMIT = 10


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    for col, decl in (("results_to_knowledge", "INTEGER NOT NULL DEFAULT 0"), ("results_to_knowledge_since", "TEXT"),
                      ("results_to_knowledge_by", "INTEGER")):
        if col not in cols:
            conn.execute(f"ALTER TABLE pipeline_templates ADD COLUMN {col} {decl}")  # noqa: S608 — 고정 이름


def set_option(conn: sqlite3.Connection, actor_id: int, template_id: int, on: bool) -> dict:
    from hair_platform import audit

    row = conn.execute("SELECT id, results_to_knowledge FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    if row is None:
        raise LookupError("pipeline_template_not_found")
    if bool(row["results_to_knowledge"]) != on:
        # 켤 때마다 기준 시각을 새로 — 꺼 둔 동안 끝난 실행은 후보로 올리지 않는다.
        conn.execute("UPDATE pipeline_templates SET results_to_knowledge = ?, "
                     "results_to_knowledge_since = CASE WHEN ? THEN datetime('now') ELSE results_to_knowledge_since END, "
                     "results_to_knowledge_by = CASE WHEN ? THEN ? ELSE results_to_knowledge_by END WHERE id = ?",
                     (1 if on else 0, on, on, actor_id, template_id))
        audit.record(conn, actor_id, "results_to_knowledge_set", "pipeline_templates", template_id,
                     before={"on": bool(row["results_to_knowledge"])}, after={"on": on})
        conn.commit()
    return {"template_id": template_id, "on": on}


def sweep(conn: sqlite3.Connection) -> int:
    """옵션을 켠 파이프라인의 끝난 실행에서 마지막 단계의 승인된 결과를 후보로 올린다. 올린 수."""
    try:
        runs = conn.execute(
            "SELECT r.id AS run_id, r.pipeline_template_id AS template_id FROM pipeline_runs r "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id "
            "WHERE t.results_to_knowledge = 1 AND r.status = 'completed' AND r.finished_at >= t.results_to_knowledge_since "
            "AND NOT EXISTS (SELECT 1 FROM knowledge_candidates c WHERE c.run_id = r.id) ORDER BY r.id LIMIT ?",
            (MAX_PER_SWEEP,)).fetchall()
    except sqlite3.OperationalError:
        return 0
    added = 0
    for r in runs:
        last = conn.execute(
            "SELECT rs.deliverable_id FROM pipeline_run_stages rs JOIN pipeline_stages s ON s.id = rs.stage_id "
            "JOIN deliverables d ON d.id = rs.deliverable_id AND d.status = 'approved' "
            "WHERE rs.pipeline_run_id = ? AND rs.status IN ('passed', 'approved') ORDER BY s.seq_order DESC, rs.id DESC LIMIT 1",
            (r["run_id"],)).fetchone()
        if last is None:
            # 결과물이 없는 실행(사람 작업만 등) — 다시 보지 않게 넘긴 것으로 남긴다.
            conn.execute("INSERT OR IGNORE INTO knowledge_candidates (template_id, run_id, deliverable_id, status) "
                         "VALUES (?, ?, 0, 'dismissed')", (r["template_id"], r["run_id"]))
            continue
        conn.execute("INSERT OR IGNORE INTO knowledge_candidates (template_id, run_id, deliverable_id) VALUES (?, ?, ?)",
                     (r["template_id"], r["run_id"], last["deliverable_id"]))
        added += 1
    if runs:
        conn.commit()
    return added


def _recipient(conn: sqlite3.Connection, template) -> int | None:
    active = {r[0] for r in conn.execute("SELECT id FROM users WHERE is_active = 1 AND role IN ('admin', 'manager')")}
    for uid in (template["owner_id"], template["results_to_knowledge_by"]):
        if uid and uid in active:
            return uid
    return None


def inbox_items(conn: sqlite3.Connection, user_id: int, role: str) -> list[dict]:
    if role not in ("admin", "manager"):
        return []
    try:
        sweep(conn)
        rows = conn.execute(
            "SELECT c.id, c.run_id, c.deliverable_id, c.created_at, t.id AS template_id, t.name AS template_name, t.owner_id, "
            "t.results_to_knowledge_by, d.task_id, SUBSTR(d.content, 1, 160) AS excerpt FROM knowledge_candidates c "
            "JOIN pipeline_templates t ON t.id = c.template_id JOIN deliverables d ON d.id = c.deliverable_id "
            "WHERE c.status = 'candidate' ORDER BY c.id DESC").fetchall()
    except sqlite3.OperationalError:
        return []
    mine = []
    for r in rows:
        to = _recipient(conn, r)
        if to == user_id or (to is None and role == "admin"):
            mine.append({k: r[k] for k in ("id", "run_id", "deliverable_id", "task_id", "template_id", "template_name", "excerpt", "created_at")})
    if not mine:
        return []
    return [{"type": "knowledge_candidates", "candidates": mine[:CARD_LIMIT], "count": len(mine)}]


def _candidate(conn: sqlite3.Connection, candidate_id: int):
    row = conn.execute("SELECT c.*, t.name AS template_name FROM knowledge_candidates c "
                       "JOIN pipeline_templates t ON t.id = c.template_id WHERE c.id = ?", (candidate_id,)).fetchone()
    if row is None:
        raise LookupError("knowledge_candidate_not_found")
    if row["status"] != "candidate":
        raise ValueError("knowledge_candidate_decided")
    return row


def send(conn: sqlite3.Connection, actor_id: int, actor_role: str, candidate_id: int) -> dict:
    """지금의 "지식베이스로 보내기"와 같은 길로 제출한다. 반환값의 needs_registration이면 호출자가 등록 작업을 띄운다."""
    from hair_platform import knowledge_submissions

    row = _candidate(conn, candidate_id)
    result = knowledge_submissions.submit(conn, actor_id, actor_role, "deliverable", row["deliverable_id"],
                                          note=f"파이프라인 「{row['template_name']}」 실행 #{row['run_id']}의 결과(지식 후보)")
    conn.execute("UPDATE knowledge_candidates SET status = 'sent', submission_id = ?, decided_by = ?, decided_at = datetime('now') "
                 "WHERE id = ?", (result["id"], actor_id, candidate_id))
    conn.commit()
    return result


def dismiss(conn: sqlite3.Connection, actor_id: int, candidate_id: int) -> None:
    from hair_platform import audit

    _candidate(conn, candidate_id)
    conn.execute("UPDATE knowledge_candidates SET status = 'dismissed', decided_by = ?, decided_at = datetime('now') WHERE id = ?",
                 (actor_id, candidate_id))
    audit.record(conn, actor_id, "knowledge_candidate_dismissed", "knowledge_candidates", candidate_id)
    conn.commit()
