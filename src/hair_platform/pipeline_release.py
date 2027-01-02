"""새 파이프라인의 관문 — 설계 점검과 시운전(2026-12-10, 파이프라인 품질 4차, 사용자 결정 "시운전에 합격해야 켜지게, 관리자는 예외").

화면에서 새로 만든(직접·초안·가져오기) 파이프라인은 **준비 중**(`release_state='draft'`)으로 시작해 꺼져 있다. 켜려면:

1. 설계 점검(`pipeline_design`)에 막는 문제가 없고
2. 예시 업무로 한 번 **시운전**해 끝까지 가야 한다(사람 승인 단계는 실제처럼 사람이 승인한다). 시운전 뒤에 단계 설정을 바꿨으면 다시.

관리자(admin)는 까닭을 적고 예외로 켤 수 있다(감사 기록). 한 번 켠 파이프라인과 예전부터 있던 것(`release_state` 없음)은 이 관문을
거치지 않는다 — 껐다 켜도 된다."""

from __future__ import annotations

import json
import sqlite3

from hair_platform import audit, doc_checks, pipeline_design, run_versions
from hair_platform import pipeline_runtime as pr

DRAFT = "draft"
STATE_LABELS = {"none": "시운전 전", "running": "시운전 중", "waiting": "시운전 — 사람 확인을 기다림", "failed": "시운전 불합격",
                "stale": "시운전 뒤에 설정이 바뀜 — 다시 해야 합니다", "passed": "시운전 합격"}


class NotReady(Exception):
    """아직 켤 수 없다 — 문구는 그대로 화면에 보인다."""


def mark_draft(conn: sqlite3.Connection, template_id: int) -> None:
    """새로 만든 파이프라인을 준비 중으로."""
    conn.execute("UPDATE pipeline_templates SET release_state = ?, is_active = 0 WHERE id = ?", (DRAFT, template_id))
    conn.commit()


