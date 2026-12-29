"""업무 요청 한 건의 흐름 — 접수 → 진행 → 확인 → 완료(2026-12-10, 업무 요청 전 과정 점검).

점검에서 나온 문제: 구성원이 요청을 올려도 아무에게도 알리지 않았고, 요청한 사람은 고치거나 거둘 수 없었고, 다 끝나도 요청은
"검토됨"에 머물렀다.

- `handler_of()`·`new_for()` — 새 요청은 요청자의 직속 상사(없으면 admin·manager 누구나)에게 간다.
- `update_text()`·`withdraw()` — 할 일로 나누기 전에는 요청자가 고치고 거둔다. `decline()` — 상사가 사유를 적어 돌려보낸다.
- `progress_map()` — 할 일·실행에서 계산한 진행 상태. `confirm()` — 요청자가 결과를 확인하고 닫는다."""

from __future__ import annotations

import json
import re
import sqlite3

from hair_platform import approvals, audit, deliverables, work_titles

CLOSED = ("withdrawn", "declined", "done")
NEW_DAYS = 30
_SUGGESTED_RE = re.compile(r"\[추천 실행 방식\]\s*(.+?)\s*$", re.MULTILINE)


def handler_of(conn: sqlite3.Connection, user_id: int) -> int | None:
    """이 사람의 요청을 처리할 사람 — 결정할 수 있는 가장 가까운 상사. 없으면 None(admin·manager 누구나)."""
    return approvals.direct_boss(conn, user_id)


def suggested_template(conn: sqlite3.Connection, text: str) -> dict | None:
    """요청에 맞는 파이프라인 — 요청할 때 추천받은 것, 없으면 지금 글로 추천."""
    named = _SUGGESTED_RE.search(text or "")
    if named:
        row = conn.execute("SELECT id, name FROM pipeline_templates WHERE name = ? AND is_active = 1", (named.group(1),)).fetchone()
        if row is not None:
            return {"id": row["id"], "name": row["name"]}
    from hair_platform import wizard

    best = wizard.best_template(conn, text or "")
    return {"id": best["id"], "name": best["name"]} if best else None


