"""법적 증거 패키지(2.7, 2026-12-15, 백서 Ch04 "법적 함정") — 분쟁·소송 대응에 필요한 기록을 사람이 여기저기
돌아다니며 모으지 않게, 사건(에이전트)·기간 단위로 한 번에 묶어 내보낸다. 새 테이블을 만들지 않고 이미 있는
audit_log·agent_evaluations·approvals를 그대로 조합하는 조회 전용 기능이다.

`agent_id`(필수 — "이 에이전트가 이 기간에 한 일")와 선택적 기간(`since`/`until`)으로 범위를 정한다. `approvals`
테이블엔 시각 컬럼이 없어(요청·승인자·상태만) 승인 기록은 기간으로 거르지 않고 관련 결과물 전체를 담는다 —
출력에 그 사실을 명시한다."""

from __future__ import annotations

import sqlite3
from datetime import date

MAX_ROWS = 5000  # 한 번에 담는 표별 최대 행(사고 조사용이라 전체 history를 무제한 담지 않는다)


def build_package(conn: sqlite3.Connection, agent_id: int, since: str | None = None, until: str | None = None) -> dict:
    agent = conn.execute("SELECT id, COALESCE(name, role_name) AS name, code, status FROM agent_pool WHERE id = ?",
                         (agent_id,)).fetchone()
    if agent is None:
        raise LookupError("agent_not_found")
    for value in (since, until):
        if value:
            try:
                date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError("date_must_be_yyyy_mm_dd") from exc

    period = " AND created_at >= ?" if since else ""
    params_audit: list = [agent_id]
    if since:
        params_audit.append(since)
    if until:
        period += " AND created_at < date(?, '+1 day')"
        params_audit.append(until)
    audit_rows = [dict(r) for r in conn.execute(
        f"SELECT * FROM audit_log WHERE subject_type = 'agent_pool' AND subject_id = ?{period} "  # noqa: S608 — 고정 조건만
        "ORDER BY id LIMIT ?", [*params_audit, MAX_ROWS])]

    deliverable_ids = [r[0] for r in conn.execute(
        "SELECT id FROM deliverables WHERE author_type = 'agent' AND author_id = ?", (agent_id,))]

    evaluations: list[dict] = []
    if deliverable_ids:
        marks = ",".join("?" * len(deliverable_ids))
        period_eval = " AND evaluated_at >= ?" if since else ""
        params_eval = list(deliverable_ids)
        if since:
            params_eval.append(since)
        if until:
            period_eval += " AND evaluated_at < date(?, '+1 day')"
            params_eval.append(until)
        evaluations = [dict(r) for r in conn.execute(
            f"SELECT * FROM agent_evaluations WHERE deliverable_id IN ({marks}){period_eval} "  # noqa: S608
            "ORDER BY id LIMIT ?", [*params_eval, MAX_ROWS])]

    approvals: list[dict] = []
    if deliverable_ids:
        marks = ",".join("?" * len(deliverable_ids))
        stage_ids = [r[0] for r in conn.execute(
            f"SELECT id FROM pipeline_run_stages WHERE deliverable_id IN ({marks})", deliverable_ids)]  # noqa: S608
        conds = [f"(subject_type = 'deliverable' AND subject_id IN ({marks}))"]  # noqa: S608
        params_appr = list(deliverable_ids)
        if stage_ids:
            smarks = ",".join("?" * len(stage_ids))
            conds.append(f"(subject_type = 'pipeline_run_stage' AND subject_id IN ({smarks}))")  # noqa: S608
            params_appr += stage_ids
        approvals = [dict(r) for r in conn.execute(
            f"SELECT * FROM approvals WHERE {' OR '.join(conds)} ORDER BY id LIMIT ?",  # noqa: S608
            [*params_appr, MAX_ROWS])]

    return {
        "agent": dict(agent),
        "period": {"since": since, "until": until},
        "audit_log": audit_rows,
        "agent_evaluations": evaluations,
        "approvals": approvals,
        "approvals_note": "승인 기록(approvals)엔 시각 컬럼이 없어 기간으로 거르지 않고 이 에이전트의 결과물에 걸린 결재 전체를 담았습니다",
        "truncated": {"audit_log": len(audit_rows) >= MAX_ROWS, "agent_evaluations": len(evaluations) >= MAX_ROWS,
                     "approvals": len(approvals) >= MAX_ROWS},
        "generated_at": conn.execute("SELECT datetime('now')").fetchone()[0],
    }
