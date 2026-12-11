"""배정이 확정된 에이전트에게 바로 일을 시킨다(2026-12-11).

파이프라인은 배정하면 바로 도는데 에이전트는 배정만 되고 멈춰 있어, 작업 화면을 찾아가 실행 단추를 또 눌러야 했다. 맡긴 사람도 요청한
사람도 "진행 중"이라는 표시만 보고 기다렸다."""

from __future__ import annotations

import sqlite3

from hair_platform import audit, diagnostics


def start(conn: sqlite3.Connection, task_id: int, actor_id: int, agent_id: int, background_tasks=None) -> dict:
    """실행을 시작한다 — 시작하면 `{"job_id"}`, 못 하면 배정은 그대로 두고 `{"start_error"}`(화면에 그대로 보인다)."""
    from hair_platform import brief_flow, deliverable_execution, job_queue

    waiting = hold(conn, task_id, "agent", agent_id)
    if waiting:
        return {"waiting_for": waiting}
    try:
        job = deliverable_execution.start_agent_execution(conn, task_id, actor_id, allow_supervisor_override=True, agent_id=agent_id,
                                                          content_type="markdown")
    except (ValueError, LookupError, PermissionError) as exc:
        diagnostics.swallowed("agent_start.start", exc)
        reason = "이 업무에서 다른 AI 실행이 아직 돌고 있습니다" if str(exc) == "agent_already_running" else "AI 에이전트를 시작하지 못했습니다"
        audit.record(conn, actor_id, "agent_start_failed", "task", task_id, after={"agent_id": agent_id, "reason": str(exc)})
        conn.commit()
        return {"start_error": reason}
    brief_flow.mark_started(conn, task_id)
    conn.commit()
    job_queue.enqueue(conn, "deliverable.agent_execution", job["job_id"], task_id, job["agent_id"], actor_id, job["role_name"], job["prompt"],
                      None, None, "markdown", background_tasks=background_tasks)
    return {"job_id": job["job_id"]}


def hold(conn: sqlite3.Connection, task_id: int, resource_type: str, resource_id: int) -> list[str]:
    """앞선 할 일이 안 끝났으면 시작을 미뤄 두고(`start_ready`가 나중에 시작) 그 이름들을 돌려준다(2026-12-11)."""
    from hair_platform import brief_flow

    waiting = brief_flow.unfinished_predecessors(conn, task_id)
    conn.execute("UPDATE assignments SET start_on_confirm = ? WHERE task_id = ? AND resource_type = ? AND resource_id = ? AND status = 'confirmed'",
                 (int(bool(waiting)), task_id, resource_type, resource_id))
    conn.commit()
    return waiting


def start_ready(conn: sqlite3.Connection, background_tasks=None) -> int:
    """미뤄 둔 것 가운데 앞선 할 일이 다 끝난 것을 시작한다 — 결재를 승인한 직후와 자동화 루프가 부른다. 시작한 건수."""
    from hair_platform import brief_flow, job_queue, pipeline_runtime

    n = 0
    for a in conn.execute("SELECT a.id, a.task_id, a.resource_type, a.resource_id, a.requested_by FROM assignments a JOIN tasks t ON t.id = a.task_id "
                          "WHERE a.status = 'confirmed' AND a.start_on_confirm = 1 AND a.resource_type IN ('agent', 'pipeline') "
                          "AND t.status != 'done'").fetchall():
        if brief_flow.unfinished_predecessors(conn, a["task_id"]):
            continue
        if conn.execute("SELECT 1 FROM agent_execution_jobs WHERE task_id = ? AND status = 'running' UNION SELECT 1 FROM pipeline_runs "
                        "WHERE task_id = ? AND status IN ('running', 'paused_for_approval')", (a["task_id"], a["task_id"])).fetchone():
            continue  # 같은 할 일의 다른 실행이 끝난 다음에
        if not conn.execute("UPDATE assignments SET start_on_confirm = 0 WHERE id = ? AND start_on_confirm = 1", (a["id"],)).rowcount:
            continue  # 다른 곳에서 먼저 시작했다
        conn.commit()
        if a["resource_type"] == "agent":
            n += "job_id" in start(conn, a["task_id"], a["requested_by"], a["resource_id"], background_tasks)
        elif not pipeline_runtime.already_run(conn, a["resource_id"], a["task_id"]):
            try:
                run_id = pipeline_runtime.start_pipeline_run(conn, a["requested_by"], a["resource_id"], a["task_id"])
            except (LookupError, ValueError) as exc:
                diagnostics.swallowed("agent_start.start_ready", exc)
                continue
            job_queue.enqueue(conn, "pipeline.stage", run_id, a["requested_by"], background_tasks=background_tasks)
            n += 1
    return n


def uses_cloud(conn: sqlite3.Connection, agent_id: int) -> bool:
    """이 에이전트가 바깥(유료) 모델을 쓰나 — 모르면 그렇다고 본다."""
    from hair_platform import data_policy, llm

    row = conn.execute("SELECT llm_provider, llm_model FROM agent_pool WHERE id = ?", (agent_id,)).fetchone()
    try:
        provider, _ = llm.resolve_provider_and_model(row["llm_provider"] if row else None, row["llm_model"] if row else None, conn=conn)
    except Exception as exc:  # noqa: BLE001 — 모델을 정하지 못해도 후보는 보여 준다
        diagnostics.swallowed("agent_start.uses_cloud", exc)
        return True
    return data_policy.is_cloud(provider)
