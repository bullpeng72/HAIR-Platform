"""결과가 실제로 쓸 만했나·잰 시간으로 본 가치(2026-11-30, AI Native 재분석 Phase C — 3번·4번).

3번 — 프로세스 성과는 빠르기·한 번에 완료·결재만 쟀다. 결재자는 내보내기 전에 품질을 보지만, **맡긴 사람이 그 결과를 실제로 썼는지**는
어디에도 없었다(평점·피드백 없음).
- 끝난 실행마다 맡긴 사람(실행을 시작한 사람·업무를 요청한 사람)이 한 번 누른다: **그대로 씀**(`as_is`) · **고쳐 씀**(`edited`) ·
  **못 씀**(`unused`) + 이유(선택). 다시 누르면 바꾼다. 업무 화면 실행 카드와 인박스 "실행 완료" 카드에서.
- 프로세스 성과에 **쓸 만한 결과 비율**(그대로+고쳐 씀 / 답한 실행)·그대로 쓴 비율, 자세히 화면에 고쳐 씀·못 씀 이유 — 이유 하나를
  골라 단계의 **배운 점 후보**로 만들 수 있다(책임자가 적용하면 다음 실행부터 지시문에). 주간 요약·비교 실행 양쪽에도 같은 비율.

4번 — "AI가 맡은 작업량"은 책임자가 짐작해 넣은 기준 시간 하나 × 완료 건수였다. 기록된 작업 시간(`task_time_entries`)은 쓰지 않았다.
- **이 프로세스 실행의 기록된 작업 시간**(그 업무에 사람이 적은 시간 — 실행당 평균).
- **기준 시간 제안**: 파이프라인 없이 처리된 업무 요청 중 이 프로세스로 들어온 요청과 글이 비슷한 것(글자 겹침 0.3 이상 — 자동화 후보와
  같은 기준)의 기록된 작업 시간 중앙값. 3건 이상일 때만 제안하고, 적용하면 기준 시간의 출처가 **기록 기반**(`baseline_source =
  measured`)으로 남는다(직접 넣으면 `manual`). 화면은 가치를 "추정(직접 입력)"·"기록 기반(비슷한 요청 N건)"으로 구분해 보여 준다.
"""

from __future__ import annotations

import json
import sqlite3
import statistics

