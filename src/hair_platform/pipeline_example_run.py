"""예시 업무를 돌리는 별도 프로세스(2026-12-10, `pipeline_examples`가 DB 사본으로 실행한다).

    python -m hair_platform.pipeline_example_run <spec.json>

운영 DB는 열지 않는다. 사람 승인은 자동으로 넘기고(검토를 통과하지 못해 사람에게 올라온 것은 넘기지 않고 멈춘다), 외부로 쓰는 도구는
막는다. 예시 하나가 끝날 때마다 결과를 한 줄(JSON)씩 적는다."""

from __future__ import annotations

import json
import sqlite3
import sys
import time

MAX_APPROVALS = 30


def _why(gate_scores: str | None) -> str:
    """이 단계가 통과하지 못한 까닭 — 미달 점검과 검토 지적."""
    from hair_platform import pipeline_runtime as pr
    from hair_platform import review_findings

    try:
        scores = json.loads(gate_scores or "{}")
    except ValueError:
        return ""
    parts = [pr._gate_failure_summary(scores)]
    missing = (scores.get("requirements_traceability") or {}).get("missing") or []
    if missing:
        parts.append("빠진 요구사항: " + " / ".join(str(m) for m in missing[:3]))
    left = review_findings.open_items((scores.get("review_findings") or {}).get("items") or [])
    if left:
        parts.append("검토 지적: " + " / ".join(f"[{i['severity']}] {i['problem']}" for i in left[:4]))
    return " | ".join(p for p in parts if p)[:800]


def run_one(conn: sqlite3.Connection, actor_id: int, template_id: int, request: str) -> dict:
    """예시 하나를 끝까지 돌린 결과 → {finished, stopped_at, reworks, problems, minutes, stages, output}."""
    from hair_platform import deliverables, doc_checks, execution_graph, tool_audit
    from hair_platform import pipeline_runtime as pr

    started = time.monotonic()
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, status) VALUES (?, ?, 'reviewed')", (actor_id, request)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, '예시 업무')", (brief,)).lastrowid
    assert task is not None
    conn.commit()
    run_id = pr.start_pipeline_run(conn, actor_id, template_id, task, trial=True)
    stopped_at = error = None
    try:
        with tool_audit.test_mode():
            execution_graph.continue_pipeline_graph_job(conn, run_id, actor_id)
            for _ in range(MAX_APPROVALS):
                run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
                if run["status"] != "paused_for_approval":
                    break
                stage = conn.execute("SELECT * FROM pipeline_stages WHERE pipeline_template_id = ? AND seq_order = ?",
                                     (template_id, run["current_stage_seq"])).fetchone()
                last = conn.execute("SELECT status FROM pipeline_run_stages WHERE pipeline_run_id = ? AND stage_id = ? ORDER BY id DESC LIMIT 1",
                                    (run_id, stage["id"])).fetchone()
                if stage["mode"] == "human" or last is None or last["status"] == "escalated":
                    stopped_at = stage["name"]
                    break
                execution_graph.resume_pipeline_graph_from_approval(conn, run_id, {"decision": "approve", "reason": None})
    except Exception as exc:  # noqa: BLE001 — 이 예시의 실패로 적고 다음 예시로
        error = f"{type(exc).__name__}: {str(exc)[:300]}"
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (run_id,)).fetchone()
    finished = run["status"] == "completed"
    stages, reworks = [], 0
    for r in conn.execute("SELECT p.name, s.attempt, s.status, s.gate_scores, (julianday(s.created_at) - julianday(s.started_at)) * 1440 AS took "
                          "FROM pipeline_run_stages s JOIN pipeline_stages p ON p.id = s.stage_id WHERE s.pipeline_run_id = ? ORDER BY s.id", (run_id,)):
        stages.append({"name": r["name"], "attempt": r["attempt"], "status": r["status"], "minutes": round(r["took"], 1) if r["took"] else None,
                       "why": _why(r["gate_scores"]) if r["status"] in ("failed_retrying", "escalated") else None})
        reworks += r["status"] == "failed_retrying"
    row = conn.execute(f"SELECT d.content, d.content_type FROM deliverables d WHERE d.task_id = ? AND d.status = 'approved' AND "
                       f"{deliverables.FINAL_DELIVERABLE_SQL} LIMIT 1", (task,)).fetchone()
    output = row["content"] if row is not None else ""
    if not finished:  # 끝까지 못 갔어도 마지막 원고를 남긴다 — 무엇이 모자랐는지 보고, 부분 점수를 준다
        row = conn.execute("SELECT s.output AS content, p.output_content_type AS content_type FROM pipeline_run_stages s JOIN pipeline_stages p "
                           "ON p.id = s.stage_id WHERE s.pipeline_run_id = ? AND p.is_primary_deliverable = 1 AND s.output != '' "
                           "ORDER BY s.id DESC LIMIT 1", (run_id,)).fetchone()
        output = row["content"] if row is not None else ""
    problems = doc_checks.problems(output, request) if row is not None and row["content_type"] in ("text", "markdown") else []
    if not finished and stopped_at is None and stages:
        stopped_at = stages[-1]["name"]
    return {"finished": finished and bool(output), "stopped_at": None if finished else stopped_at, "error": error, "reworks": reworks,
            "problems": problems, "minutes": round((time.monotonic() - started) / 60, 1), "stages": stages, "output": output}


def main(spec_path: str) -> int:
    from hair_platform import db, job_queue

    with open(spec_path, encoding="utf-8") as fh:
        spec = json.load(fh)
    conn = db.get_connection(spec["db"])
    db.init_schema(conn)  # 모델·조직 설정을 이 프로세스에 올린다
    job_queue.configure_runtime(conn)
    job_queue.enqueue = lambda *a, **k: 0  # type: ignore[assignment] — 사본의 다른 작업은 돌리지 않는다
    with open(spec["results"], "a", encoding="utf-8") as out:
        for example in spec["examples"]:
            result = run_one(conn, spec["actor_id"], spec["template_id"], example["request"])
            out.write(json.dumps({"example_id": example["id"], **result}, ensure_ascii=False) + "\n")
            out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
