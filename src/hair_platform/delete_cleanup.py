"""지우기 전에 정리하기 — 업무 요청·할 일 삭제를 막는 것을 보여 주고 한 번에 정리한다(2026-12-09).

삭제는 두 가지로 막힌다(`data_admin.delete_brief`·`delete_task`): **확정된 배정**과 **실행 중인 파이프라인**. 예전엔 409 문구만
보여 줘, 지우려면 사용자가 파이프라인 중단 → 배정 취소 → 할 일 삭제 → 업무 요청 삭제를 차례로 찾아 눌러야 했다(2026-12-09
서버 로그 — 업무 요청 37이 그렇게 네 번 만에 지워졌다).

- :func:`blockers` — 무엇이 막는지(409 응답의 `blockers`).
- :func:`stop_for_delete` — 확정 배정 취소, 결재·사람 작업을 기다리는 실행은 바로 중단, 실행 중인 실행은 중단 요청과 그 작업의
  대기 중인 모델 호출 취소(⏳ 작업의 "중단"과 같다). **생성 중인 모델 응답은 끝나야 멈추므로**, 실행 중이던 것은
  `stopping`으로 돌려준다 — 그 실행이 멈추기 전에는 지우지 않는다(기록 없이 모델을 계속 쓰는 실행을 남기지 않게).
"""

from __future__ import annotations

import json
import sqlite3

from hair_platform import audit


def _marks(ids: list[int]) -> str:
    return ",".join("?" * len(ids)) or "NULL"


def blockers(conn: sqlite3.Connection, task_ids: list[int]) -> dict:
    """``{"running_pipelines": [...], "confirmed_assignments": [...]}`` — 화면 확인 창에 그대로 보인다."""
    if not task_ids:
        return {"running_pipelines": [], "confirmed_assignments": []}
    m = _marks(task_ids)
    runs = [
        {"run_id": r["id"], "task_id": r["task_id"], "task": r["role_name"], "status": r["status"],
         "cancel_requested": bool(r["cancel_requested"])}
        for r in conn.execute(
            f"SELECT r.id, r.task_id, r.status, r.cancel_requested, t.role_name FROM pipeline_runs r "  # noqa: S608
            f"JOIN tasks t ON t.id = r.task_id WHERE r.task_id IN ({m}) AND r.status = 'running' ORDER BY r.id",
            task_ids,
        )
    ]
    assignments = [
        {"assignment_id": r["id"], "task_id": r["task_id"], "task": r["role_name"],
         "resource": f'{r["resource_type"]} #{r["resource_id"]}'}
        for r in conn.execute(
            f"SELECT a.id, a.task_id, a.resource_type, a.resource_id, t.role_name FROM assignments a "  # noqa: S608
            f"JOIN tasks t ON t.id = a.task_id WHERE a.task_id IN ({m}) AND a.status = 'confirmed' ORDER BY a.id",
            task_ids,
        )
    ]
    return {"running_pipelines": runs, "confirmed_assignments": assignments}


def _cancel_run_jobs(conn: sqlite3.Connection, run_id: int) -> None:
    """그 실행을 돌리는 작업의 대기 중인 모델 호출을 바로 멈춘다(⏳ 작업의 중단과 같다)."""
    from hair_platform import job_queue, llm_gate, work

    for job in conn.execute("SELECT id, kind, args FROM background_jobs WHERE status IN ('queued', 'running')"):
        if job_queue._ROW_TABLE.get(job["kind"]) != "pipeline_runs":  # noqa: SLF001 — 작업 종류 → 기록 표
            continue
        try:
            args = json.loads(job["args"] or "[]")
        except ValueError:
            continue
        if args and args[0] == run_id:
            work.cancel_job(job["id"])
    llm_gate.wake_all()


def stop_for_delete(conn: sqlite3.Connection, actor_id: int, task_ids: list[int]) -> dict:
    """지우기를 막는 것을 정리한다. ``{"cancelled_assignments", "stopped_runs", "stopping_runs"}`` —
    ``stopping_runs``가 비어 있으면 바로 지울 수 있다."""
    from hair_platform import assignments, pipeline_runtime

    if not task_ids:
        return {"cancelled_assignments": [], "stopped_runs": [], "stopping_runs": []}
    m = _marks(task_ids)
    cancelled = []
    for row in conn.execute(
        f"SELECT id FROM assignments WHERE task_id IN ({m}) AND status = 'confirmed'", task_ids  # noqa: S608
    ).fetchall():
        assignments.cancel_assignment(conn, actor_id, row["id"], reason="삭제하려고 정리")
        cancelled.append(row["id"])
    stopped, stopping = [], []
    for run in conn.execute(
        f"SELECT id, status FROM pipeline_runs WHERE task_id IN ({m}) AND status IN ('running', 'paused_for_approval')",  # noqa: S608
        task_ids,
    ).fetchall():
        try:
            after = pipeline_runtime.request_pipeline_run_cancel(conn, actor_id, run["id"])
        except ValueError:
            continue  # 그 사이 끝났다
        if after["status"] == "running":
            _cancel_run_jobs(conn, run["id"])
            stopping.append(run["id"])
        else:
            stopped.append(run["id"])
    audit.record(conn, actor_id, "delete_cleanup", "tasks", task_ids[0], None,
                 {"task_ids": task_ids, "cancelled_assignments": cancelled, "stopped_runs": stopped,
                  "stopping_runs": stopping})
    conn.commit()
    return {"cancelled_assignments": cancelled, "stopped_runs": stopped, "stopping_runs": stopping}


def task_ids_of_brief(conn: sqlite3.Connection, brief_id: int) -> list[int] | None:
    """업무 요청의 할 일 id들 — 업무 요청이 없으면 None."""
    if conn.execute("SELECT 1 FROM briefs WHERE id = ?", (brief_id,)).fetchone() is None:
        return None
    return [r["id"] for r in conn.execute("SELECT id FROM tasks WHERE brief_id = ?", (brief_id,))]


__all__ = ["blockers", "stop_for_delete", "task_ids_of_brief"]