def new_for(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """이 admin·manager가 처리할 새 요청 — 아직 할 일로 나누지 않은 구성원의 요청."""
    from hair_platform import resource_lifecycle

    mine = {None, user_id, *resource_lifecycle.delegators_for(conn, user_id)}
    out = []
    handlers: dict[int, int | None] = {}
    for r in conn.execute(
            "SELECT b.id, b.raw_text, b.submitted_by, b.created_at, u.username FROM briefs b JOIN users u ON u.id = b.submitted_by "
            "WHERE b.status = 'submitted' AND u.role NOT IN ('admin', 'manager') AND b.created_at >= datetime('now', ?) "
            "AND NOT EXISTS (SELECT 1 FROM tasks t WHERE t.brief_id = b.id) ORDER BY b.id LIMIT 200", (f"-{NEW_DAYS} days",)):
        who = r["submitted_by"]
        if who not in handlers:
            handlers[who] = handler_of(conn, who)
        if handlers[who] not in mine:
            continue
        out.append({"brief_id": r["id"], "brief_title": work_titles.short(_SUGGESTED_RE.sub("", r["raw_text"]).strip()),
                    "brief_text": _SUGGESTED_RE.sub("", r["raw_text"]).strip()[:1500], "requested_by_username": r["username"],
                    "created_at": r["created_at"], "suggested_template": suggested_template(conn, r["raw_text"])})
        if len(out) >= 20:
            break
    return out


def _get(conn: sqlite3.Connection, brief_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM briefs WHERE id = ?", (brief_id,)).fetchone()
    if row is None:
        raise LookupError("brief_not_found")
    return row


def _open_for_change(conn: sqlite3.Connection, brief: sqlite3.Row) -> None:
    if brief["status"] in CLOSED:
        raise ValueError("이미 닫힌 업무 요청입니다")
    if conn.execute("SELECT 1 FROM tasks WHERE brief_id = ? LIMIT 1", (brief["id"],)).fetchone():
        raise ValueError("이미 진행 중인 업무 요청입니다 — 멈추려면 진행 화면에서 실행을 중단하세요")


def update_text(conn: sqlite3.Connection, user_id: int, brief_id: int, text: str) -> None:
    brief = _get(conn, brief_id)
    if brief["submitted_by"] != user_id:
        raise PermissionError("요청한 사람만 고칠 수 있습니다")
    _open_for_change(conn, brief)
    if not text.strip():
        raise ValueError("업무 요청 내용을 입력하세요")
    conn.execute("UPDATE briefs SET raw_text = ? WHERE id = ?", (text.strip(), brief_id))
    audit.record(conn, user_id, "brief_updated", "briefs", brief_id)
    conn.commit()


def _close(conn: sqlite3.Connection, user_id: int, brief_id: int, status: str, note: str | None = None) -> None:
    conn.execute("UPDATE briefs SET status = ?, status_note = ? WHERE id = ?", (status, note, brief_id))
    audit.record(conn, user_id, f"brief_{status}", "briefs", brief_id, after={"reason": note} if note else None)
    conn.commit()


def withdraw(conn: sqlite3.Connection, user_id: int, brief_id: int) -> None:
    brief = _get(conn, brief_id)
    if brief["submitted_by"] != user_id:
        raise PermissionError("요청한 사람만 거둘 수 있습니다")
    _open_for_change(conn, brief)
    _close(conn, user_id, brief_id, "withdrawn")


def decline(conn: sqlite3.Connection, user_id: int, brief_id: int, reason: str) -> None:
    brief = _get(conn, brief_id)
    _open_for_change(conn, brief)
    if not reason.strip():
        raise ValueError("돌려보내는 사유를 적어 주세요 — 요청한 사람에게 전달됩니다")
    _close(conn, user_id, brief_id, "declined", reason.strip()[:1000])


# 결과가 나온 할 일 — 승인된 최종 결과물이 있거나 파이프라인이 끝까지 갔다. 고쳐 달라고 했으면 그 뒤에 나온 것만(2026-12-11).
_FINISHED_SQL = (f"(EXISTS (SELECT 1 FROM deliverables d WHERE d.task_id = t.id AND d.status = 'approved' AND {deliverables.FINAL_DELIVERABLE_SQL} "
                 "AND d.created_at > COALESCE(t.change_requested_at, '')) "
                 "OR EXISTS (SELECT 1 FROM pipeline_runs r WHERE r.task_id = t.id AND r.status = 'completed' "
                 "AND COALESCE(r.finished_at, '9') > COALESCE(t.change_requested_at, '')))")


def progress_map(conn: sqlite3.Connection, briefs: list) -> dict[int, str]:
    """업무 요청마다 진행 상태 — waiting(접수 대기)·in_progress·approval(결재 대기)·confirm(확인 필요)·done·declined·withdrawn."""
    if not briefs:
        return {}
    ids = [b["id"] for b in briefs]
    lo, hi = min(ids), max(ids)  # 목록 한 쪽의 범위만 묶어 센다(요청 수천 건이어도 쿼리 셋)
    tasks = {r[0]: r for r in conn.execute(f"SELECT t.brief_id, COUNT(*), SUM(t.status = 'done'), SUM(t.status = 'done' OR {_FINISHED_SQL}) "
                                           "FROM tasks t WHERE t.brief_id BETWEEN ? AND ? GROUP BY t.brief_id", (lo, hi))}
    runs = {r[0]: r[1] for r in conn.execute(
        "SELECT t.brief_id, MAX(CASE r.status WHEN 'paused_for_approval' THEN 2 ELSE 1 END) FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id "
        "WHERE r.status IN ('running', 'paused_for_approval') AND t.brief_id BETWEEN ? AND ? GROUP BY t.brief_id", (lo, hi))}
    out = {}
    for b in briefs:
        t = tasks.get(b["id"])
        if b["status"] in CLOSED:
            out[b["id"]] = b["status"]
        elif t is None:
            out[b["id"]] = "waiting"
        elif b["id"] in runs:
            out[b["id"]] = "approval" if runs[b["id"]] == 2 else "in_progress"
        elif t[2] == t[1]:
            out[b["id"]] = "done"
        else:
            out[b["id"]] = "confirm" if t[3] == t[1] else "in_progress"
    return out


def progress(conn: sqlite3.Connection, brief_id: int) -> str:
    return progress_map(conn, [_get(conn, brief_id)])[brief_id]


FUNNEL_PHASES = ("waiting", "in_progress", "approval", "confirm", "done", "declined", "withdrawn")


def funnel_counts(conn: sqlite3.Connection) -> dict:
    """조직 전체 업무 요청이 지금 어느 단계에 몇 건 있나(2026-12-29, 개선 우선순위 제안 5번 — 건 하나의 흐름은
    `_briefStepperHtml`(06-briefs-tasks.js)가 보여 주지만, "지금 몇 건이 어디서 막혀 있나"를 조직 전체로 보는
    화면이 없었다). `progress_map()`과 완전히 같은 분류를 쓰되, 본문(raw_text 등)은 올리지 않고 id·status만
    읽어 요청 수만 건이어도 가볍다."""
    rows = conn.execute("SELECT id, status FROM briefs").fetchall()
    steps = progress_map(conn, rows)
    counts: dict[str, int] = dict.fromkeys(FUNNEL_PHASES, 0)
    for v in steps.values():
        counts[v] = counts.get(v, 0) + 1
    return {"counts": counts, "total": len(rows)}


def confirm(conn: sqlite3.Connection, user_id: int, brief_id: int, is_supervisor: bool) -> None:
    """결과를 확인하고 닫는다 — 할 일도 모두 완료로."""
    brief = _get(conn, brief_id)
    if brief["submitted_by"] != user_id and not is_supervisor:
        raise PermissionError("요청한 사람이나 admin·manager만 완료로 닫을 수 있습니다")
    if progress(conn, brief_id) != "confirm":
        raise ValueError("아직 모든 결과가 나오지 않았거나 이미 닫힌 업무 요청입니다")
    conn.execute("UPDATE tasks SET status = 'done' WHERE brief_id = ?", (brief_id,))
    _close(conn, user_id, brief_id, "done")


def finished(conn: sqlite3.Connection, task_id: int) -> bool:
    return conn.execute(f"SELECT 1 FROM tasks t WHERE t.id = ? AND {_FINISHED_SQL}", (task_id,)).fetchone() is not None


def request_changes(conn: sqlite3.Connection, user_id: int, task_id: int, reason: str, is_supervisor: bool) -> None:
    """나온 결과를 고쳐 달라고 한다(2026-12-11) — 맡은 쪽의 인박스에 사유가 가고, 새 결과가 나올 때까지 '진행 중'이다."""
    task = conn.execute("SELECT brief_id FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if task is None:
        raise LookupError("task_not_found")
    brief = _get(conn, task["brief_id"])
    if brief["submitted_by"] != user_id and not is_supervisor:
        raise PermissionError("요청한 사람이나 admin·manager만 고쳐 달라고 할 수 있습니다")
    if not reason.strip():
        raise ValueError("무엇을 고칠지 적어 주세요 — 맡은 쪽에 전달됩니다")
    if not finished(conn, task_id):
        raise ValueError("아직 결과가 나오지 않았거나 이미 고쳐 달라고 했습니다")
    conn.execute("UPDATE tasks SET change_request = ?, change_requested_at = datetime('now'), status = 'in_progress' WHERE id = ?",
                 (reason.strip()[:1000], task_id))
    conn.execute("UPDATE briefs SET status = 'reviewed' WHERE id = ? AND status = 'done'", (task["brief_id"],))
    audit.record(conn, user_id, "task_changes_requested", "task", task_id, after={"reason": reason.strip()[:1000]})
    conn.commit()


def open_change_request(conn: sqlite3.Connection, task_id: int) -> str | None:
    """아직 새 결과가 나오지 않은 '고쳐 주세요'의 사유."""
    row = conn.execute("SELECT change_request, change_requested_at FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return row["change_request"] if row is not None and row["change_requested_at"] and not finished(conn, task_id) else None


def work_request(conn: sqlite3.Connection, task_id: int) -> list[str]:
    """AI에게 줄 일의 내용 — 업무 요청 원문과 고쳐 달라는 점(2026-12-11). 예전엔 에이전트·팀이 역할 이름만 받고 무엇을 해 달라는
    건지 몰랐고(파이프라인만 원문을 받았다), '고쳐 주세요'의 사유도 사람의 인박스에만 갔다."""
    row = conn.execute("SELECT t.role_name, b.raw_text, (SELECT COUNT(*) FROM tasks x WHERE x.brief_id = t.brief_id) AS n FROM tasks t "
                       "JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?", (task_id,)).fetchone()
    parts = []
    text = _SUGGESTED_RE.sub("", row["raw_text"] or "").strip() if row is not None else ""
    if text:
        scope = f" — 여럿이 나눠 합니다. 당신이 맡은 일은 '{row['role_name']}'입니다" if row["n"] > 1 else ""
        parts.append(f"업무 요청 원문{scope}:\n{text}")
    return parts + predecessor_results(conn, task_id) + change_note(conn, task_id)


def change_note(conn: sqlite3.Connection, task_id: int) -> list[str]:
    """다시 할 때 반영할 것 — 요청한 사람의 '고쳐 주세요'와 결재에서 반려된 사유."""
    out = []
    reason = open_change_request(conn, task_id)
    if reason:
        out.append(f"[요청한 사람이 고쳐 달라고 한 점 — 반드시 반영하세요]\n{reason}")
    rejected = rejected_reason(conn, task_id)
    if rejected is not None:
        out.append(f"[직전 결과물이 결재에서 반려됐습니다 — 사유를 반드시 반영하세요]\n{rejected or '(사유 없음 — 내용을 다시 점검하세요)'}")
    return out


def rejected_reason(conn: sqlite3.Connection, task_id: int) -> str | None:
    """가장 최근 결과물이 반려됐으면 그 사유(없으면 빈 글), 아니면 None."""
    last = conn.execute(f"SELECT d.id, d.status FROM deliverables d WHERE d.task_id = ? AND {deliverables.FINAL_DELIVERABLE_SQL} "
                        "ORDER BY d.id DESC LIMIT 1", (task_id,)).fetchone()
    if last is None or last["status"] != "rejected":
        return None
    row = conn.execute("SELECT l.after_value FROM approvals a JOIN audit_log l ON l.action = 'approval_rejected' AND l.subject_type = 'approval' "
                       "AND l.subject_id = a.id WHERE a.subject_type = 'deliverable' AND a.subject_id = ? AND a.status = 'rejected' "
                       "ORDER BY l.id DESC LIMIT 1", (last["id"],)).fetchone()
    try:
        return str(json.loads(row["after_value"] or "{}").get("reason") or "") if row is not None else ""
    except ValueError:
        return ""


def unfinished_predecessors(conn: sqlite3.Connection, task_id: int) -> list[str]:
    """먼저 끝나야 하는데 아직 안 끝난 할 일의 이름."""
    return [r["role_name"] for r in conn.execute(
        "SELECT t.role_name FROM task_dependencies td JOIN tasks t ON t.id = td.depends_on_task_id "
        f"WHERE td.task_id = ? AND t.status != 'done' AND NOT {_FINISHED_SQL} ORDER BY t.id", (task_id,))]


def predecessor_results(conn: sqlite3.Connection, task_id: int) -> list[str]:
    """앞선 할 일의 결과 — 나눠서 한 일의 다음 사람(AI)이 이어받는다(2026-12-11). 예전엔 선행 관계가 그림으로만 보였다."""
    out = []
    for r in conn.execute("SELECT t.id, t.role_name FROM task_dependencies td JOIN tasks t ON t.id = td.depends_on_task_id "
                          "WHERE td.task_id = ? ORDER BY t.id", (task_id,)).fetchall():
        d = conn.execute("SELECT d.content FROM deliverables d WHERE d.task_id = ? AND d.status = 'approved' "
                         f"AND {deliverables.FINAL_DELIVERABLE_SQL} ORDER BY d.id DESC LIMIT 1", (r["id"],)).fetchone()
        if d is not None:
            out.append(f"[앞선 할 일 '{r['role_name']}'의 결과 — 이어서 쓰세요]\n{d['content'][:8000]}")
    return out


def redo_draft(conn: sqlite3.Connection, task_id: int) -> str:
    """고쳐 달라고 했을 때 함께 줄 직전 결과물. 채점·근거 대조에는 넣지 않는다(틀린 숫자가 '근거 있음'이 된다)."""
    if not change_note(conn, task_id):
        return ""
    row = conn.execute(f"SELECT d.content FROM deliverables d WHERE d.task_id = ? AND d.author_type = 'agent' AND {deliverables.FINAL_DELIVERABLE_SQL} "
                       "ORDER BY d.id DESC LIMIT 1", (task_id,)).fetchone()
    return f"\n\n[직전 결과물 — 처음부터 새로 쓰지 말고 이것을 고쳐 완성하세요]\n{row['content'][:12000]}" if row is not None else ""


def to_confirm(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """내가 요청했고 결과가 다 나와 확인만 남은 것."""
    briefs = conn.execute("SELECT id, raw_text, status FROM briefs WHERE submitted_by = ? AND status NOT IN ('withdrawn', 'declined', 'done') "
                          "ORDER BY id DESC LIMIT 100", (user_id,)).fetchall()
    out = []
    for b in briefs:
        if len(out) < 20 and progress(conn, b["id"]) == "confirm":
            t = conn.execute("SELECT id FROM tasks WHERE brief_id = ? ORDER BY id DESC LIMIT 1", (b["id"],)).fetchone()
            run = conn.execute("SELECT r.id FROM pipeline_runs r JOIN tasks t ON t.id = r.task_id WHERE t.brief_id = ? AND r.status = 'completed' "
                               "ORDER BY r.id DESC LIMIT 1", (b["id"],)).fetchone()
            # 결과 한 줄 미리보기(2026-12-18, UX 개선 P1-6) — 확인 카드만 보고도 무엇이 나왔는지 알게
            # 파이프라인은 "진짜 결과물" 단계(is_primary_deliverable)의 것을 먼저 — 마지막 검토 단계의 판정문이 아니라(업무 화면과 같은 규칙)
            d = conn.execute("SELECT d.content, d.content_type FROM deliverables d JOIN pipeline_run_stages rs ON rs.deliverable_id = d.id "
                             "JOIN pipeline_stages s ON s.id = rs.stage_id JOIN tasks t ON t.id = d.task_id WHERE t.brief_id = ? "
                             "AND s.is_primary_deliverable = 1 ORDER BY d.id DESC LIMIT 1", (b["id"],)).fetchone() or conn.execute(
                "SELECT d.content, d.content_type FROM deliverables d JOIN tasks t ON t.id = d.task_id WHERE t.brief_id = ? "
                "AND d.status = 'approved' ORDER BY d.id DESC LIMIT 1", (b["id"],)).fetchone()
            from hair_platform.deliverables import _preview_text

            out.append({"brief_id": b["id"], "task_id": t["id"], "run_id": run["id"] if run else None,
                        "brief_title": work_titles.short(_SUGGESTED_RE.sub("", b["raw_text"]).strip()),
                        "preview": _preview_text(d["content"], 140, d["content_type"]) if d else None})
    return out


def to_redo(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """고쳐 달라는 요청을 받은 일 — 맡은 사람, AI·팀 배정이면 맡긴 사람."""
    rows = conn.execute(
        "SELECT DISTINCT t.id, t.role_name, t.change_request FROM tasks t JOIN assignments a ON a.task_id = t.id AND a.status = 'confirmed' "
        "LEFT JOIN human_pool h ON a.resource_type = 'human' AND h.id = a.resource_id WHERE t.change_requested_at IS NOT NULL AND t.status != 'done' "
        "AND COALESCE(h.user_id, a.requested_by) = ? ORDER BY t.id DESC LIMIT 20", (user_id,)).fetchall()
    return [{"task_id": r["id"], "role_name": r["role_name"], "reason": r["change_request"]} for r in rows if not finished(conn, r["id"])]


def mark_started(conn: sqlite3.Connection, task_id: int) -> None:
    """할 일에서 실행을 시작했다 — 상태를 '진행 중'으로(커밋은 호출자). 다시 시작한 완료 업무도 다시 연다."""
    conn.execute("UPDATE tasks SET status = 'in_progress' WHERE id = ? AND status != 'in_progress'", (task_id,))
    conn.execute("UPDATE briefs SET status = 'reviewed' WHERE status IN ('submitted', 'done') "
                 "AND id = (SELECT brief_id FROM tasks WHERE id = ?)", (task_id,))