VERDICTS = {"as_is": "그대로 씀", "edited": "고쳐 씀", "unused": "못 씀"}
MIN_SUGGEST = 3
SIMILAR = 0.3
MAX_REASON = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS run_feedback (
    pipeline_run_id INTEGER NOT NULL REFERENCES pipeline_runs(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    verdict TEXT NOT NULL CHECK (verdict IN ('as_is', 'edited', 'unused')),
    reason TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (pipeline_run_id, user_id)
);

-- 아낀 시간 재배치 목적지(2.9, 2026-12-15, 백서 Ch13) — "그 시간에 무엇을 했나" 선택 입력. `run_feedback`과
-- 키는 같지만(맡긴 사람, 그 실행) 질문의 성격이 달라(쓸 만했나 vs 아낀 시간을 어디 썼나) 별도 테이블로 둔다 —
-- `run_feedback.verdict`의 NOT NULL CHECK 제약에 매이지 않고 독립적으로 적을 수 있어야 한다.
CREATE TABLE IF NOT EXISTS time_reallocation (
    pipeline_run_id INTEGER NOT NULL REFERENCES pipeline_runs(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    note TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (pipeline_run_id, user_id)
);
"""


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(pipeline_templates)")}
    if "baseline_source" not in cols:
        conn.execute("ALTER TABLE pipeline_templates ADD COLUMN baseline_source TEXT")


# ------------------------------------------------------------------ 3번 — 쓸 만했나


def raters(conn: sqlite3.Connection, run_id: int) -> tuple[int | None, int | None, str | None]:
    """(실행을 시작한 사람, 업무를 요청한 사람, 실행 상태)."""
    r = conn.execute("SELECT r.actor_id, b.submitted_by, r.status FROM pipeline_runs r LEFT JOIN tasks k ON k.id = r.task_id "
                     "LEFT JOIN briefs b ON b.id = k.brief_id WHERE r.id = ?", (run_id,)).fetchone()
    return (r[0], r[1], r[2]) if r else (None, None, None)


def set_feedback(conn: sqlite3.Connection, user_id: int, run_id: int, verdict: str, reason: str | None) -> dict:
    from hair_platform import audit

    actor, requester, status = raters(conn, run_id)
    if status is None:
        raise LookupError("run_not_found")
    if user_id not in (actor, requester):
        raise PermissionError("not_requester")
    if status != "completed":
        raise ValueError("run_not_completed")
    if verdict not in VERDICTS:
        raise ValueError("invalid_verdict")
    reason = (reason or "").strip()[:MAX_REASON] or None
    conn.execute("INSERT INTO run_feedback (pipeline_run_id, user_id, verdict, reason) VALUES (?, ?, ?, ?) "
                 "ON CONFLICT(pipeline_run_id, user_id) DO UPDATE SET verdict = excluded.verdict, reason = excluded.reason, "
                 "updated_at = datetime('now')", (run_id, user_id, verdict, reason))
    audit.record(conn, user_id, "run_feedback_set", "pipeline_run", run_id, after={"verdict": verdict, "has_reason": bool(reason)})
    conn.commit()
    return {"run_id": run_id, "verdict": verdict, "reason": reason}


MAX_REALLOC_NOTE = 300


def set_time_reallocation(conn: sqlite3.Connection, user_id: int, run_id: int, note: str) -> dict:
    """아낀 시간에 무엇을 했는지(2.9, 2026-12-15) — 선택 입력, 강제하지 않음. 빈 글이면 지운다."""
    from hair_platform import audit

    actor, requester, status = raters(conn, run_id)
    if status is None:
        raise LookupError("run_not_found")
    if user_id not in (actor, requester):
        raise PermissionError("not_requester")
    note = (note or "").strip()[:MAX_REALLOC_NOTE]
    if not note:
        conn.execute("DELETE FROM time_reallocation WHERE pipeline_run_id = ? AND user_id = ?", (run_id, user_id))
    else:
        conn.execute("INSERT INTO time_reallocation (pipeline_run_id, user_id, note) VALUES (?, ?, ?) "
                     "ON CONFLICT(pipeline_run_id, user_id) DO UPDATE SET note = excluded.note, updated_at = datetime('now')",
                     (run_id, user_id, note))
    audit.record(conn, user_id, "run_time_reallocation_set", "pipeline_run", run_id, after={"has_note": bool(note)})
    conn.commit()
    return {"run_id": run_id, "note": note or None}


def time_reallocation_for_run(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute(
            "SELECT user_id, note, updated_at FROM time_reallocation WHERE pipeline_run_id = ?", (run_id,))]
    except sqlite3.OperationalError:
        return []


PENDING_DAYS = 7
PENDING_MAX = 5


def pending_item(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    """인박스 — 최근 7일에 끝난 내 실행(시작·요청) 중 아직 답하지 않은 것(5건까지). 끝난 지 24시간 안의 것은 "실행 완료" 카드에 이미 있다."""
    try:
        rows = conn.execute(
            "SELECT DISTINCT r.id AS run_id, t.name AS template_name, k.role_name, r.finished_at FROM pipeline_runs r "
            "JOIN pipeline_templates t ON t.id = r.pipeline_template_id JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
            "WHERE r.status = 'completed' AND (r.actor_id = ? OR b.submitted_by = ?) AND r.finished_at >= datetime('now', ?) "
            "AND r.finished_at < datetime('now', '-1 day') "
            "AND NOT EXISTS (SELECT 1 FROM run_feedback f WHERE f.pipeline_run_id = r.id AND f.user_id = ?) "
            "ORDER BY r.finished_at DESC LIMIT ?", (user_id, user_id, f"-{PENDING_DAYS} days", user_id, PENDING_MAX)).fetchall()
    except sqlite3.OperationalError:
        return []
    return [{"type": "feedback_pending", "runs": [dict(r) for r in rows]}] if rows else []


def feedback_for_run(conn: sqlite3.Connection, run_id: int) -> list[dict]:
    try:
        return [dict(r) for r in conn.execute("SELECT user_id, verdict, reason, updated_at FROM run_feedback WHERE pipeline_run_id = ?",
                                              (run_id,))]
    except sqlite3.OperationalError:
        return []


def summarize(conn: sqlite3.Connection, run_ids: list[int]) -> dict:
    """실행마다 한 표(맡긴 사람이 둘이면 더 나쁜 쪽) — 답한 실행·그대로·고쳐·못 씀·쓸 만한 비율."""
    out = {"rated": 0, "as_is": 0, "edited": 0, "unused": 0, "usable_rate": None, "as_is_rate": None}
    if not run_ids:
        return out
    rank = {"unused": 0, "edited": 1, "as_is": 2}
    marks = ",".join("?" * len(run_ids))
    try:
        rows = conn.execute(f"SELECT pipeline_run_id, verdict FROM run_feedback WHERE pipeline_run_id IN ({marks})", run_ids).fetchall()  # noqa: S608
    except sqlite3.OperationalError:
        return out
    per_run: dict[int, str] = {}
    for rid, v in rows:
        if rid not in per_run or rank[v] < rank[per_run[rid]]:
            per_run[rid] = v
    for v in per_run.values():
        out[v] += 1
    out["rated"] = len(per_run)
    if out["rated"]:
        out["usable_rate"] = round((out["as_is"] + out["edited"]) / out["rated"], 3)
        out["as_is_rate"] = round(out["as_is"] / out["rated"], 3)
    return out


def _template_run_ids(conn: sqlite3.Connection, template_id: int, days: int | None) -> list[int]:
    q = "SELECT id FROM pipeline_runs WHERE pipeline_template_id = ? AND status = 'completed'"
    params: list = [template_id]
    if days:
        q += " AND finished_at >= datetime('now', ?)"
        params.append(f"-{int(days)} days")
    return [r[0] for r in conn.execute(q, params)]


def usable_by_template(conn: sqlite3.Connection, days: int | None) -> dict[int, dict]:
    out = {}
    for (tid,) in conn.execute("SELECT id FROM pipeline_templates"):
        out[tid] = summarize(conn, _template_run_ids(conn, tid, days))
    return out


def template_feedback(conn: sqlite3.Connection, template_id: int, days: int | None) -> dict:
    ids = _template_run_ids(conn, template_id, days)
    s = summarize(conn, ids)
    reasons = []
    if ids:
        marks = ",".join("?" * len(ids))
        reasons = [dict(r) for r in conn.execute(
            f"SELECT f.pipeline_run_id AS run_id, f.verdict, f.reason, f.updated_at FROM run_feedback f WHERE f.pipeline_run_id IN ({marks}) "  # noqa: S608
            "AND f.verdict != 'as_is' AND f.reason IS NOT NULL ORDER BY f.updated_at DESC LIMIT 10", ids)]
    return {**s, "completed": len(ids), "reasons": reasons}


def reason_to_lesson(conn: sqlite3.Connection, actor_id: int, template_id: int, run_id: int, stage_id: int) -> int:
    """고쳐 씀·못 씀 이유 하나를 그 단계의 배운 점 후보로 — 책임자가 "개선 제안"에서 적용해야 지시문에 들어간다."""
    from hair_platform import audit

    stage = conn.execute("SELECT id FROM pipeline_stages WHERE id = ? AND pipeline_template_id = ?", (stage_id, template_id)).fetchone()
    if stage is None:
        raise LookupError("stage_not_found")
    fb = conn.execute("SELECT reason FROM run_feedback f JOIN pipeline_runs r ON r.id = f.pipeline_run_id WHERE f.pipeline_run_id = ? "
                      "AND r.pipeline_template_id = ? AND f.reason IS NOT NULL AND f.verdict != 'as_is' ORDER BY f.updated_at DESC LIMIT 1",
                      (run_id, template_id)).fetchone()
    if fb is None:
        raise LookupError("feedback_not_found")
    lid = conn.execute("INSERT INTO stage_lessons (stage_id, text, source, evidence, status) VALUES (?, ?, 'manual', ?, 'candidate')",
                       (stage_id, f"맡긴 사람이 결과를 그대로 쓰지 못한 이유: {fb[0]}", f"run_feedback:{run_id}")).lastrowid
    audit.record(conn, actor_id, "run_feedback_to_lesson", "pipeline_template", template_id, after={"run_id": run_id, "lesson_id": lid})
    conn.commit()
    return int(lid or 0)


# ------------------------------------------------------------------ 4번 — 잰 시간


def logged_hours(conn: sqlite3.Connection, template_id: int, days: int | None) -> dict:
    """이 프로세스로 끝난 실행의 업무에 사람이 적은 작업 시간 — 실행당 평균(기록이 있는 실행만)."""
    ids = _template_run_ids(conn, template_id, days)
    if not ids:
        return {"runs_with_entries": 0, "mean_hours": None, "total_hours": 0.0}
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT r.id, SUM(e.hours) FROM pipeline_runs r JOIN task_time_entries e ON e.task_id = r.task_id "  # noqa: S608
                        f"WHERE r.id IN ({marks}) GROUP BY r.id", ids).fetchall()
    hours = [float(h or 0) for _, h in rows if h]
    return {"runs_with_entries": len(hours), "mean_hours": round(sum(hours) / len(hours), 2) if hours else None,
            "total_hours": round(sum(hours), 1)}


def baseline_suggestion(conn: sqlite3.Connection, template_id: int) -> dict:
    """파이프라인 없이 처리된 비슷한 요청의 기록된 작업 시간 중앙값(분) — 3건 이상일 때만."""
    from hair_platform import automation_candidates as ac

    mine = [ac._bigrams(ac._normalize(r[0] or "")) for r in conn.execute(
        "SELECT b.raw_text FROM pipeline_runs r JOIN tasks k ON k.id = r.task_id JOIN briefs b ON b.id = k.brief_id "
        "WHERE r.pipeline_template_id = ? ORDER BY r.id DESC LIMIT 50", (template_id,))]
    mine = [g for g in mine if len(g) >= 6]
    if not mine:
        return {"minutes": None, "similar": 0, "reason": "이 프로세스로 들어온 요청이 아직 없습니다"}
    hours = []
    for text, h in conn.execute(
            "SELECT b.raw_text, SUM(e.hours) FROM briefs b JOIN tasks k ON k.brief_id = b.id JOIN task_time_entries e ON e.task_id = k.id "
            "WHERE NOT EXISTS (SELECT 1 FROM tasks t2 JOIN pipeline_runs r2 ON r2.task_id = t2.id WHERE t2.brief_id = b.id) "
            "GROUP BY b.id HAVING SUM(e.hours) > 0"):
        g = ac._bigrams(ac._normalize(text or ""))
        if len(g) >= 6 and max(ac._jaccard(g, m) for m in mine) >= SIMILAR:
            hours.append(float(h))
    if len(hours) < MIN_SUGGEST:
        return {"minutes": None, "similar": len(hours),
                "reason": f"비슷한 요청 중 작업 시간이 기록된 것이 {len(hours)}건 — {MIN_SUGGEST}건 이상이면 제안합니다"}
    return {"minutes": max(1, round(statistics.median(hours) * 60)), "similar": len(hours), "reason": None}


def apply_suggestion(conn: sqlite3.Connection, actor_id: int, template_id: int) -> dict:
    from hair_platform import process_metrics

    s = baseline_suggestion(conn, template_id)
    if not s["minutes"]:
        raise ValueError("no_suggestion")
    out = process_metrics.set_baseline(conn, actor_id, template_id, s["minutes"], source="measured")
    return {**out, "similar": s["similar"]}


# ------------------------------------------------------------------ 결정 기록 단일 뷰(1.2, 2026-12-15)
# 백서 Ch07 — "위임된 목표·수행한 행동·근거·예외 플래그·책임 소유자·에스컬레이션 결과" 6필드를 하루 만에 한 줄로
# 기록. 지금까지 이 6가지는 briefs·deliverables·agent_evaluations·approvals·audit_log에 흩어져 있어 사고
# 조사 때마다 수동으로 조인해야 했다 — 새 테이블 없이 기존 데이터를 한 번에 모아 보여주는 조회 전용 함수.


def decision_record(conn: sqlite3.Connection, deliverable_id: int) -> dict:
    """결과물 하나를 6필드로 재구성한다. admin·결재자·사고 조사 화면에서 "결정 기록 보기"가 이걸 부른다."""
    from hair_platform import agent_evaluation

    row = conn.execute(
        "SELECT d.id, d.author_type, d.author_id, d.content_type, d.status AS deliverable_status, d.created_at, "
        "t.id AS task_id, t.role_name, b.id AS brief_id, b.raw_text, b.submitted_by "
        "FROM deliverables d JOIN tasks t ON t.id = d.task_id JOIN briefs b ON b.id = t.brief_id WHERE d.id = ?",
        (deliverable_id,)).fetchone()
    if row is None:
        raise LookupError("deliverable_not_found")

    owner_user_id = None
    if row["author_type"] == "agent":
        owner_user_id = conn.execute("SELECT owner_user_id FROM agent_pool WHERE id = ?", (row["author_id"],)).fetchone()
        owner_user_id = owner_user_id[0] if owner_user_id else None
    else:
        owner_user_id = row["author_id"]

    # 파이프라인 단계 산출물은 결재가 'deliverable'이 아니라 'pipeline_run_stage'(그 단계 id)에 걸린다
    # (`pipeline_run_stages.deliverable_id`로 역추적 — `approval_assist.py`의 같은 패턴).
    stage_ids = [r[0] for r in conn.execute("SELECT id FROM pipeline_run_stages WHERE deliverable_id = ?", (deliverable_id,))]
    conds = ["(subject_type = 'deliverable' AND subject_id = ?)"]
    params: list = [deliverable_id]
    if stage_ids:
        conds.append(f"(subject_type = 'pipeline_run_stage' AND subject_id IN ({','.join('?' * len(stage_ids))}))")  # noqa: S608
        params += stage_ids
    approvals = [dict(a) for a in conn.execute(
        f"SELECT id, step, approver_id, status, approved_by, escalation_count FROM approvals WHERE {' OR '.join(conds)} "  # noqa: S608
        "ORDER BY step", params)]
    exceptions = []
    if approvals:
        marks = ",".join("?" * len(approvals))
        exceptions = [dict(e) for e in conn.execute(
            f"SELECT id, action, actor_id, created_at FROM audit_log WHERE subject_type = 'approval' "  # noqa: S608
            f"AND subject_id IN ({marks}) AND action = 'approval_self_decided_sole_approver' ORDER BY created_at",
            [a["id"] for a in approvals])]

    uids = {row["submitted_by"], owner_user_id, *(a["approver_id"] for a in approvals), *(a["approved_by"] for a in approvals),
            *(e["actor_id"] for e in exceptions)}
    uids.discard(None)
    names = {r[0]: r[1] for r in conn.execute(f"SELECT id, username FROM users WHERE id IN ({','.join('?' * len(uids))})",  # noqa: S608
                                              list(uids))} if uids else {}
    for a in approvals:
        a["approver_name"], a["approved_by_name"] = names.get(a["approver_id"]), names.get(a["approved_by"])
    for e in exceptions:
        e["actor_name"] = names.get(e["actor_id"])

    return {
        "deliverable_id": row["id"],
        "delegated_goal": {"brief_id": row["brief_id"], "raw_text": row["raw_text"], "role_name": row["role_name"],
                           "requested_by": row["submitted_by"], "requested_by_name": names.get(row["submitted_by"])},
        "action_taken": {"author_type": row["author_type"], "author_id": row["author_id"], "content_type": row["content_type"],
                         "status": row["deliverable_status"], "created_at": row["created_at"]},
        "evidence": agent_evaluation.latest_evaluation(conn, deliverable_id) if row["author_type"] == "agent" else None,
        "accountable_owner": owner_user_id,
        "accountable_owner_name": names.get(owner_user_id),
        "escalation_outcome": approvals,
        "exception_flag": bool(exceptions),
        "exception_detail": exceptions,
        "alternatives_considered": alternatives_considered(conn, deliverable_id),  # EVD-01(2026-12-17)
        "call_chain": call_chain(conn, row["task_id"], row["author_id"], row["created_at"])
        if row["author_type"] == "agent" else [],  # SEC-06(2026-12-17)
    }


def alternatives_considered(conn: sqlite3.Connection, deliverable_id: int) -> dict:
    """검토한 다른 안(2026-12-17, 운영 표준 EVD-01) — 이 결과물 앞의 판들(고쳐 쓰기 전)과 결재에서 반려·수정을 요청한 사유를
    모은다. 남은 게 없으면 "기록 없음"을 분명히 적는다(없는 것을 지어내지 않는다)."""
    chain, seen, cur = [], set(), deliverable_id
    while cur and cur not in seen and len(chain) < 20:
        seen.add(cur)
        r = conn.execute("SELECT id, revises_id, status, created_at FROM deliverables WHERE id = ?", (cur,)).fetchone()
        if r is None:
            break
        chain.append(dict(r))
        cur = r["revises_id"]
    items = []
    for d in chain:
        for a in conn.execute(
                "SELECT al.action, al.after_value, al.created_at FROM audit_log al JOIN approvals ap ON ap.id = al.subject_id "
                "WHERE al.subject_type = 'approval' AND al.action IN ('approval_rejected', 'approval_approved') "
                "AND ap.subject_type = 'deliverable' AND ap.subject_id = ? ORDER BY al.id", (d["id"],)):
            reason = (json.loads(a["after_value"] or "{}").get("reason") or "").strip()
            if reason:
                items.append({"deliverable_id": d["id"], "kind": "반려 사유" if a["action"] == "approval_rejected" else "승인 메모",
                              "text": reason[:500], "at": a["created_at"]})
    earlier = [d for d in chain[1:]]
    items += [{"deliverable_id": d["id"], "kind": "이전 판", "text": f"결과물 #{d['id']}({d['status']})", "at": d["created_at"]}
              for d in earlier]
    return {"items": items, "note": None if items else "기록 없음 — 검토한 다른 안이나 반려·수정 사유가 남지 않았습니다"}


def call_chain(conn: sqlite3.Connection, task_id: int, agent_id: int, created_at: str) -> list[dict]:
    """호출 사슬(2026-12-17, SEC-06) — 이 결과물을 낸 팀 실행에서 누가 어떤 순서로 일·글을 넘겼나. 팀 실행이 아니면 []."""
    try:
        r = conn.execute("SELECT id, agent_ids, process, manager_agent_id FROM crew_runs WHERE task_id = ? AND created_at <= ? "
                         "ORDER BY id DESC LIMIT 1", (task_id, created_at)).fetchone()
    except sqlite3.OperationalError:
        return []
    if r is None:
        return []
    ids = json.loads(r["agent_ids"] or "[]")
    if agent_id not in ids and agent_id != r["manager_agent_id"]:
        return []
    names = {x[0]: x[1] for x in conn.execute(
        f"SELECT id, COALESCE(name, role_name) FROM agent_pool WHERE id IN ({','.join('?' * len(ids)) or 'NULL'})", ids)}  # noqa: S608
    if r["process"] == "hierarchical":
        lead = r["manager_agent_id"] or (ids[0] if ids else None)
        order = [lead] + [a for a in ids if a != lead]
        return [{"crew_run_id": r["id"], "order": i + 1, "agent_id": a, "name": names.get(a),
                 "delegated_by": [] if a == lead else [lead]} for i, a in enumerate(order)]
    return [{"crew_run_id": r["id"], "order": i + 1, "agent_id": a, "name": names.get(a), "delegated_by": ids[:i]}
            for i, a in enumerate(ids)]


def agent_decisions(conn: sqlite3.Connection, agent_id: int, limit: int = 50) -> list[dict]:
    """에이전트에 대한 결정(2026-12-17, EVD-01) — 등급 변경·정지·해제·수습 종료·퇴역·재인증을 결정 기록으로 조회한다.
    누가·언제·무엇을·왜(사유가 있으면)."""
    actions = ("agent_autonomy_changed", "agent_halted", "agent_resumed", "agent_deprecated", "agent_reactivated", "agent_onboarded",
               "agent_probation_ended", "agent_probation_error_reviewed", "agent_requalified_passed", "agent_requalified_failed", "agent_security_downgraded",
               "agent_owner_lost_demoted", "agent_self_signed_sole_admin", "agent_level_pending_second_signer",
               "agent_level_pending_self_recheck", "agent_halt_reason_added")
    rows = conn.execute(
        f"SELECT al.id, al.action, al.actor_id, u.username, al.before_value, al.after_value, al.created_at FROM audit_log al "  # noqa: S608
        f"LEFT JOIN users u ON u.id = al.actor_id WHERE al.subject_type = 'agent_pool' AND al.subject_id = ? "
        f"AND al.action IN ({','.join('?' * len(actions))}) ORDER BY al.id DESC LIMIT ?", (agent_id, *actions, limit)).fetchall()
    return [{"id": r["id"], "action": r["action"], "actor_name": r["username"], "at": r["created_at"],
             "before": json.loads(r["before_value"] or "null"), "after": json.loads(r["after_value"] or "null")} for r in rows]


def sole_approver_exceptions(conn: sqlite3.Connection, days: int = 90) -> list[dict]:
    """자기요청승인금지 예외(유일승인자, `approvals.sole_approver`)의 최근 목록 — 결정 기록 단일 뷰의 건별
    `exception_detail`과 같은 데이터를 기간 전체로 모아 분기 리뷰(3.4, 5.3, 2026-12-16)에서 한 번에 훑도록 한다.
    이해상충 방지 장치의 예외라 개별 사고 조사 때만 보지 않고 분기마다 반드시 검토해야 한다."""
    rows = conn.execute(
        "SELECT al.id, al.actor_id, al.subject_id AS approval_id, al.created_at, u.username, "
        "a.subject_type, a.subject_id FROM audit_log al LEFT JOIN users u ON u.id = al.actor_id "
        "LEFT JOIN approvals a ON a.id = al.subject_id "
        "WHERE al.action = 'approval_self_decided_sole_approver' AND al.subject_type = 'approval' "
        "AND al.created_at >= datetime('now', ?) ORDER BY al.created_at DESC",
        (f"-{days} days",)).fetchall()
    return [{"approval_id": r["approval_id"], "actor_id": r["actor_id"], "actor_name": r["username"],
             "subject_type": r["subject_type"], "subject_id": r["subject_id"], "at": r["created_at"]} for r in rows]