def is_draft(conn: sqlite3.Connection, template_id: int) -> bool:
    row = conn.execute("SELECT release_state FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    return row is not None and row[0] == DRAFT


def _changed_since(conn: sqlite3.Connection, run_id: int, template_id: int) -> bool:
    """시운전이 시작된 뒤 단계 설정·담당자가 바뀌었나."""
    row = conn.execute("SELECT stages FROM pipeline_run_versions WHERE pipeline_run_id = ?", (run_id,)).fetchone()
    if row is not None and json.loads(row[0]) != json.loads(json.dumps(run_versions._capture(conn, template_id))):
        return True
    saved = conn.execute("SELECT trial_agents FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()[0]
    return bool(saved) and saved != _agents(conn, template_id)


def _agents(conn: sqlite3.Connection, template_id: int) -> str:
    rows = conn.execute("SELECT s.id, s.seq_order, a.role_name, a.instructions FROM pipeline_stages s LEFT JOIN pipeline_stage_agents a "
                        "ON a.stage_id = s.id WHERE s.pipeline_template_id = ? ORDER BY s.seq_order, s.id, a.seq_order, a.id",
                        (template_id,)).fetchall()
    return json.dumps([list(r) for r in rows], ensure_ascii=False)


def _result_problems(conn: sqlite3.Connection, run) -> list[str]:
    """끝난 시운전의 결과물을 다시 본다 — 최종 결과물이 없거나 문서 점검에 걸리면 합격이 아니다."""
    from hair_platform import deliverables

    row = conn.execute(f"SELECT d.content, d.content_type FROM deliverables d WHERE d.task_id = ? AND d.status = 'approved' AND "
                       f"{deliverables.FINAL_DELIVERABLE_SQL} LIMIT 1", (run["task_id"],)).fetchone()
    if row is None:
        return ["최종 결과물이 나오지 않았습니다"]
    if row["content_type"] not in ("text", "markdown"):
        return []
    brief = conn.execute("SELECT b.raw_text FROM tasks t JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?", (run["task_id"],)).fetchone()
    return doc_checks.problems(row["content"], brief["raw_text"] if brief else "")


def trial(conn: sqlite3.Connection, template_id: int) -> dict:
    """시운전 상태 → {state, label, run_id, task_id, problems}."""
    t = conn.execute("SELECT trial_run_id FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()
    run = conn.execute("SELECT * FROM pipeline_runs WHERE id = ?", (t["trial_run_id"],)).fetchone() if t and t["trial_run_id"] else None
    state, problems = "none", []
    if run is not None:
        state = {"running": "running", "paused_for_approval": "waiting", "completed": "passed"}.get(run["status"], "failed")
        if state == "passed":
            problems = _result_problems(conn, run)
            state = "failed" if problems else ("stale" if _changed_since(conn, run["id"], template_id) else "passed")
    return {"state": state, "label": STATE_LABELS[state], "run_id": run["id"] if run is not None else None,
            "task_id": run["task_id"] if run is not None else None, "problems": problems}


def status(conn: sqlite3.Connection, template_id: int) -> dict:
    """화면에 줄 것 — 준비 중인지, 설계 점검 결과, 시운전 상태."""
    draft = is_draft(conn, template_id)
    return {"draft": draft, "design": pipeline_design.check(conn, template_id), "trial": trial(conn, template_id) if draft else None}


def start_trial(conn: sqlite3.Connection, actor_id: int, template_id: int, request: str) -> int:
    """예시 업무로 시운전을 시작하고 run id를 돌려준다(작업 등록은 부르는 쪽)."""
    if not is_draft(conn, template_id):
        raise NotReady("이미 켤 수 있는 파이프라인입니다 — 시운전은 새로 만든 파이프라인에만 필요합니다")
    text = (request or "").strip()
    if len(text) < 10:
        raise NotReady("시운전할 예시 업무를 열 글자 이상 적어 주세요")
    blocked = pipeline_design.blockers(pipeline_design.check(conn, template_id))
    if blocked:
        raise NotReady("설계 점검을 먼저 고쳐 주세요: " + " / ".join(p["text"] for p in blocked[:3]))
    if trial(conn, template_id)["state"] in ("running", "waiting"):
        raise NotReady("시운전이 이미 진행 중입니다")
    name = conn.execute("SELECT name FROM pipeline_templates WHERE id = ?", (template_id,)).fetchone()[0]
    brief = conn.execute("INSERT INTO briefs (submitted_by, raw_text, status) VALUES (?, ?, 'reviewed')", (actor_id, text)).lastrowid
    task = conn.execute("INSERT INTO tasks (brief_id, role_name) VALUES (?, ?)", (brief, f"시운전 · {name}"[:120])).lastrowid
    assert task is not None
    conn.commit()
    run_id = pr.start_pipeline_run(conn, actor_id, template_id, task, trial=True)
    conn.execute("UPDATE pipeline_templates SET trial_run_id = ?, trial_agents = ? WHERE id = ?",
                 (run_id, _agents(conn, template_id), template_id))
    run_versions.snapshot(conn, run_id, template_id)  # 지금 설정으로 고정 — 나중에 바뀌었는지 견준다
    audit.record(conn, actor_id, "pipeline_trial_started", "pipeline_template", template_id, after={"run_id": run_id})
    conn.commit()
    return run_id


def _keep_as_example(conn: sqlite3.Connection, actor_id: int, template_id: int, task_id: int) -> None:
    """합격한 시운전의 업무를 예시 업무로 남긴다 — 나중에 설정을 바꿨을 때 같은 업무로 견준다(`pipeline_examples`)."""
    from hair_platform import pipeline_examples

    row = conn.execute("SELECT b.raw_text FROM tasks t JOIN briefs b ON b.id = t.brief_id WHERE t.id = ?", (task_id,)).fetchone()
    try:
        pipeline_examples.add(conn, actor_id, template_id, row["raw_text"] if row else "", source="trial")
    except ValueError:
        pass  # 이미 있거나 가득 찼다


def release(conn: sqlite3.Connection, actor_id: int, template_id: int, *, admin: bool, exception_reason: str | None = None) -> None:
    """켠다. 준비 중이면 관문을 확인하고, 관리자는 까닭을 적으면 예외로 켤 수 있다."""
    if is_draft(conn, template_id):
        reason = (exception_reason or "").strip()
        if reason:
            if not admin:
                raise PermissionError("예외로 켜는 것은 admin만 할 수 있습니다")
            if not conn.execute("SELECT 1 FROM pipeline_stages WHERE pipeline_template_id = ?", (template_id,)).fetchone():
                raise NotReady("단계가 없는 파이프라인은 켤 수 없습니다")
            # 예외는 "시운전"만 건너뛴다 — 설계 점검의 ⛔(막는 문제)는 admin도 그대로 고쳐야 한다(11장).
            blocked = pipeline_design.blockers(pipeline_design.check(conn, template_id))
            if blocked:
                raise NotReady("설계 점검을 먼저 고쳐 주세요: " + " / ".join(p["text"] for p in blocked[:3]))
            audit.record(conn, actor_id, "pipeline_released_by_exception", "pipeline_template", template_id, after={"reason": reason[:500]})
        else:
            blocked = pipeline_design.blockers(pipeline_design.check(conn, template_id))
            if blocked:
                raise NotReady("설계 점검을 먼저 고쳐 주세요: " + " / ".join(p["text"] for p in blocked[:3]))
            now = trial(conn, template_id)
            if now["state"] != "passed":
                raise NotReady("시운전에 합격해야 켤 수 있습니다(" + now["label"] + (": " + " / ".join(now["problems"][:2]) if now["problems"] else "") + ")")
            _keep_as_example(conn, actor_id, template_id, now["task_id"])
        conn.execute("UPDATE pipeline_templates SET release_state = NULL WHERE id = ?", (template_id,))
    pr.set_pipeline_template_active(conn, actor_id, template_id, True)
